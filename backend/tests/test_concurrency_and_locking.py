import os
import time
import pytest
from concurrent.futures import ThreadPoolExecutor, as_completed
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool
from sqlalchemy.exc import IntegrityError

from backend.app.database import Base
from backend.app.models.entities import User, Order, Position, VirtualPortfolio, Trade
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.schemas.schemas import OrderCreate


# Setup threaded DB engine for concurrency testing
MYSQL_URL = os.environ.get("MYSQL_TEST_URL")
if MYSQL_URL:
    engine = create_engine(MYSQL_URL, poolclass=QueuePool, pool_size=10, max_overflow=5)
else:
    # Local threaded SQLite with WAL mode and busy timeout
    import tempfile
    db_file = os.path.join(tempfile.gettempdir(), "concurrency_test.db")
    engine = create_engine(
        f"sqlite:///{db_file}?timeout=30",
        connect_args={"check_same_thread": False},
        poolclass=QueuePool,
        pool_size=10,
        max_overflow=5
    )

ConcurrencySessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(autouse=True)
def setup_concurrency_db():
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


def test_concurrent_tick_workers_single_fill_guarantee():
    """
    Simulate two concurrent workers attempting to fill the same pending order.
    Verifies that:
    - Exactly one worker succeeds in filling the order.
    - Exactly one Trade record is generated.
    - Portfolio cash, positions, and P&L are updated exactly once.
    """
    db_init = ConcurrencySessionLocal()
    user = User(id="user_race_1", email="race1@test.com", full_name="Race User 1", hashed_password="pw")
    db_init.add(user)
    db_init.commit()

    PaperTradingEngine.get_or_create_portfolio(db_init, "user_race_1", default_capital=100000.0)

    # Place pending LIMIT BUY: 10 @ 1000.0 (market @ 1200.0)
    order = PaperTradingEngine.execute_simulated_order(
        db_init, "user_race_1",
        OrderCreate(symbol="INFY", side="BUY", order_type="LIMIT", limit_price=1000.0, quantity=10),
        current_market_price=1200.0
    )
    order_id = order.id
    assert order.status == "PENDING"
    db_init.close()

    def worker_fill(worker_id: int):
        worker_db = ConcurrencySessionLocal()
        try:
            filled = PaperTradingEngine.process_market_tick(
                worker_db,
                symbol="INFY",
                current_market_price=950.0,
                source=f"WORKER_{worker_id}"
            )
            return len(filled)
        finally:
            worker_db.close()

    # Launch two workers simultaneously
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(worker_fill, i) for i in range(1, 3)]
        results = [f.result() for f in futures]

    # Combined fills across both threads: exactly one worker should have filled it
    assert sum(results) == 1

    # Verify database state
    db_verify = ConcurrencySessionLocal()
    refreshed_order = db_verify.query(Order).filter(Order.id == order_id).first()
    assert refreshed_order.status == "FILLED"
    assert refreshed_order.filled_quantity == 10

    # Exactly ONE trade must exist
    trades = db_verify.query(Trade).filter(Trade.order_id == order_id).all()
    assert len(trades) == 1
    assert trades[0].quantity == 10

    # Exactly ONE position
    positions = db_verify.query(Position).filter(Position.user_id == "user_race_1", Position.symbol == "INFY").all()
    assert len(positions) == 1
    assert positions[0].quantity == 10

    # Portfolio cash deducted for exactly ONE fill
    portfolio = db_verify.query(VirtualPortfolio).filter(VirtualPortfolio.user_id == "user_race_1").first()
    expected_spent = (trades[0].price * 10) + trades[0].charges
    assert abs(portfolio.available_cash - (100000.0 - expected_spent)) < 0.05
    db_verify.close()


def test_concurrent_cancel_racing_with_execution():
    """
    Simulate cancellation racing with order execution.
    Verifies that:
    - Either order is FILLED (with trade) or CANCELLED (no trade).
    - Never in an inconsistent intermediate or duplicated state.
    """
    db_init = ConcurrencySessionLocal()
    user = User(id="user_race_cancel", email="racecancel@test.com", full_name="Race Cancel", hashed_password="pw")
    db_init.add(user)
    db_init.commit()

    PaperTradingEngine.get_or_create_portfolio(db_init, "user_race_cancel", default_capital=100000.0)

    order = PaperTradingEngine.execute_simulated_order(
        db_init, "user_race_cancel",
        OrderCreate(symbol="TCS", side="BUY", order_type="LIMIT", limit_price=3000.0, quantity=5),
        current_market_price=3500.0
    )
    order_id = order.id
    db_init.close()

    def do_fill():
        db = ConcurrencySessionLocal()
        try:
            return PaperTradingEngine.process_market_tick(db, "TCS", 2900.0, source="RACE_TICK")
        finally:
            db.close()

    def do_cancel():
        db = ConcurrencySessionLocal()
        try:
            return PaperTradingEngine.cancel_order(db, "user_race_cancel", order_id)
        except Exception:
            return None
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f_fill = executor.submit(do_fill)
        f_cancel = executor.submit(do_cancel)
        f_fill.result()
        f_cancel.result()

    db_verify = ConcurrencySessionLocal()
    final_order = db_verify.query(Order).filter(Order.id == order_id).first()
    trades = db_verify.query(Trade).filter(Trade.order_id == order_id).all()

    if final_order.status == "FILLED":
        assert len(trades) == 1
    elif final_order.status == "CANCELLED":
        assert len(trades) == 0
    else:
        pytest.fail(f"Invalid terminal order status after race: {final_order.status}")
    db_verify.close()


def test_database_uniqueness_constraint_prevents_duplicate_trades():
    """
    Verifies that the database UniqueConstraint('order_id', name='uq_trade_order')
    strictly blocks duplicate trade insertions and triggers transaction rollback.
    """
    db = ConcurrencySessionLocal()
    user = User(id="user_uq_test", email="uq@test.com", full_name="UQ User", hashed_password="pw")
    db.add(user)
    db.commit()

    order = Order(
        user_id="user_uq_test",
        symbol="WIPRO",
        side="BUY",
        order_type="MARKET",
        quantity=20,
        status="FILLED"
    )
    db.add(order)
    db.commit()
    db.refresh(order)

    # Insert first trade
    trade1 = Trade(
        user_id="user_uq_test",
        order_id=order.id,
        symbol="WIPRO",
        side="BUY",
        quantity=20,
        price=500.0
    )
    db.add(trade1)
    db.commit()

    # Attempt to insert second trade for the SAME order -> Must fail with IntegrityError
    trade2 = Trade(
        user_id="user_uq_test",
        order_id=order.id,
        symbol="WIPRO",
        side="BUY",
        quantity=20,
        price=500.0
    )
    db.add(trade2)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    # Ensure only 1 trade exists
    trades_count = db.query(Trade).filter(Trade.order_id == order.id).count()
    assert trades_count == 1
    db.close()


def test_transaction_rollback_leaves_no_partial_financial_updates():
    """
    Verifies that an error midway through execution triggers a complete rollback,
    leaving no orphaned balances, corrupt positions, or partial trades.
    """
    db = ConcurrencySessionLocal()
    user = User(id="user_rb_test", email="rb@test.com", full_name="RB User", hashed_password="pw")
    db.add(user)
    db.commit()

    portfolio = PaperTradingEngine.get_or_create_portfolio(db, "user_rb_test", default_capital=50000.0)
    initial_cash = portfolio.available_cash
    initial_invested = portfolio.invested_amount

    order = PaperTradingEngine.execute_simulated_order(
        db, "user_rb_test",
        OrderCreate(symbol="SBIN", side="BUY", order_type="LIMIT", limit_price=600.0, quantity=10),
        current_market_price=700.0
    )
    order_id = order.id

    # Simulate an unexpected failure right during trade creation by corrupting trade constraint
    # or monkeypatching db.commit to raise an error
    class MockCommitFailure(Exception):
        pass

    original_commit = db.commit
    call_count = 0

    def faulty_commit():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise MockCommitFailure("Simulated DB Disk Write I/O Failure")
        original_commit()

    db.commit = faulty_commit

    # process_market_tick handles the exception, rolls back transaction cleanly
    PaperTradingEngine.process_market_tick(db, "SBIN", 550.0)

    db.commit = original_commit
    db.close()

    # Check that portfolio cash is intact and no trade or position was created
    db_verify = ConcurrencySessionLocal()
    p = db_verify.query(VirtualPortfolio).filter(VirtualPortfolio.user_id == "user_rb_test").first()
    assert p.available_cash == initial_cash
    assert p.invested_amount == initial_invested

    trades = db_verify.query(Trade).filter(Trade.order_id == order_id).all()
    assert len(trades) == 0

    positions = db_verify.query(Position).filter(Position.user_id == "user_rb_test").all()
    assert len(positions) == 0
    db_verify.close()


@pytest.mark.skipif(not MYSQL_URL, reason="MySQL integration test requires MYSQL_TEST_URL environment variable")
def test_mysql_aurora_row_level_locking_integration():
    """
    MySQL/Aurora engine compatibility check:
    Ensures that with_for_update() properly locks rows on InnoDB without dialect syntax errors.
    """
    db = ConcurrencySessionLocal()
    try:
        user = User(id="user_mysql_chk", email="mysql@test.com", full_name="MySQL Check", hashed_password="pw")
        db.add(user)
        db.commit()

        # Execute query with with_for_update()
        locked_user = db.query(User).filter(User.id == "user_mysql_chk").with_for_update().first()
        assert locked_user is not None
        assert locked_user.id == "user_mysql_chk"
    finally:
        db.close()
