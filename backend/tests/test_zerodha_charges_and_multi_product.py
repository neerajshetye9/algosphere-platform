import asyncio
from datetime import date, datetime
from zoneinfo import ZoneInfo
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models.entities import Order, Position, Trade, User, UserPreference
from backend.app.schemas.schemas import (
    OrderCreate, OrderModifyRequest, WalletFundRequest
)
from backend.app.backtesting.costs import BrokerageSettings, CostModel, ZerodhaChargeCalculator
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.core.exceptions import InsufficientFundsException, InvalidOrderException
from backend.app.core.security import create_access_token
from backend.app.market_data.redis_bus import InProcessLeaderLease, InProcessMarketDataBus
from backend.app.market_data.upstox_historical import (
    Candle, HistoricalIngestionManager, UpstoxHistoricalCache, UpstoxHistoricalClient
)

IST = ZoneInfo("Asia/Kolkata")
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
def setup_db():
    prev_override = app.dependency_overrides.get(get_db)
    Base.metadata.create_all(bind=test_engine)
    app.dependency_overrides[get_db] = override_get_db
    yield
    if prev_override is not None:
        app.dependency_overrides[get_db] = prev_override
    else:
        app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(bind=test_engine)


def test_zerodha_exact_statutory_charges_across_all_products():
    # 1. Equity Delivery (CNC): Rs 0 brokerage, 0.1% STT both sides, 0.015% stamp on buy
    cnc_buy = ZerodhaChargeCalculator.calculate(
        quantity=100, price=1000.0, side="BUY", product_type="CNC", instrument_type="EQ", segment="NSE_EQ"
    )
    assert cnc_buy.brokerage == 0.0
    assert cnc_buy.stt_ctt == 100.0  # 0.1% of 100,000
    assert cnc_buy.stamp_duty == 15.0  # 0.015% of 100,000
    assert cnc_buy.exchange_txn == 3.07  # 0.00307% of 100,000
    assert cnc_buy.sebi_charges == 0.10
    assert cnc_buy.gst == round((0.0 + 3.07 + 0.10) * 0.18, 2)

    # 2. Equity Intraday (MIS): min(20, 0.03%) per order, STT 0.025% sell only
    mis_small = ZerodhaChargeCalculator.calculate(
        quantity=100, price=100.0, side="BUY", product_type="MIS", instrument_type="EQ", segment="NSE_EQ"
    )
    assert mis_small.brokerage == 3.0  # 0.03% of 10,000 = Rs 3 (< Rs 20)
    mis_sell = ZerodhaChargeCalculator.calculate(
        quantity=100, price=1000.0, side="SELL", product_type="MIS", instrument_type="EQ", segment="NSE_EQ"
    )
    assert mis_sell.brokerage == 20.0  # 0.03% of 100k = 30 -> capped at 20
    assert mis_sell.stt_ctt == 25.0  # 0.025% sell only
    assert mis_sell.stamp_duty == 0.0

    # 3. Equity Futures: 0.05% STT sell, 0.00183% NSE txn
    fut_sell = ZerodhaChargeCalculator.calculate(
        quantity=75, price=24000.0, side="SELL", product_type="NRML", instrument_type="FUT", segment="NSE_FO"
    )
    assert fut_sell.brokerage == 20.0
    assert fut_sell.stt_ctt == round(75 * 24000.0 * 0.0005, 2)
    assert fut_sell.exchange_txn == round(75 * 24000.0 * 0.0000183, 2)

    # 4. Equity Options: flat Rs 20, 0.15% STT sell on premium, 0.03553% NSE txn
    opt_sell = ZerodhaChargeCalculator.calculate(
        quantity=75, price=200.0, side="SELL", product_type="NRML", instrument_type="CE", segment="NSE_FO"
    )
    assert opt_sell.brokerage == 20.0
    assert opt_sell.stt_ctt == round(15000.0 * 0.0015, 2)
    assert opt_sell.exchange_txn == round(15000.0 * 0.0003553, 2)

    # 5. Commodity Futures & Options (MCX CTT: 0.01% on Fut sell, 0.05% on Opt sell)
    mcx_fut = ZerodhaChargeCalculator.calculate(
        quantity=100, price=6000.0, side="SELL", product_type="NRML", instrument_type="FUT", segment="MCX_FO", exchange="MCX"
    )
    assert mcx_fut.stt_ctt == round(600000.0 * 0.0001, 2)
    assert mcx_fut.exchange_txn == round(600000.0 * 0.000021, 2)

    # 6. Variable custom brokerage preserves locked Indian statutory levies
    custom_cfg = BrokerageSettings(mode="CUSTOM", flat_per_order=50.0, pct_cap=0.05, options_flat=10.0)
    opt_custom = ZerodhaChargeCalculator.calculate(
        quantity=75, price=200.0, side="SELL", product_type="NRML", instrument_type="CE", segment="NSE_FO", brokerage_cfg=custom_cfg
    )
    assert opt_custom.brokerage == 10.0
    assert opt_custom.stt_ctt == opt_sell.stt_ctt
    assert opt_custom.exchange_txn == opt_sell.exchange_txn
    assert opt_custom.sebi_charges == opt_sell.sebi_charges


def test_l1_bid_ask_slippage_and_mis_short_selling():
    db = TestingSessionLocal()
    db.add(User(id="u_mis", email="mis@test.com", full_name="MIS User", hashed_password="pw"))
    db.commit()

    PaperTradingEngine.get_or_create_portfolio(db, "u_mis", default_capital=100000.0)

    # CNC short selling must be rejected
    with pytest.raises(InvalidOrderException):
        PaperTradingEngine.execute_simulated_order(
            db, "u_mis", OrderCreate(symbol="RELIANCE", side="SELL", product_type="CNC", quantity=10), 1000.0
        )

    # MIS short selling succeeds with 20% margin and fills at L1 bid_price
    short_ord = PaperTradingEngine.execute_simulated_order(
        db,
        "u_mis",
        OrderCreate(symbol="RELIANCE", side="SELL", product_type="MIS", quantity=100),
        current_market_price=1000.0,
        bid_price=999.5,
        ask_price=1000.5,
    )
    assert short_ord.status == "FILLED"
    assert short_ord.average_price == 999.5

    pos = db.query(Position).filter_by(user_id="u_mis", symbol="RELIANCE", product_type="MIS").one()
    assert pos.quantity == -100
    assert pos.margin_blocked == round(100 * 999.5 * 0.20, 2)

    # Cover at ask_price 989.5 -> profitable short!
    cover_ord = PaperTradingEngine.execute_simulated_order(
        db,
        "u_mis",
        OrderCreate(symbol="RELIANCE", side="BUY", product_type="MIS", quantity=100),
        current_market_price=989.0,
        bid_price=989.0,
        ask_price=989.5,
    )
    assert cover_ord.average_price == 989.5
    summary = PaperTradingEngine.get_portfolio_summary(db, "u_mis")
    assert summary.realized_pnl > 0
    # Exact accounting invariant: cash == initial_capital + realized_pnl
    assert round(summary.available_cash, 2) == round(100000.0 + summary.realized_pnl, 2)
    db.close()


def test_bracket_sl_tp_oco_and_chart_drag_modify():
    db = TestingSessionLocal()
    db.add(User(id="u_br", email="br@test.com", full_name="Bracket User", hashed_password="pw"))
    db.commit()
    PaperTradingEngine.get_or_create_portfolio(db, "u_br", default_capital=500000.0)

    # Place BUY with attached SL & TP
    entry = PaperTradingEngine.execute_simulated_order(
        db,
        "u_br",
        OrderCreate(
            symbol="TCS",
            side="BUY",
            product_type="MIS",
            order_type="MARKET",
            quantity=10,
            stop_loss_price=3400.0,
            target_price=3600.0,
        ),
        current_market_price=3500.0,
        bid_price=3500.0,
        ask_price=3500.0,
    )
    assert entry.status == "FILLED"

    legs = db.query(Order).filter_by(user_id="u_br", parent_order_id=entry.id).all()
    assert len(legs) == 2
    sl_leg = next(o for o in legs if o.order_role == "SL")
    tp_leg = next(o for o in legs if o.order_role == "TP")
    assert sl_leg.stop_price == 3400.0
    assert tp_leg.limit_price == 3600.0

    # Simulate dragging SL line on chart from 3400 -> 3450
    modified_sl = PaperTradingEngine.modify_order(
        db, "u_br", sl_leg.id, OrderModifyRequest(stop_price=3450.0)
    )
    assert modified_sl.stop_price == 3450.0

    # Trigger TP on market tick -> TP fills and SL OCO sibling cancels automatically!
    filled = PaperTradingEngine.process_market_tick(
        db,
        symbol="TCS",
        current_market_price=3605.0,
        user_id="u_br",
        bar_open=3595.0,
        bar_high=3610.0,
        bar_low=3590.0,
    )
    assert len(filled) == 1
    assert filled[0].id == tp_leg.id
    db.refresh(sl_leg)
    assert sl_leg.status == "CANCELLED"
    pos = db.query(Position).filter_by(user_id="u_br", symbol="TCS").one()
    assert pos.quantity == 0
    db.close()


def test_variable_virtual_cash_and_per_user_chart_state_isolation():
    db = TestingSessionLocal()
    db.add(User(id="user_a", email="a@test.com", full_name="User A", hashed_password="pw"))
    db.add(User(id="user_b", email="b@test.com", full_name="User B", hashed_password="pw"))
    db.commit()

    headers_a = {"Authorization": f"Bearer {create_access_token({'sub': 'user_a'})}"}
    headers_b = {"Authorization": f"Bearer {create_access_token({'sub': 'user_b'})}"}

    # Deposit & withdraw custom virtual cash for User A
    dep = client.post("/api/v1/portfolio/funds", json={"action": "DEPOSIT", "amount": 250000, "note": "Top up"}, headers=headers_a)
    assert dep.status_code == 200
    assert dep.json()["available_cash"] == 1250000.0

    wdr = client.post("/api/v1/portfolio/funds", json={"action": "WITHDRAW", "amount": 50000, "note": "Payout"}, headers=headers_a)
    assert wdr.status_code == 200
    assert wdr.json()["available_cash"] == 1200000.0

    # User B balance remains completely untouched at default 10,00,000
    port_b = client.get("/api/v1/portfolio", headers=headers_b).json()
    assert port_b["available_cash"] == 1000000.0

    # User A saves chart state; User B cannot see User A's layout/drawings
    save_a = client.put(
        "/api/v1/auth/chart-state",
        json={"instrument_key": "NSE_EQ|INE002A01018", "timeframe": "15m", "layout_json": {"theme": "dark", "tag": "A_ONLY"}},
        headers=headers_a,
    )
    assert save_a.status_code == 200

    read_b = client.get("/api/v1/auth/chart-state?instrument_key=NSE_EQ|INE002A01018", headers=headers_b)
    assert read_b.status_code == 200
    assert read_b.json()["layout_json"] is None
    assert read_b.json()["timeframe"] == "5m"
    db.close()


def test_upstox_intraday_merge_and_inprocess_bus(tmp_path):
    today = datetime.now(IST).date()
    yesterday = date.fromordinal(today.toordinal() - 1)

    async def fake_window(key, unit, interval, s, e):
        return [Candle(datetime(yesterday.year, yesterday.month, yesterday.day, 9, 15, tzinfo=IST), 100, 102, 99, 101, 500)]

    async def fake_intraday(key, unit, interval):
        return [Candle(datetime(today.year, today.month, today.day, 9, 15, tzinfo=IST), 101, 105, 100, 104, 800)]

    cache = UpstoxHistoricalCache(tmp_path / "cache")
    mgr = HistoricalIngestionManager(fake_window, cache, fetch_intraday=fake_intraday)
    bars, _ = asyncio.run(mgr.get_candles("NSE_EQ|TEST", "minutes", 5, yesterday, today, include_intraday=True))
    assert len(bars) == 2
    assert bars[-1].close == 104.0

    # InProcessMarketDataBus fans out tick without Redis
    async def exercise_bus():
        bus = InProcessMarketDataBus()
        lease = InProcessLeaderLease()
        assert await lease.acquire() is True
        received = []

        async def consumer():
            async for item in bus.listen():
                received.append(item)
                break

        task = asyncio.create_task(consumer())
        await asyncio.sleep(0.01)
        await bus.publish({"source": "UPSTOX_MARKET_FEED_V3", "symbol": "RELIANCE", "last_price": 2950.0})
        await task
        await bus.close()
        return received

    events = asyncio.run(exercise_bus())
    assert len(events) == 1
    assert events[0]["last_price"] == 2950.0


def test_independent_sl_tp_modes_option_margin_and_trade_summary():
    db = TestingSessionLocal()
    user = User(id="u_fno", email="fno@test.com", full_name="FnO User", hashed_password="pw")
    db.add(user)
    db.commit()
    token = create_access_token({"sub": user.id})
    headers = {"Authorization": f"Bearer {token}"}

    PaperTradingEngine.get_or_create_portfolio(db, user.id, default_capital=500000.0)

    # Option Buying requires 100% full premium (NO 5x leverage) and flat Rs 20 brokerage on BUY & SELL
    opt_preview = client.post(
        "/api/v1/orders/preview-charges",
        json={
            "symbol": "NIFTY 25000 CE",
            "exchange": "NSE",
            "segment": "NSE_FO",
            "product_type": "MIS",
            "instrument_type": "CE",
            "side": "BUY",
            "quantity": 75,
            "price": 424.0,
        },
        headers=headers,
    )
    assert opt_preview.status_code == 200
    prev_data = opt_preview.json()
    assert prev_data["required_margin"] == round(75 * 424.0, 2)  # 100% full premium, no 5x
    assert prev_data["breakdown"]["brokerage"] == 20.0

    # Place Option BUY order with ONLY Stop Loss (SL-L trigger=420, limit=419.5) and NO Target
    ord_entry = PaperTradingEngine.execute_simulated_order(
        db,
        user.id,
        OrderCreate(
            symbol="NIFTY 25000 CE",
            exchange="NSE",
            segment="NSE_FO",
            product_type="NRML",
            instrument_type="CE",
            lot_size=75,
            side="BUY",
            order_type="MARKET",
            quantity=75,
            stop_loss_price=420.0,
            stop_loss_limit_price=419.5,
            stop_loss_execution="LIMIT",
        ),
        current_market_price=424.0,
    )
    assert ord_entry.status == "FILLED"
    pending_legs = db.query(Order).filter(Order.user_id == user.id, Order.status == "PENDING").all()
    assert len(pending_legs) == 1
    assert pending_legs[0].order_role == "SL"
    assert pending_legs[0].stop_price == 420.0
    assert pending_legs[0].limit_price == 419.5

    # Independently add TP (MARKET-on-touch) via /bracket without overwriting existing SL
    pos = db.query(Position).filter(Position.user_id == user.id).first()
    br_res = client.post(
        f"/api/v1/orders/positions/{pos.id}/bracket",
        json={"target_price": 435.0, "target_execution": "MARKET"},
        headers=headers,
    )
    assert br_res.status_code == 200
    pending_after = db.query(Order).filter(Order.user_id == user.id, Order.status == "PENDING").all()
    roles = {o.order_role: o for o in pending_after}
    assert set(roles.keys()) == {"SL", "TP"}
    assert roles["TP"].limit_price == 435.0
    assert roles["TP"].stop_price == 435.0

    # Clear SL only via clear_stop_loss, keeping TP intact
    br_clear = client.post(
        f"/api/v1/orders/positions/{pos.id}/bracket",
        json={"clear_stop_loss": True},
        headers=headers,
    )
    assert br_clear.status_code == 200
    pending_tp_only = db.query(Order).filter(Order.user_id == user.id, Order.status == "PENDING").all()
    assert [o.order_role for o in pending_tp_only] == ["TP"]

    # Touch target 435 -> TP MARKET fills and creates FIFO closed round-trip summary
    PaperTradingEngine.process_market_tick(db, symbol="NIFTY 25000 CE", current_market_price=436.0, user_id=user.id)
    summary_res = client.get("/api/v1/trades/summary", headers=headers)
    assert summary_res.status_code == 200
    summary = summary_res.json()
    assert len(summary["closed_trades"]) == 1
    closed = summary["closed_trades"][0]
    assert closed["symbol"] == "NIFTY 25000 CE"
    assert closed["product_type"] == "NRML"
    assert closed["quantity"] == 75
    assert closed["buy_price"] > 0
    assert closed["sell_price"] > closed["buy_price"]
    assert closed["brokerage"] == 40.0  # Rs 20 buy + Rs 20 sell
    assert closed["net_pnl"] == round(closed["gross_pnl"] - closed["total_charges"], 2)
    db.close()
