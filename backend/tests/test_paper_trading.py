import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from backend.app.database import Base
from backend.app.models.entities import User, VirtualPortfolio, Position
from backend.app.schemas.schemas import OrderCreate
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.core.exceptions import InsufficientFundsException

@pytest.fixture
def db_session():
    test_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=test_engine)
    TestingSessionLocal = sessionmaker(bind=test_engine)
    db = TestingSessionLocal()
    yield db
    db.close()

def test_paper_trading_buy_and_sell(db_session):
    user_id = "test-user-123"
    portfolio = PaperTradingEngine.get_or_create_portfolio(db_session, user_id, default_capital=100000.0)
    assert portfolio.available_cash == 100000.0

    # 1. Execute BUY
    order_buy = OrderCreate(
        symbol="RELIANCE",
        side="BUY",
        order_type="MARKET",
        quantity=10
    )
    # Market price 2500.0 -> slippage +0.05% = 2501.25 -> 10 shares = 25012.50 + charges
    filled_buy = PaperTradingEngine.execute_simulated_order(
        db_session, user_id, order_buy, current_market_price=2500.0
    )
    assert filled_buy.status == "FILLED"
    assert filled_buy.filled_quantity == 10
    
    pos = db_session.query(Position).filter(Position.user_id == user_id, Position.symbol == "RELIANCE").first()
    assert pos is not None
    assert pos.quantity == 10

    # 2. Execute SELL with profit
    order_sell = OrderCreate(
        symbol="RELIANCE",
        side="SELL",
        order_type="MARKET",
        quantity=10
    )
    filled_sell = PaperTradingEngine.execute_simulated_order(
        db_session, user_id, order_sell, current_market_price=2600.0
    )
    assert filled_sell.status == "FILLED"
    
    summary = PaperTradingEngine.get_portfolio_summary(db_session, user_id)
    assert summary.realized_pnl > 0  # Profit made

def test_insufficient_funds_rejection(db_session):
    user_id = "broke-user-456"
    PaperTradingEngine.get_or_create_portfolio(db_session, user_id, default_capital=500.0)

    order_huge = OrderCreate(
        symbol="NIFTY50",
        side="BUY",
        order_type="MARKET",
        quantity=50
    )
    with pytest.raises(InsufficientFundsException):
        PaperTradingEngine.execute_simulated_order(
            db_session, user_id, order_huge, current_market_price=24000.0
        )
