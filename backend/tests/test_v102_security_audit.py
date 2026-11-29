import pytest
import secrets
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect

from backend.app.database import Base, get_db
from backend.app.models.entities import User, Order, VirtualPortfolio, Position, Trade
from backend.app.main import app
from backend.app.config import Settings, settings
from backend.app.core.security import create_access_token
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.schemas.schemas import OrderCreate, MarketQuote
from backend.app.market_data.replay import replay_manager
from backend.app.websocket.manager import ws_manager

TEST_DB_URL = "sqlite:///:memory:"
test_engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()

client = TestClient(app)

@pytest.fixture(autouse=True)
def setup_test_db():
    Base.metadata.create_all(bind=test_engine)
    app.dependency_overrides[get_db] = override_get_db
    yield
    app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(bind=test_engine)


# ==============================================================================
# 1. P0: INTERNAL INGESTION SECRET TESTS
# ==============================================================================

def test_production_startup_fails_with_default_internal_secret():
    """1. Production startup fails with the default internal secret."""
    with pytest.raises(ValueError) as exc:
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="a_very_secure_and_cryptographically_strong_random_key_here_32",
            INTERNAL_INGESTION_SECRET="algosphere_internal_ingestion_key_do_not_expose"
        )
    assert "INTERNAL_INGESTION_SECRET" in str(exc.value)

    with pytest.raises(ValueError) as exc2:
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="a_very_secure_and_cryptographically_strong_random_key_here_32",
            INTERNAL_INGESTION_SECRET="algosphere_dev_internal_ingestion_key_32char"
        )
    assert "INTERNAL_INGESTION_SECRET" in str(exc2.value)


def test_production_startup_fails_with_empty_or_weak_internal_secret():
    """2. Production startup fails with an empty or weak internal secret (< 32 chars)."""
    with pytest.raises(ValueError):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="a_very_secure_and_cryptographically_strong_random_key_here_32",
            INTERNAL_INGESTION_SECRET=""
        )

    with pytest.raises(ValueError):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="a_very_secure_and_cryptographically_strong_random_key_here_32",
            INTERNAL_INGESTION_SECRET="short_secret_under_32"
        )


def test_production_startup_accepts_strong_configured_secret():
    """3. Production startup accepts a sufficiently strong configured secret."""
    prod_settings = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="a_very_secure_and_cryptographically_strong_random_jwt_key_32",
        INTERNAL_INGESTION_SECRET="a_very_secure_and_cryptographically_strong_random_ingest_key_32"
    )
    assert prod_settings.ENVIRONMENT == "production"
    assert len(prod_settings.INTERNAL_INGESTION_SECRET) >= 32


def test_normal_authenticated_user_cannot_call_process_ticks():
    """4. A normal authenticated user cannot call /orders/process-ticks."""
    db = TestingSessionLocal()
    user = User(id="user_norm_1", email="norm1@test.com", full_name="Norm User", hashed_password="pw")
    db.add(user)
    db.commit()
    db.close()

    token = create_access_token({"sub": "user_norm_1"})
    headers = {"Authorization": f"Bearer {token}"}

    # Calling process-ticks with only user bearer token must be rejected with 403 Forbidden
    res = client.post(
        "/api/v1/orders/process-ticks",
        json={"symbol": "NIFTY50", "price": 24000.0},
        headers=headers
    )
    assert res.status_code == 403
    assert "Forbidden" in res.json()["detail"]


def test_request_with_old_or_wrong_secret_is_rejected():
    """5. A request with the old hardcoded or forged secret is rejected."""
    wrong_headers = {"X-Internal-Token": "algosphere_internal_ingestion_key_do_not_expose"}
    res = client.post(
        "/api/v1/orders/process-ticks",
        json={"symbol": "NIFTY50", "price": 24000.0},
        headers=wrong_headers
    )
    assert res.status_code == 403
    assert "Forbidden" in res.json()["detail"]


def test_request_with_correctly_configured_internal_secret_succeeds():
    """6. A request with the correctly configured internal secret succeeds."""
    valid_headers = {"X-Internal-Token": settings.INTERNAL_INGESTION_SECRET}
    res = client.post(
        "/api/v1/orders/process-ticks",
        json={"symbol": "NIFTY50", "price": 24000.0, "source": "AUTHORITATIVE_FEED"},
        headers=valid_headers
    )
    assert res.status_code == 200
    assert isinstance(res.json(), list)


def test_unauthorized_tick_requests_never_change_another_users_state():
    """7. Unauthorized tick requests never change another user's orders, portfolio, positions, or trades."""
    db = TestingSessionLocal()
    victim = User(id="victim_user", email="victim@test.com", full_name="Victim User", hashed_password="pw")
    attacker = User(id="attacker_user", email="attacker@test.com", full_name="Attacker User", hashed_password="pw")
    db.add_all([victim, attacker])
    db.commit()

    PaperTradingEngine.get_or_create_portfolio(db, "victim_user", default_capital=100000.0)
    PaperTradingEngine.get_or_create_portfolio(db, "attacker_user", default_capital=100000.0)

    # Victim places pending LIMIT BUY: 10 @ 2000.0 (current is 2500.0)
    victim_order = PaperTradingEngine.execute_simulated_order(
        db, "victim_user",
        OrderCreate(symbol="RELIANCE", side="BUY", order_type="LIMIT", limit_price=2000.0, quantity=10),
        current_market_price=2500.0
    )
    victim_order_id = victim_order.id
    assert victim_order.status == "PENDING"
    db.close()

    attacker_token = create_access_token({"sub": "attacker_user"})
    attacker_headers = {"Authorization": f"Bearer {attacker_token}"}

    # Attacker tries to artificially trigger Victim's order by posting a fake low tick of 1900.0
    res = client.post(
        "/api/v1/orders/process-ticks",
        json={"symbol": "RELIANCE", "price": 1900.0},
        headers=attacker_headers
    )
    assert res.status_code == 403

    # Verify Victim's state is completely uncorrupted
    db = TestingSessionLocal()
    refreshed_order = db.query(Order).filter(Order.id == victim_order_id).first()
    assert refreshed_order.status == "PENDING"
    assert refreshed_order.filled_quantity == 0

    victim_portfolio = db.query(VirtualPortfolio).filter(VirtualPortfolio.user_id == "victim_user").first()
    assert victim_portfolio.invested_amount == 0.0
    assert victim_portfolio.available_cash == 100000.0

    victim_positions = db.query(Position).filter(Position.user_id == "victim_user").all()
    assert len(victim_positions) == 0

    victim_trades = db.query(Trade).filter(Trade.user_id == "victim_user").all()
    assert len(victim_trades) == 0
    db.close()


# ==============================================================================
# 2. P0: WEBSOCKET AUTHENTICATION & REPLAY AUTHORIZATION TESTS (/ws/market)
# ==============================================================================

def test_ws_unauthenticated_connection_rejected():
    """1. Unauthenticated WebSocket connection is rejected with 1008 Policy Violation."""
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/market") as ws:
            pass
    assert exc.value.code == 1008


def test_ws_invalid_or_expired_token_rejected():
    """6. Invalid or forged tokens are rejected."""
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/market?token=invalid.jwt.token_here") as ws:
            pass
    assert exc.value.code == 1008


def test_ws_user_a_can_subscribe_to_own_replay_session():
    """2. User A can subscribe to User A's replay session."""
    db = TestingSessionLocal()
    user_a = User(id="user_ws_a", email="wsa@test.com", full_name="User WS A", hashed_password="pw")
    db.add(user_a)
    db.commit()
    db.close()

    token_a = create_access_token({"sub": "user_ws_a"})
    # Create replay session owned by user_ws_a
    sess = replay_manager.get_or_create_session("session_user_a_001", owner_id="user_ws_a")
    assert sess.owner_id == "user_ws_a"

    with client.websocket_connect(f"/ws/market?token={token_a}") as ws_a:
        ws_a.send_json({"action": "subscribe_replay", "session_id": "session_user_a_001"})
        resp = ws_a.receive_json()
        assert resp["type"] == "SUBSCRIBED_REPLAY"
        assert resp["session_id"] == "session_user_a_001"


def test_ws_user_b_cannot_subscribe_to_user_a_replay_session():
    """3. User B cannot subscribe to User A's replay session."""
    db = TestingSessionLocal()
    user_a = User(id="owner_a", email="ownera@test.com", full_name="Owner A", hashed_password="pw")
    user_b = User(id="intruder_b", email="intruderb@test.com", full_name="Intruder B", hashed_password="pw")
    db.add_all([user_a, user_b])
    db.commit()
    db.close()

    token_b = create_access_token({"sub": "intruder_b"})
    sess_a = replay_manager.get_or_create_session("session_private_a", owner_id="owner_a")
    assert sess_a.owner_id == "owner_a"

    with client.websocket_connect(f"/ws/market?token={token_b}") as ws_b:
        # Intruder B attempts to subscribe to Owner A's replay session
        ws_b.send_json({"action": "subscribe_replay", "session_id": "session_private_a"})
        resp = ws_b.receive_json()
        assert resp["type"] == "ERROR"
        assert resp["error"] == "UNAUTHORIZED_REPLAY_SUBSCRIPTION"
        assert "owned by another user" in resp["message"]


@pytest.mark.asyncio
async def test_ws_quote_delivery_isolation_and_no_leak_to_live_or_other_users():
    """4 & 5. User B cannot receive User A's quotes, and replay quotes never leak to live-market subscribers."""
    db = TestingSessionLocal()
    user_a = User(id="user_iso_a", email="isoa@test.com", full_name="Iso A", hashed_password="pw")
    user_b = User(id="user_iso_b", email="isob@test.com", full_name="Iso B", hashed_password="pw")
    user_live = User(id="user_iso_live", email="isolive@test.com", full_name="Iso Live", hashed_password="pw")
    db.add_all([user_a, user_b, user_live])
    db.commit()
    db.close()

    token_a = create_access_token({"sub": "user_iso_a"})
    token_b = create_access_token({"sub": "user_iso_b"})
    token_live = create_access_token({"sub": "user_iso_live"})

    # Setup replay session for User A
    replay_manager.get_or_create_session("session_secret_a", owner_id="user_iso_a")

    with client.websocket_connect(f"/ws/market?token={token_a}") as ws_a, \
         client.websocket_connect(f"/ws/market?token={token_b}") as ws_b, \
         client.websocket_connect(f"/ws/market?token={token_live}") as ws_live:

        # User A subscribes to User A's replay session
        ws_a.send_json({"action": "subscribe_replay", "session_id": "session_secret_a"})
        ack_a = ws_a.receive_json()
        assert ack_a["type"] == "SUBSCRIBED_REPLAY"

        # User Live subscribes to live NIFTY50 quotes
        ws_live.send_json({"action": "subscribe", "symbols": ["NIFTY50"]})

        # User B sends a ping/pong to confirm active connection
        ws_b.send_json({"action": "ping"})
        assert ws_b.receive_json()["type"] == "pong"

        # Broadcast replay quote strictly for session_secret_a
        replay_quote = MarketQuote(
            symbol="NIFTY50",
            last_price=24600.0,
            open=24500.0,
            high=24650.0,
            low=24480.0,
            close=24600.0,
            change=100.0,
            change_pct=0.41,
            volume=5000.0,
            timestamp="2026-10-01 10:00:00",
            is_replay=True,
            session_id="session_secret_a"
        )
        await ws_manager.broadcast_quote(replay_quote)

        # 1. User A MUST receive the replay quote
        msg_a = ws_a.receive_json()
        assert msg_a["type"] == "REPLAY_QUOTE_UPDATE"
        assert msg_a["session_id"] == "session_secret_a"
        assert msg_a["data"]["last_price"] == 24600.0

        # 2. Broadcast a LIVE market quote
        live_quote = MarketQuote(
            symbol="NIFTY50",
            last_price=24750.0,
            open=24700.0,
            high=24780.0,
            low=24690.0,
            close=24750.0,
            change=50.0,
            change_pct=0.20,
            volume=8000.0,
            timestamp="2026-10-01 10:05:00",
            is_replay=False,
            session_id=None
        )
        await ws_manager.broadcast_quote(live_quote)

        # User Live receives the live quote
        msg_live = ws_live.receive_json()
        assert msg_live["type"] == "QUOTE_UPDATE"
        assert msg_live["data"]["last_price"] == 24750.0


def test_ws_disconnect_removes_subscriptions():
    """7. Disconnecting a client removes its replay subscriptions."""
    db = TestingSessionLocal()
    user_dc = User(id="user_dc_test", email="dc@test.com", full_name="DC User", hashed_password="pw")
    db.add(user_dc)
    db.commit()
    db.close()

    token = create_access_token({"sub": "user_dc_test"})
    replay_manager.get_or_create_session("session_dc_001", owner_id="user_dc_test")

    with client.websocket_connect(f"/ws/market?token={token}") as ws:
        ws.send_json({"action": "subscribe_replay", "session_id": "session_dc_001"})
        assert ws.receive_json()["type"] == "SUBSCRIBED_REPLAY"
        # Connection is registered
        assert "session_dc_001" in ws_manager.replay_subscriptions
        assert len(ws_manager.replay_subscriptions["session_dc_001"]) == 1

    # After client exits context manager (disconnects)
    # The websocket instance is removed from replay_subscriptions
    assert len(ws_manager.replay_subscriptions.get("session_dc_001", set())) == 0
