import pytest
from backend.app.schemas.schemas import (
    BacktestTradeSchema, BacktestRequest, StrategyCreate, ConditionGroup, IndicatorCondition, Candle
)
from backend.app.backtesting.metrics import MetricsCalculator
from backend.app.backtesting.engine import BacktestEngine
from backend.app.indicators.engine import IndicatorEngine
from backend.app.strategy_engine.evaluator import StrategyEvaluator
from backend.app.indicators.vwap import calculate_vwap

def test_frequency_aware_sharpe_ratio():
    # 10 equity points with small consistent gains
    equity_series = [
        {"timestamp": f"2026-10-01 09:{15+i}:00", "equity": 100000.0 + (i * 200.0)}
        for i in range(10)
    ]
    trades = [
        BacktestTradeSchema(
            symbol="NIFTY50",
            side="BUY",
            entry_time="2026-10-01 09:15:00",
            entry_price=24000.0,
            exit_time="2026-10-01 09:24:00",
            exit_price=24200.0,
            quantity=50,
            pnl=1800.0,
            charges=50.0,
            exit_reason="SIGNAL"
        )
    ]

    metrics_1d = MetricsCalculator.compute(100000.0, trades, equity_series, timeframe="1d")
    metrics_1m = MetricsCalculator.compute(100000.0, trades, equity_series, timeframe="1m")

    # Due to sqrt(N) where N_1m = 94,500 vs N_1d = 252, Sharpe for 1m is significantly higher
    assert metrics_1m["sharpe_ratio"] > metrics_1d["sharpe_ratio"]


def test_intrabar_collision_prioritizes_stop_loss():
    # Candle where both SL and Target are breached
    candles = [
        # Candle 0: entry signal setup
        Candle(timestamp="2026-10-01 09:15:00", open=100.0, high=102.0, low=99.0, close=101.0, volume=1000),
        # Candle 1: opens at 101.0, fills entry
        Candle(timestamp="2026-10-01 09:16:00", open=101.0, high=102.0, low=100.5, close=101.5, volume=1000),
        # Candle 2: wild candle where low = 90.0 (below 2% SL) and high = 115.0 (above 4% Target)
        Candle(timestamp="2026-10-01 09:17:00", open=101.5, high=115.0, low=90.0, close=105.0, volume=5000),
    ]

    strategy = StrategyCreate(
        name="Collision Test Strategy",
        instrument="TEST",
        timeframe="1m",
        stop_loss_pct=2.0,
        target_pct=4.0,
        position_size=10,
        entry_conditions=ConditionGroup(
            logic="AND",
            conditions=[
                IndicatorCondition(
                    indicator="PRICE",
                    params={},
                    operator="GREATER_THAN",
                    compare_to="VALUE",
                    compare_value=0.0
                )
            ]
        ),
        exit_conditions=ConditionGroup(
            logic="OR",
            conditions=[]
        )
    )

    req = BacktestRequest(
        symbol="TEST",
        start_date="2026-10-01",
        end_date="2026-10-01",
        timeframe="1m",
        initial_capital=100000.0,
        slippage_pct=0.0,
        brokerage_per_trade=0.0
    )

    # Pad candles to satisfy min 30 threshold
    padded_candles = candles + [
        Candle(timestamp=f"2026-10-01 09:{18+i}:00", open=100.0, high=101.0, low=99.0, close=100.0, volume=500)
        for i in range(30)
    ]

    res = BacktestEngine.run(req, strategy, candles=padded_candles)
    # The trade triggered at candle 2 should have exited via STOP_LOSS due to collision conservatism
    sl_trades = [t for t in res.trades if t.exit_reason == "STOP_LOSS"]
    assert len(sl_trades) >= 1
    assert sl_trades[0].exit_reason == "STOP_LOSS"


def test_intrabar_gap_down_execution():
    # Gap down: Candle opens BELOW the stop loss price
    # Candle 0 & 1 setup entry signal at idx=1
    # Candle 2 executes entry at Open 100.0 (SL = 98.0)
    # Candle 3 opens at 95.0 (gapped below 98.0)
    candles = [
        Candle(timestamp="2026-10-01 09:15:00", open=100.0, high=102.0, low=99.0, close=100.0, volume=1000),
        Candle(timestamp="2026-10-01 09:16:00", open=100.0, high=101.0, low=99.5, close=100.0, volume=1000),
        Candle(timestamp="2026-10-01 09:17:00", open=100.0, high=101.0, low=99.0, close=100.0, volume=1000),
        Candle(timestamp="2026-10-01 09:18:00", open=95.0, high=96.0, low=94.0, close=95.5, volume=5000),
    ] + [
        Candle(timestamp=f"2026-10-01 09:{19+i}:00", open=95.0, high=96.0, low=94.0, close=95.0, volume=500)
        for i in range(30)
    ]

    strategy = StrategyCreate(
        name="Gap Down Test",
        instrument="TEST",
        timeframe="1m",
        stop_loss_pct=2.0,
        target_pct=10.0,
        position_size=10,
        entry_conditions=ConditionGroup(
            logic="AND",
            conditions=[
                IndicatorCondition(
                    indicator="PRICE",
                    params={},
                    operator="GREATER_THAN",
                    compare_to="VALUE",
                    compare_value=0.0
                )
            ]
        ),
        exit_conditions=ConditionGroup(
            logic="OR",
            conditions=[]
        )
    )

    req = BacktestRequest(
        symbol="TEST",
        start_date="2026-10-01",
        end_date="2026-10-01",
        timeframe="1m",
        initial_capital=100000.0,
        slippage_pct=0.0,
        brokerage_per_trade=0.0
    )

    res = BacktestEngine.run(req, strategy, candles=candles)
    sl_trades = [t for t in res.trades if t.exit_reason == "STOP_LOSS"]
    assert len(sl_trades) >= 1
    # In gap-down, fill basis must be the open price (95.0), NOT the SL price (98.0)
    assert sl_trades[0].exit_price == 95.0


def test_macd_and_bollinger_indicators_in_evaluator():
    # Verify that multi-series indicators (MACD, Bollinger Bands) correctly unwrap to List[Optional[float]]
    candles = [
        Candle(
            timestamp=f"2026-10-01 09:{15+i}:00",
            open=100.0 + i,
            high=102.0 + i,
            low=98.0 + i,
            close=101.0 + i,
            volume=1000.0
        )
        for i in range(40)
    ]

    macd_series = IndicatorEngine.compute(candles, "MACD", {"fast_period": 12, "slow_period": 26, "signal_period": 9})
    assert isinstance(macd_series, list)
    assert len(macd_series) == 40

    bb_series = IndicatorEngine.compute(candles, "BOLLINGER", {"period": 20, "std_dev": 2.0})
    assert isinstance(bb_series, list)
    assert len(bb_series) == 40


def test_vwap_daily_session_reset():
    # Two days of candles: Day 1 (2 candles), Day 2 (2 candles)
    timestamps = [
        "2026-10-01 15:28:00",
        "2026-10-01 15:29:00",
        "2026-10-02 09:15:00",
        "2026-10-02 09:16:00"
    ]
    highs = [100.0, 102.0, 110.0, 112.0]
    lows = [98.0, 100.0, 108.0, 110.0]
    closes = [99.0, 101.0, 109.0, 111.0]
    volumes = [1000, 1000, 2000, 2000]

    vwap = calculate_vwap(highs, lows, closes, volumes, timestamps=timestamps, session_reset=True)

    # On Day 2 first candle (index 2): typical price = (110+108+109)/3 = 109.0
    # Since it's a new session, VWAP should reset and equal exactly 109.0, NOT average with Day 1
    assert round(vwap[2], 2) == 109.0
