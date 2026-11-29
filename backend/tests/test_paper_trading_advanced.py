import pytest
from decimal import Decimal
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import Base
from backend.app.models.entities import User, VirtualPortfolio, Position, Order, Trade
from backend.app.schemas.schemas import OrderCreate
from backend.app.paper_trading.engine import PaperTradingEngine

TEST_DB_URL = "sqlite:///:memory:"
engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

@pytest.fixture(autouse=True)
def setup_db():
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


def test_market_order_and_acquisition_cost_capitalization():
    db = TestingSessionLocal()
    user = User(id="user_pt_1", email="pt1@example.com", full_name="PT User 1", hashed_password="pw")
    db.add(user)
    db.commit()

    portfolio = PaperTradingEngine.get_or_create_portfolio(db, "user_pt_1", default_capital=100000.0)
    assert portfolio.available_cash == 100000.0

    # Market BUY: 10 units at current market price 1000.0
    order_in = OrderCreate(
        symbol="RELIANCE",
        side="BUY",
        order_type="MARKET",
        quantity=10
    )
    order = PaperTradingEngine.execute_simulated_order(db, "user_pt_1", order_in, current_market_price=1000.0)

    assert order.status == "FILLED"
    assert order.filled_quantity == 10

    # Charges: brokerage (20.0) + exchange turnover (0.00345%) + gst (18% on brokerage)
    expected_charges = order.charges
    assert expected_charges > 0

    # Total cost = 10 * 1000 + charges
    # Average buy price capitalized: (10000 + charges) / 10 > 1000.0
    pos = db.query(Position).filter(Position.user_id == "user_pt_1", Position.symbol == "RELIANCE").first()
    assert pos is not None
    assert pos.quantity == 10
    assert pos.average_buy_price > 1000.0

    # Cash deducted correctly
    expected_cash = round(100000.0 - (10 * order.average_price + expected_charges), 2)
    assert round(portfolio.available_cash, 2) == expected_cash
    db.close()


def test_untriggered_and_triggered_limit_orders():
    db = TestingSessionLocal()
    user = User(id="user_pt_2", email="pt2@example.com", full_name="PT User 2", hashed_password="pw")
    db.add(user)
    db.commit()

    portfolio = PaperTradingEngine.get_or_create_portfolio(db, "user_pt_2", default_capital=50000.0)

    # Limit BUY with limit 900.0 when market price is 1000.0 -> Must NOT fill, status PENDING
    order_in = OrderCreate(
        symbol="TCS",
        side="BUY",
        order_type="LIMIT",
        limit_price=900.0,
        quantity=5
    )
    order = PaperTradingEngine.execute_simulated_order(db, "user_pt_2", order_in, current_market_price=1000.0)

    assert order.status == "PENDING"
    # Position must not be created yet
    pos = db.query(Position).filter(Position.user_id == "user_pt_2", Position.symbol == "TCS").first()
    assert pos is None

    # Test Order Cancellation
    cancelled_order = PaperTradingEngine.cancel_order(db, "user_pt_2", order.id)
    assert cancelled_order.status == "CANCELLED"

    # Triggered Limit BUY with limit 1050.0 when market price is 1000.0 -> Executable, status FILLED
    order_in_2 = OrderCreate(
        symbol="TCS",
        side="BUY",
        order_type="LIMIT",
        limit_price=1050.0,
        quantity=5
    )
    order_2 = PaperTradingEngine.execute_simulated_order(db, "user_pt_2", order_in_2, current_market_price=1000.0)
    assert order_2.status == "FILLED"
    assert order_2.average_price <= 1050.0
    db.close()


def test_sell_order_realized_pnl_accounting():
    db = TestingSessionLocal()
    user = User(id="user_pt_3", email="pt3@example.com", full_name="PT User 3", hashed_password="pw")
    db.add(user)
    db.commit()

    portfolio = PaperTradingEngine.get_or_create_portfolio(db, "user_pt_3", default_capital=50000.0)

    # Buy 10 units at 1000.0
    buy_in = OrderCreate(symbol="INFY", side="BUY", order_type="MARKET", quantity=10)
    buy_order = PaperTradingEngine.execute_simulated_order(db, "user_pt_3", buy_in, current_market_price=1000.0)
    assert buy_order.status == "FILLED"

    # Sell 10 units at 1200.0
    sell_in = OrderCreate(symbol="INFY", side="SELL", order_type="MARKET", quantity=10)
    sell_order = PaperTradingEngine.execute_simulated_order(db, "user_pt_3", sell_in, current_market_price=1200.0)
    assert sell_order.status == "FILLED"

    # Position should now be 0
    pos = db.query(Position).filter(Position.user_id == "user_pt_3", Position.symbol == "INFY").first()
    assert pos.quantity == 0

    # Net realized PnL must be > 0 and accurately reflect gross profit minus charges
    assert portfolio.realized_pnl > 0
    db.close()
