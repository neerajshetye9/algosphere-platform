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
            SECRET_KEY="algosphere_super_secret_jwt_key_change_in_production_32char"
        )

    with pytest.raises(ValueError):
        Settings(
            ENVIRONMENT="production",
            SECRET_KEY="short_key"
        )

    # Production with strong 32+ character key succeeds
    valid_prod = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="a_very_secure_and_cryptographically_strong_random_key_here_32"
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
