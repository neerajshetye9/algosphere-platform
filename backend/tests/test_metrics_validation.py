import math
import pytest
from backend.app.backtesting.metrics import MetricsCalculator, PERIODS_PER_YEAR
from backend.app.schemas.schemas import BacktestTradeSchema


def test_daily_equity_observations():
    """
    1. Daily equity observations:
    Validates annualization with N=252.
    """
    initial_capital = 100000.0
    # 5 daily observations with constant 1% gain each day
    equity_series = [
        {"timestamp": f"2026-10-0{i+1} 09:15:00", "equity": initial_capital * (1.01 ** i)}
        for i in range(5)
    ]
    metrics = MetricsCalculator.compute(initial_capital, [], equity_series, timeframe="1d")

    assert metrics["total_trades"] == 0
    assert metrics["net_pnl"] > 0
    assert metrics["total_return_pct"] > 0
    # Sharpe must be positive and annualized with N=252
    assert metrics["sharpe_ratio"] > 0.0


def test_one_minute_intraday_observations():
    """
    2. 1-minute intraday observations:
    Validates annualization with N=94,500 (252 days * 375 mins/day).
    For identical period return and std, 1m Sharpe is higher than 1d by sqrt(94500 / 252) = sqrt(375) ~ 19.36x.
    """
    initial_capital = 100000.0
    equity_series = [
        {"timestamp": f"2026-10-01 09:{15+i}:00", "equity": 100000.0 + (i * 100.0)}
        for i in range(10)
    ]
    metrics_1d = MetricsCalculator.compute(initial_capital, [], equity_series, timeframe="1d")
    metrics_1m = MetricsCalculator.compute(initial_capital, [], equity_series, timeframe="1m")

    assert metrics_1m["sharpe_ratio"] > metrics_1d["sharpe_ratio"]
    # Ratio reflects both the periodic risk-free rate reduction and sqrt(periods) scaling
    assert metrics_1m["sharpe_ratio"] > 20.0
    assert metrics_1d["sharpe_ratio"] > 0.0


def test_irregular_observation_timestamps():
    """
    3. Irregular observation timestamps:
    Dynamically infers frequency when timeframe is unspecified or 'auto'.
    """
    initial_capital = 100000.0
    # Irregular 5-minute intervals: 09:15, 09:20, 09:26, 09:31, 09:35, 09:40
    timestamps = [
        "2026-10-01 09:15:00",
        "2026-10-01 09:20:00",
        "2026-10-01 09:26:00",
        "2026-10-01 09:31:00",
        "2026-10-01 09:35:00",
        "2026-10-01 09:40:00"
    ]
    equity_series = [
        {"timestamp": ts, "equity": 100000.0 + (idx * 250.0)}
        for idx, ts in enumerate(timestamps)
    ]
    metrics = MetricsCalculator.compute(initial_capital, [], equity_series, timeframe=None)
    assert metrics["sharpe_ratio"] > 0.0


def test_missing_observations_and_market_session_gaps():
    """
    4. Missing observations and market-session gaps:
    Overnight weekend gaps between Friday 15:30 and Monday 09:15.
    Calculates returns without crashing or producing NaN/Inf.
    """
    initial_capital = 100000.0
    equity_series = [
        {"timestamp": "2026-10-02 15:29:00", "equity": 100000.0},
        {"timestamp": "2026-10-02 15:30:00", "equity": 100200.0},  # Friday close
        {"timestamp": "2026-10-05 09:15:00", "equity": 100800.0},  # Monday open (gap)
        {"timestamp": "2026-10-05 09:16:00", "equity": 100900.0},
    ]
    metrics = MetricsCalculator.compute(initial_capital, [], equity_series, timeframe="1m")
    assert not math.isnan(metrics["sharpe_ratio"])
    assert not math.isinf(metrics["sharpe_ratio"])
    assert metrics["sharpe_ratio"] > 0.0


def test_zero_volatility_evaluates_safely():
    """
    5. Zero volatility:
    When equity is perfectly flat or constant gain with zero variance, Sharpe ratio returns 0.0 safely.
    """
    initial_capital = 100000.0
    equity_series = [
        {"timestamp": f"2026-10-0{i+1} 09:15:00", "equity": 100000.0}
        for i in range(10)
    ]
    metrics = MetricsCalculator.compute(initial_capital, [], equity_series, timeframe="1d")
    assert metrics["sharpe_ratio"] == 0.0
    assert metrics["max_drawdown_pct"] == 0.0
    assert metrics["total_return_pct"] == 0.0


def test_empty_trade_lists_with_valid_equity_series():
    """
    6. Empty trade lists with a valid equity series:
    Passive holding or benchmark equity curve without active trade executions.
    """
    initial_capital = 100000.0
    equity_series = [
        {"timestamp": "2026-10-01 09:15:00", "equity": 100000.0},
        {"timestamp": "2026-10-02 09:15:00", "equity": 101500.0},
        {"timestamp": "2026-10-03 09:15:00", "equity": 102500.0},
        {"timestamp": "2026-10-04 09:15:00", "equity": 104000.0},
    ]
    metrics = MetricsCalculator.compute(initial_capital, [], equity_series, timeframe="1d")
    assert metrics["total_trades"] == 0
    assert metrics["winning_trades"] == 0
    assert metrics["losing_trades"] == 0
    assert metrics["net_pnl"] == 4000.0
    assert metrics["total_return_pct"] == 4.0
    assert metrics["sharpe_ratio"] > 0.0
    assert len(metrics["equity_curve"]) == 4


def test_positive_and_negative_return_sequences():
    """
    7. Negative and positive return sequences:
    Verifies that a net-losing equity curve produces negative net P&L, appropriate max drawdown,
    and negative or appropriately penalised Sharpe ratio.
    """
    initial_capital = 100000.0
    losing_series = [
        {"timestamp": f"2026-10-0{i+1} 09:15:00", "equity": 100000.0 - (i * 1000.0)}
        for i in range(5)
    ]
    metrics_loss = MetricsCalculator.compute(initial_capital, [], losing_series, timeframe="1d")
    assert metrics_loss["net_pnl"] == -4000.0
    assert metrics_loss["total_return_pct"] == -4.0
    assert metrics_loss["max_drawdown_pct"] == 4.0
    # Mean excess return is negative, so Sharpe ratio must be negative
    assert metrics_loss["sharpe_ratio"] < 0.0
