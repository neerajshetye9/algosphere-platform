from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import Base
from backend.app.models.entities import Position, User
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.schemas.schemas import OrderCreate


def test_replay_bar_fills_limits_and_marks_paper_position_to_replay_price():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        db.add(User(id="replay-user", email="replay@example.test", full_name="Replay", hashed_password="pw"))
        db.commit()

        market_buy = PaperTradingEngine.execute_simulated_order(
            db, "replay-user", OrderCreate(symbol="TCS", side="BUY", quantity=2), 100.0
        )
        assert market_buy.status == "FILLED"

        pending_limit = PaperTradingEngine.execute_simulated_order(
            db,
            "replay-user",
            OrderCreate(symbol="TCS", side="BUY", order_type="LIMIT", quantity=1, limit_price=95.0),
            100.0,
        )
        assert pending_limit.status == "PENDING"

        filled = PaperTradingEngine.process_market_tick(
            db,
            symbol="TCS",
            current_market_price=98.0,
            user_id="replay-user",
            source="HISTORICAL_REPLAY",
            timestamp="2026-10-01T10:00:00",
            bar_open=98.0,
            bar_high=101.0,
            bar_low=94.0,
        )

        assert len(filled) == 1
        assert filled[0].id == pending_limit.id
        assert filled[0].status == "FILLED"
        assert filled[0].average_price == 95.0  # limit price is not worsened by slippage
        position = db.query(Position).filter_by(user_id="replay-user", symbol="TCS").one()
        assert position.quantity == 3
        assert position.current_price == 98.0
        assert position.unrealized_pnl < 0
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
