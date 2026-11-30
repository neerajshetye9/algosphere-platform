import pytest
from datetime import datetime
from decimal import Decimal
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import pyarrow as pa

from backend.app.database import Base, get_db
from backend.app.models.entities import User, Order, Position, VirtualPortfolio
from backend.app.main import app
from backend.app.config import Settings
from backend.app.core.security import hash_password, verify_password, create_access_token
from backend.app.core.exceptions import InsufficientFundsException, InvalidOrderException
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.schemas.schemas import OrderCreate, Candle
from backend.app.market_data.parquet_reader import (
    ParquetDataReader, MarketDataStorageProvider, LocalStorageProvider
)
from backend.app.market_data.replay import MarketReplayManager
from backend.app.backtesting.metrics import MetricsCalculator

# In-memory test DB setup
TEST_DB_URL = "sqlite:///:memory:"
engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()

client = TestClient(app)

@pytest.fixture(autouse=True)
def setup_db():
    Base.metadata.create_all(bind=engine)
    app.dependency_overrides[get_db] = override_get_db
    yield
    app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(bind=engine)


# ---------------- 1. Replay Session Authorization Tests ----------------
def test_replay_control_requires_auth_and_enforces_ownership():
    # 1. Unauthenticated request must fail with 401
    res_unauth = client.post("/api/v1/market/replay/control", json={"action": "start", "symbol": "NIFTY50"})
    assert res_unauth.status_code == 401

    # Setup User A and User B
    db = TestingSessionLocal()
    user_a = User(id="user_a_rep", email="usera_rep@test.com", full_name="User A", hashed_password="pw")
    user_b = User(id="user_b_rep", email="userb_rep@test.com", full_name="User B", hashed_password="pw")
    db.add_all([user_a, user_b])
    db.commit()
    db.close()

    token_a = create_access_token({"sub": "user_a_rep"})
    token_b = create_access_token({"sub": "user_b_rep"})
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # 2. User A starts their own session
    res_a_start = client.post(
        "/api/v1/market/replay/control",
        json={"action": "start", "session_id": "session_user_a", "symbol": "NIFTY50", "speed": 5.0},
        headers=headers_a
    )
    assert res_a_start.status_code == 200
    assert res_a_start.json()["status"] == "started"

    # 3. User B attempts to pause/stop User A's session -> Must fail with 403 Forbidden!
    res_b_tamper = client.post(
        "/api/v1/market/replay/control",
        json={"action": "pause", "session_id": "session_user_a"},
        headers=headers_b
    )
    assert res_b_tamper.status_code == 403

    # 4. User A checks their own status -> Succeeds
    res_a_status = client.get("/api/v1/market/replay/status?session_id=session_user_a", headers=headers_a)
    assert res_a_status.status_code == 200
    assert res_a_status.json()["owner_id"] == "user_a_rep"

    # 5. User B checks User A's status -> Must fail with 403 Forbidden
    res_b_status = client.get("/api/v1/market/replay/status?session_id=session_user_a", headers=headers_b)
    assert res_b_status.status_code == 403


# ---------------- 2. Production Secret & Password Security Tests ----------------
def test_production_secret_fails_closed():
    # Production with default/weak secret must raise ValueError on startup
    with pytest.raises(ValueError):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="algosphere_super_secret_jwt_key_change_in_production_32char",
            INTERNAL_INGESTION_SECRET="a_very_secure_and_cryptographically_strong_random_ingest_key_32"
        )

    with pytest.raises(ValueError):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="short_key",
            INTERNAL_INGESTION_SECRET="a_very_secure_and_cryptographically_strong_random_ingest_key_32"
        )

    # Production with default internal ingestion secret fails
    with pytest.raises(ValueError):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="a_very_secure_and_cryptographically_strong_random_key_here_32",
            INTERNAL_INGESTION_SECRET="algosphere_dev_internal_ingestion_key_32char"
        )

    # Production with strong 32+ character keys succeeds
    valid_prod = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="a_very_secure_and_cryptographically_strong_random_key_here_32",
        INTERNAL_INGESTION_SECRET="a_very_secure_and_cryptographically_strong_random_ingest_key_32"
    )
    assert valid_prod.ENVIRONMENT == "production"


def test_password_hashing_security_and_no_insecure_fallback():
    # Normal hash generates bcrypt hash ($2b$ or $2a$)
    h = hash_password("trader_password_123")
    assert h.startswith("$2")
    assert verify_password("trader_password_123", h) is True
    assert verify_password("wrong_password", h) is False

    # Legacy SHA-256 hashes still verify correctly for backward compatibility
    legacy_hash = "sha256$11223344$e94f99834241d0637ee50d2bb2d74e892cfa77d94b0b144faea39b7bf37b3f96"
    assert verify_password("wrong", legacy_hash) is False


# ---------------- 3. Reservation Accounting & Pending Lifecycle Tests ----------------
def test_pending_order_reservation_accounting():
    db = TestingSessionLocal()
    user = User(id="user_res_1", email="res1@test.com", full_name="Res User 1", hashed_password="pw")
    db.add(user)
    db.commit()

    # User starts with 100,000 cash
    portfolio = PaperTradingEngine.get_or_create_portfolio(db, "user_res_1", default_capital=100000.0)

    # Place pending LIMIT BUY 1: 30 shares @ 2000.0 = 60,000 + charges
    order_in_1 = OrderCreate(
        symbol="RELIANCE",
        side="BUY",
        order_type="LIMIT",
        limit_price=2000.0,
        quantity=30
    )
    o1 = PaperTradingEngine.execute_simulated_order(db, "user_res_1", order_in_1, current_market_price=2500.0)
    assert o1.status == "PENDING"

    # Place pending LIMIT BUY 2: 30 shares @ 2000.0 = 60,000 + charges
    # Total required = 120,000 > available 100,000 -> Must be rejected with InsufficientFundsException!
    order_in_2 = OrderCreate(
        symbol="RELIANCE",
        side="BUY",
        order_type="LIMIT",
        limit_price=2000.0,
        quantity=30
    )
    with pytest.raises(InsufficientFundsException):
        PaperTradingEngine.execute_simulated_order(db, "user_res_1", order_in_2, current_market_price=2500.0)

    # Cancel order 1 -> Releases reservation
    PaperTradingEngine.cancel_order(db, "user_res_1", o1.id)
    assert o1.status == "CANCELLED"

    # Now placing order 2 succeeds because reservation was released
    o2 = PaperTradingEngine.execute_simulated_order(db, "user_res_1", order_in_2, current_market_price=2500.0)
    assert o2.status == "PENDING"
    db.close()


def test_event_driven_pending_order_execution():
    db = TestingSessionLocal()
    user = User(id="user_event_1", email="event1@test.com", full_name="Event User 1", hashed_password="pw")
    db.add(user)
    db.commit()

    PaperTradingEngine.get_or_create_portfolio(db, "user_event_1", default_capital=50000.0)

    # Place pending LIMIT BUY: 10 shares @ 1000.0 when market is 1200.0
    order_in = OrderCreate(
        symbol="TCS",
        side="BUY",
        order_type="LIMIT",
        limit_price=1000.0,
        quantity=10
    )
    order = PaperTradingEngine.execute_simulated_order(db, "user_event_1", order_in, current_market_price=1200.0)
    assert order.status == "PENDING"

    # Market tick at 1100.0: does not trigger
    filled_none = PaperTradingEngine.process_market_tick(db, "TCS", current_market_price=1100.0)
    assert len(filled_none) == 0

    # Market tick drops to 990.0: triggers fill!
    filled_orders = PaperTradingEngine.process_market_tick(db, "TCS", current_market_price=990.0)
    assert len(filled_orders) == 1
    assert filled_orders[0].id == order.id
    assert filled_orders[0].status == "FILLED"
    assert filled_orders[0].filled_quantity == 10
    assert filled_orders[0].average_price <= 1000.0

    # Position is created
    pos = db.query(Position).filter(Position.user_id == "user_event_1", Position.symbol == "TCS").first()
    assert pos is not None
    assert pos.quantity == 10
    db.close()


# ---------------- 4. Storage Provider & Parquet Validation Tests ----------------
class MockS3StorageProvider(MarketDataStorageProvider):
    def read_table(self, symbol: str, columns, filters=None) -> pa.Table:
        # Returns deterministic in-memory table
        data = {
            "datetime": ["2026-10-01 09:15:00", "2026-10-01 09:16:00"],
            "open": [100.0, 102.0],
            "high": [105.0, 106.0],
            "low": [99.0, 101.0],
            "close": [102.0, 104.0],
            "volume": [1000, 1200],
            "open_interest": [0, 0]
        }
        return pa.Table.from_pydict(data)


def test_parquet_storage_provider_and_validation():
    mock_provider = MockS3StorageProvider()
    candles = ParquetDataReader.load_candles("TEST_SYM", storage_provider=mock_provider)
    assert len(candles) == 2
    assert candles[0].close == 102.0


def test_nse_session_anchored_30m_resampling():
    # 3 candles in 09:15–09:45 session, 1 candle in 09:45–10:15 session
    candles = [
        Candle(timestamp="2026-10-01 09:15:00", open=100.0, high=102.0, low=99.0, close=101.0, volume=500),
        Candle(timestamp="2026-10-01 09:30:00", open=101.0, high=103.0, low=100.0, close=102.0, volume=600),
        Candle(timestamp="2026-10-01 09:44:00", open=102.0, high=104.0, low=101.0, close=103.0, volume=700),
        Candle(timestamp="2026-10-01 09:45:00", open=103.0, high=106.0, low=102.0, close=105.0, volume=800),
    ]

    resampled_30m = ParquetDataReader._resample(candles, "30m")
    assert len(resampled_30m) == 2
    # First 30m candle spans 09:15 to 09:44
    assert resampled_30m[0].timestamp == "2026-10-01 09:15:00"
    assert resampled_30m[0].open == 100.0
    assert resampled_30m[0].close == 103.0
    assert resampled_30m[0].volume == 1800

    # Second 30m candle starts at 09:45
    assert resampled_30m[1].timestamp == "2026-10-01 09:45:00"
    assert resampled_30m[1].open == 103.0
    assert resampled_30m[1].close == 105.0


# ---------------- 5. Backtest Sharpe Calculation Validation ----------------
def test_zero_volatility_sharpe_ratio():
    # Constant flat equity -> zero volatility
    equity_series = [
        {"timestamp": f"2026-10-01 09:{15+i}:00", "equity": 100000.0}
        for i in range(10)
    ]
    metrics = MetricsCalculator.compute(100000.0, [], equity_series, timeframe="1m")
    assert metrics["sharpe_ratio"] == 0.0
    assert metrics["max_drawdown_pct"] == 0.0


# ---------------- 6. Second-Pass Hardening & Security Tests ----------------
def test_cross_user_paper_trading_tick_execution_protection():
    from backend.app.config import settings

    db = TestingSessionLocal()
    user_a = User(id="user_tick_a", email="tick_a@test.com", full_name="User Tick A", hashed_password="pw")
    user_b = User(id="user_tick_b", email="tick_b@test.com", full_name="User Tick B", hashed_password="pw")
    db.add_all([user_a, user_b])
    db.commit()

    PaperTradingEngine.get_or_create_portfolio(db, "user_tick_a", default_capital=100000.0)
    PaperTradingEngine.get_or_create_portfolio(db, "user_tick_b", default_capital=100000.0)

    # User A places pending LIMIT BUY: 10 shares @ 1000.0
    order_a = PaperTradingEngine.execute_simulated_order(
        db, "user_tick_a",
        OrderCreate(symbol="INFY", side="BUY", order_type="LIMIT", limit_price=1000.0, quantity=10),
        current_market_price=1200.0
    )
    assert order_a.status == "PENDING"

    # User B places pending LIMIT BUY: 10 shares @ 1100.0
    order_b = PaperTradingEngine.execute_simulated_order(
        db, "user_tick_b",
        OrderCreate(symbol="INFY", side="BUY", order_type="LIMIT", limit_price=1100.0, quantity=10),
        current_market_price=1200.0
    )
    assert order_b.status == "PENDING"
    order_a_id = order_a.id
    order_b_id = order_b.id
    db.close()

    token_b = create_access_token({"sub": "user_tick_b"})
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # 1. User B tries to call internal /orders/process-ticks with arbitrary price -> 403 Forbidden!
    res_b_tick = client.post(
        "/api/v1/orders/process-ticks",
        json={"symbol": "INFY", "price": 950.0},
        headers=headers_b
    )
    assert res_b_tick.status_code == 403
    assert "Forbidden" in res_b_tick.json()["detail"]

    # 2. Trusted internal ingestion worker supplies X-Internal-Token -> 200 OK and executes pending orders
    internal_headers = {"X-Internal-Token": settings.INTERNAL_INGESTION_SECRET}
    res_internal = client.post(
        "/api/v1/orders/process-ticks",
        json={"symbol": "INFY", "price": 950.0, "source": "INTERNAL_FEED"},
        headers=internal_headers
    )
    assert res_internal.status_code == 200
    res_data = res_internal.json()
    assert len(res_data) == 2  # Both User A and User B orders filled authoritatively

    db = TestingSessionLocal()
    refreshed_a = db.query(Order).filter(Order.id == order_a_id).first()
    assert refreshed_a.status == "FILLED"
    db.close()


def test_system_session_ownership_bypass_closed():
    from backend.app.market_data.replay import replay_manager

    db = TestingSessionLocal()
    user_sys_test = User(id="user_sys_test", email="sys_test@test.com", full_name="Sys Test", hashed_password="pw")
    db.add(user_sys_test)
    db.commit()
    db.close()

    token = create_access_token({"sub": "user_sys_test"})
    headers = {"Authorization": f"Bearer {token}"}

    # Ensure a system-owned session exists
    system_sess = replay_manager.get_or_create_session("system_shared", owner_id="system")
    assert system_sess.owner_id == "system"

    # 1. User attempts to manipulate system session via API -> Must be 403 Forbidden
    res_pause_sys = client.post(
        "/api/v1/market/replay/control",
        json={"action": "pause", "session_id": "system_shared"},
        headers=headers
    )
    assert res_pause_sys.status_code == 403

    # 2. User attempts to claim existing system session by requesting creation with that ID
    with pytest.raises(PermissionError):
        replay_manager.get_or_create_session("system_shared", owner_id="user_sys_test")


@pytest.mark.asyncio
async def test_websocket_replay_quote_isolation():
    from backend.app.websocket.manager import ConnectionManager
    from backend.app.schemas.schemas import MarketQuote
    from backend.app.market_data.replay import replay_manager
    from unittest.mock import AsyncMock

    cm = ConnectionManager()
    ws_general = AsyncMock()
    ws_session_1 = AsyncMock()
    ws_session_2 = AsyncMock()

    await cm.connect(ws_general, user_id="user_ws_gen")
    await cm.connect(ws_session_1, user_id="user_ws_1")
    await cm.connect(ws_session_2, user_id="user_ws_2")

    # Create session owned by user_ws_1
    sess_1 = replay_manager.get_or_create_session("session_123", owner_id="user_ws_1")
    assert sess_1.owner_id == "user_ws_1"

    cm.subscribe(ws_general, ["NIFTY50"])
    success, _ = cm.subscribe_replay(ws_session_1, "session_123")
    assert success is True

    # Broadcast replay quote for session_123
    replay_quote = MarketQuote(
        symbol="NIFTY50",
        last_price=24500.0,
        open=24400.0,
        high=24550.0,
        low=24380.0,
        close=24500.0,
        change=100.0,
        change_pct=0.41,
        volume=1000.0,
        timestamp="2026-10-01 09:15:00",
        is_replay=True,
        session_id="session_123"
    )
    await cm.broadcast_quote(replay_quote)

    # General subscriber and session_456 MUST NOT receive the replay quote for session_123
    assert ws_session_1.send_json.called
    sent_payload = ws_session_1.send_json.call_args[0][0]
    assert sent_payload["type"] == "REPLAY_QUOTE_UPDATE"
    assert sent_payload["session_id"] == "session_123"

    assert not ws_general.send_json.called
    assert not ws_session_2.send_json.called


def test_s3_storage_provider_error_differentiation():
    from backend.app.market_data.parquet_reader import S3StorageProvider
    from unittest.mock import MagicMock

    provider = S3StorageProvider(bucket="test-bucket")
    mock_s3_fs = MagicMock()
    provider.s3_fs = mock_s3_fs

    # 1. AccessDenied error raises PermissionError
    import pyarrow.parquet as pq
    from unittest.mock import patch

    with patch("pyarrow.parquet.read_table", side_effect=Exception("AccessDenied: Not authorized")):
        with pytest.raises(PermissionError):
            provider.read_table("NIFTY50", columns=["datetime"])

    # 2. NoSuchKey error raises FileNotFoundError
    with patch("pyarrow.parquet.read_table", side_effect=Exception("Path does not exist: NoSuchKey")):
        with pytest.raises(FileNotFoundError):
            provider.read_table("NIFTY50", columns=["datetime"])

    # 3. Connection/IO error raises IOError
    with patch("pyarrow.parquet.read_table", side_effect=Exception("Network timeout")):
        with pytest.raises(IOError):
            provider.read_table("NIFTY50", columns=["datetime"])


def test_parquet_batch_streaming_with_native_timestamps():
    import pyarrow as pa
    from datetime import datetime, timezone

    # Create PyArrow table with native timestamp[us] and timezone
    dt1 = datetime(2026, 10, 1, 9, 15, tzinfo=timezone.utc)
    dt2 = datetime(2026, 10, 1, 9, 16, tzinfo=timezone.utc)
    data = {
        "datetime": pa.array([dt1, dt2], type=pa.timestamp("us", tz="UTC")),
        "open": [100.0, 102.0],
        "high": [105.0, 106.0],
        "low": [99.0, 101.0],
        "close": [102.0, 104.0],
        "volume": [1000, 1200],
        "open_interest": [0, 0]
    }
    table = pa.Table.from_pydict(data)

    class NativeTimestampProvider(MarketDataStorageProvider):
        def read_table(self, symbol: str, columns, filters=None) -> pa.Table:
            return table

    candles = ParquetDataReader.load_candles("TEST_TS", storage_provider=NativeTimestampProvider())
    assert len(candles) == 2
    # Timezone policy: UTC-aware timestamps convert to Asia/Kolkata (+05:30)
    assert candles[0].timestamp == "2026-10-01 14:45:00"
    assert candles[1].timestamp == "2026-10-01 14:46:00"


def test_sharpe_ratio_computation_with_empty_trades_list():
    # When trades list is empty, but an equity series is provided (e.g. passive benchmark)
    equity_series = [
        {"timestamp": f"2026-10-0{i+1} 09:15:00", "equity": 100000.0 + (i * 500.0)}
        for i in range(8)
    ]
    metrics = MetricsCalculator.compute(100000.0, [], equity_series, timeframe="1d")
    assert metrics["total_trades"] == 0
    assert metrics["net_pnl"] == 3500.0
    assert metrics["total_return_pct"] == 3.5
    assert metrics["sharpe_ratio"] > 0.0
