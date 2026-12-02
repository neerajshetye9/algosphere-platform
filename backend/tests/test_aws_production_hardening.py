import asyncio
import json
import logging
import os
import subprocess
import tempfile
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jose import jwk, jwt
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.config import settings
from backend.app.core.logging import SecretRedactionFilter, redact_secrets
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.market_data.redis_bus import InProcessMarketDataBus, RedisLeaderLease
from backend.app.market_data.upstox_feed import UpstoxFeedWorker
from backend.app.market_data.upstox_service import upstox_service
from backend.app.models.entities import AuditLog, User
from backend.app.websocket.manager import ConnectionManager


class _FakeWebSocket:
    def __init__(self, *, slow: bool = False):
        self.slow = slow
        self.accepted = False
        self.closed = False
        self.sent: list[dict] = []

    async def accept(self):
        self.accepted = True

    async def close(self, code: int = 1000, reason: str = ""):
        self.closed = True

    async def send_json(self, payload: dict):
        if self.slow:
            await asyncio.sleep(5.0)
        self.sent.append(payload)


def test_secret_redaction_strips_tokens_passwords_and_jwts():
    raw = (
        "Authorization: Bearer super_secret_bearer_token_12345 "
        "url=mysql+pymysql://admin:MySecretPass!@rds.internal:3306/algosphere "
        "jwt=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyMSJ9.signature_here"
    )
    redacted = redact_secrets(raw, extra_secrets=["super_secret_bearer_token_12345"])
    assert "super_secret_bearer_token_12345" not in redacted
    assert "MySecretPass!" not in redacted
    assert "signature_here" not in redacted
    assert "[REDACTED_TOKEN]" in redacted
    assert "[REDACTED]" in redacted
    assert "[REDACTED_JWT]" in redacted

    record = logging.LogRecord("algosphere", logging.ERROR, __file__, 1, raw, (), None)
    filt = SecretRedactionFilter()
    assert filt.filter(record) is True
    assert "MySecretPass!" not in record.getMessage()


@pytest.mark.asyncio
async def test_shared_feed_distribution_gate_single_owner_and_slow_consumer_backpressure(monkeypatch):
    mgr = ConnectionManager(send_timeout_seconds=0.05, max_consecutive_drops=2)
    ws_owner = _FakeWebSocket()
    ws_other = _FakeWebSocket()
    ws_slow = _FakeWebSocket(slow=True)

    await mgr.connect(ws_owner, user_id="u_owner", user_email="owner@example.com")
    await mgr.connect(ws_other, user_id="u_other", user_email="student@example.com")
    await mgr.connect(ws_slow, user_id="u_slow", user_email="slow@example.com")
    for ws in (ws_owner, ws_other, ws_slow):
        mgr.subscribe(ws, ["NIFTY50"])

    upstox_event = {
        "type": "MARKET_TICK",
        "source": "UPSTOX_MARKET_FEED_V3",
        "symbol": "NIFTY50",
        "instrument_key": "NSE_INDEX|Nifty 50",
        "last_price": 24500.0,
    }
    synthetic_event = {
        "type": "MARKET_TICK",
        "source": "SYNTHETIC_SAMPLE_FEED",
        "symbol": "NIFTY50",
        "instrument_key": "NSE_INDEX|Nifty 50",
        "last_price": 24501.0,
    }

    # 1. Distribution gate OFF -> block non-owner from Upstox live ticks, allow owner + synthetic demo
    monkeypatch.setattr(settings, "MARKET_DATA_DISTRIBUTION_AUTHORIZED", False)
    monkeypatch.setattr(settings, "MARKET_DATA_FEED_OWNER_EMAIL", "owner@example.com")
    await mgr.broadcast_market_event(upstox_event)
    assert len(ws_owner.sent) == 1
    assert len(ws_other.sent) == 0
    assert mgr.metrics["fanout_blocked_unauthorized"] >= 1

    # Synthetic academic feed reaches ALL authenticated users simultaneously
    await mgr.broadcast_market_event(synthetic_event)
    assert len(ws_other.sent) == 1
    assert ws_slow.closed is False  # 1st timeout recorded, 2nd consecutive disconnects slow consumer

    # 2. Distribution gate ON -> Upstox ticks fan out to multi-user sessions
    monkeypatch.setattr(settings, "MARKET_DATA_DISTRIBUTION_AUTHORIZED", True)
    await mgr.broadcast_market_event(upstox_event)
    assert len(ws_other.sent) == 2
    assert ws_slow.closed is True
    assert mgr.metrics["slow_consumer_disconnects"] == 1


@pytest.mark.asyncio
async def test_single_feed_worker_lease_and_stale_reconnect_handling():
    # Two workers share one lease store; only one becomes leader at a time
    store = {}

    class FakeRedis:
        async def set(self, k, v, nx=False, ex=None):
            if nx and k in store:
                return False
            store[k] = v
            return True

        async def eval(self, script, numkeys, k, v, ttl=None):
            if store.get(k) == v:
                if "del" in script:
                    store.pop(k, None)
                return 1
            return 0

    bus = InProcessMarketDataBus()
    r = FakeRedis()
    l1 = RedisLeaderLease(r, name="test:leader", ttl_seconds=10)
    l2 = RedisLeaderLease(r, name="test:leader", ttl_seconds=10)
    assert await l1.acquire() is True
    assert await l2.acquire() is False
    await l1.release()
    assert await l2.acquire() is True

    # Stale feed + 401 AUTH_ERROR + live credential reload on UpstoxFeedWorker
    worker = UpstoxFeedWorker("initial_secret_token_1234", ["NSE_INDEX|Nifty 50"], bus)
    worker.status = "CONNECTED"
    worker._last_tick_mono = 0.0
    assert worker.is_stale(stale_after_seconds=30) is True

    fake_sock = AsyncMock()
    worker._active_socket = fake_sock
    await worker.reload_credentials("rotated_secret_token_5678", token_type="analytics")
    assert worker.access_token == "rotated_secret_token_5678"
    assert worker.token_type == "analytics"
    fake_sock.close.assert_awaited_once()
    await worker.stop()
    await bus.close()


def test_cognito_auto_provisioning_isolation_and_admin_token_reload(monkeypatch):
    # Generate test RSA keypair for RS256 Cognito JWKS verification
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_pem = priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    pub_jwk = jwk.construct(pub_pem, algorithm="RS256").to_dict()
    pub_jwk["kid"] = "test-kid-1"
    pub_jwk["use"] = "sig"
    pub_jwk["alg"] = "RS256"
    priv_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )

    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    LocalSession = sessionmaker(bind=eng, autocommit=False, autoflush=False)

    def _override_db():
        db = LocalSession()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(settings, "USE_COGNITO", True)
    monkeypatch.setattr(settings, "COGNITO_USER_POOL_ID", "ap-south-1_TestPool")
    monkeypatch.setattr(settings, "COGNITO_APP_CLIENT_ID", "test-client-id")
    monkeypatch.setattr(settings, "COGNITO_REGION", "ap-south-1")
    monkeypatch.setattr(settings, "UPSTOX_ACCESS_TOKEN", settings.UPSTOX_ACCESS_TOKEN)
    monkeypatch.setattr(settings, "UPSTOX_TOKEN_TYPE", settings.UPSTOX_TOKEN_TYPE)
    monkeypatch.setattr(settings, "UPSTOX_TOKEN_EXPIRES_AT", settings.UPSTOX_TOKEN_EXPIRES_AT)
    from backend.app.core import security
    monkeypatch.setattr(security, "_fetch_cognito_jwks", lambda *a, **kw: {"test-kid-1": pub_jwk})
    prev_db = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    try:
        iss = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_TestPool"
        user_tok = jwt.encode(
            {"sub": "cog-user-1", "email": "alice@uni.edu", "name": "Alice", "token_use": "id", "aud": "test-client-id", "iss": iss},
            priv_pem,
            algorithm="RS256",
            headers={"kid": "test-kid-1"},
        )
        admin_tok = jwt.encode(
            {"sub": "cog-admin-1", "email": "prof@uni.edu", "name": "Prof", "cognito:groups": ["admin"], "token_use": "id", "aud": "test-client-id", "iss": iss},
            priv_pem,
            algorithm="RS256",
            headers={"kid": "test-kid-1"},
        )

        # User A auto-provisions User + UserPreference + VirtualPortfolio
        r_me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {user_tok}"})
        assert r_me.status_code == 200
        assert r_me.json()["is_superuser"] is False

        r_port = client.get("/api/v1/portfolio", headers={"Authorization": f"Bearer {user_tok}"})
        assert r_port.status_code == 200
        assert r_port.json()["available_cash"] == 1000000.0

        # Non-admin user cannot update Upstox token via Admin API
        r_deny = client.post(
            "/api/v1/upstox/admin/token",
            json={"access_token": "not_allowed_token_123456", "token_type": "analytics"},
            headers={"Authorization": f"Bearer {user_tok}"},
        )
        assert r_deny.status_code == 403

        # Admin user (Cognito 'admin' group -> is_superuser) CAN update & audit
        r_ok = client.post(
            "/api/v1/upstox/admin/token",
            json={"access_token": "fresh_analytics_token_987654321", "token_type": "analytics", "persist_to_ssm": False},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "reloaded"
        assert "fresh_analytics_token" not in r_ok.text  # never echo token

        # Cross-user isolation across watchlist/strategy/orders/portfolio/chart-state
        w_res = client.post("/api/v1/watchlists", json={"name": "AliceList"}, headers={"Authorization": f"Bearer {user_tok}"})
        assert w_res.status_code == 200
        w_id = w_res.json()["id"]
        assert client.delete(f"/api/v1/watchlists/{w_id}", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 404

        s_res = client.post(
            "/api/v1/strategies",
            json={
                "name": "AliceStrat",
                "instrument": "NIFTY50",
                "entry_conditions": {"logic": "AND", "conditions": [{"indicator": "RSI", "params": {"period": 14}, "operator": "LESS_THAN", "compare_to": "VALUE", "compare_value": 30}]},
                "exit_conditions": {"logic": "AND", "conditions": [{"indicator": "RSI", "params": {"period": 14}, "operator": "GREATER_THAN", "compare_to": "VALUE", "compare_value": 70}]},
            },
            headers={"Authorization": f"Bearer {user_tok}"},
        )
        assert s_res.status_code == 200
        s_id = s_res.json()["id"]
        assert client.get(f"/api/v1/strategies/{s_id}", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 404
        assert client.get("/api/v1/orders", headers={"Authorization": f"Bearer {admin_tok}"}).json() == []
        assert client.get("/api/v1/trades", headers={"Authorization": f"Bearer {admin_tok}"}).json() == []
        assert client.get("/api/v1/backtests", headers={"Authorization": f"Bearer {admin_tok}"}).json() == []

        # Webhook gate check: 404 when disabled, 403 invalid secret, 200 valid secret
        monkeypatch.setattr(settings, "UPSTOX_NOTIFIER_WEBHOOK_ENABLED", False)
        assert client.post("/api/v1/upstox/notifier-webhook/any", json={"access_token": "webhook_tok_1234567890"}).status_code == 404
        monkeypatch.setattr(settings, "UPSTOX_NOTIFIER_WEBHOOK_ENABLED", True)
        monkeypatch.setattr(settings, "UPSTOX_WEBHOOK_SECRET", "expected-webhook-secret")
        assert client.post("/api/v1/upstox/notifier-webhook/wrong", json={"access_token": "webhook_tok_1234567890"}).status_code == 403
        assert client.post("/api/v1/upstox/notifier-webhook/expected-webhook-secret", json={"access_token": "webhook_tok_1234567890"}).status_code == 200

        db = LocalSession()
        audits = db.query(AuditLog).all()
        assert len(audits) >= 2
        assert all("fresh_analytics_token" not in json.dumps(a.details or {}) for a in audits)
        db.close()
    finally:
        if prev_db is not None:
            app.dependency_overrides[get_db] = prev_db
        else:
            app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=eng)


def test_alembic_upgrade_downgrade_and_mysql_ddl():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        env = os.environ.copy()
        env["PYTHONPATH"] = "."
        env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{db_path}"
        up = subprocess.run([".venv/bin/alembic", "upgrade", "head"], env=env, capture_output=True, text=True)
        assert up.returncode == 0, up.stderr

        eng = create_engine(f"sqlite:///{db_path}")
        insp = inspect(eng)
        assert "users" in insp.get_table_names()
        user_cols = {c["name"] for c in insp.get_columns("users")}
        assert "is_superuser" in user_cols
        order_idx = {ix["name"] for ix in insp.get_indexes("orders")}
        assert "ix_orders_user_status" in order_idx
        assert "ix_orders_user_created" in order_idx

        down = subprocess.run([".venv/bin/alembic", "downgrade", "base"], env=env, capture_output=True, text=True)
        assert down.returncode == 0, down.stderr

        # Verify clean MySQL DDL generation via --sql offline mode
        env["ALEMBIC_DATABASE_URL"] = "mysql+pymysql://admin:pass@localhost:3306/algosphere"
        sql_res = subprocess.run([".venv/bin/alembic", "upgrade", "head", "--sql"], env=env, capture_output=True, text=True)
        assert sql_res.returncode == 0, sql_res.stderr
        assert "CREATE TABLE users" in sql_res.stdout
        assert "CREATE INDEX ix_orders_user_created" in sql_res.stdout
    finally:
        if os.path.exists(db_path):
            os.remove(db_path)
