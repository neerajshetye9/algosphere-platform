import pytest
from backend.app.schemas.schemas import StrategyCreate, ConditionGroup, IndicatorCondition, BacktestRequest
from backend.app.strategy_engine.evaluator import StrategyEvaluator
from backend.app.backtesting.engine import BacktestEngine
from backend.app.market_data.parquet_reader import ParquetDataReader

def test_backtest_execution():
    strategy = StrategyCreate(
        name="Test SMA Cross",
        instrument="NIFTY50",
        exchange="NSE",
        timeframe="5m",
        entry_conditions=ConditionGroup(
            logic="AND",
            conditions=[
                IndicatorCondition(
                    indicator="SMA",
                    params={"period": 5},
                    operator="CROSSES_ABOVE",
                    compare_to="INDICATOR",
                    compare_indicator="SMA",
                    compare_params={"period": 15}
                )
            ]
        ),
        exit_conditions=ConditionGroup(
            logic="OR",
            conditions=[
                IndicatorCondition(
                    indicator="SMA",
                    params={"period": 5},
                    operator="CROSSES_BELOW",
                    compare_to="INDICATOR",
                    compare_indicator="SMA",
                    compare_params={"period": 15}
                )
            ]
        ),
        stop_loss_pct=1.0,
        target_pct=2.0,
        position_size=10
    )

    request = BacktestRequest(
        symbol="NIFTY50",
        timeframe="5m",
        start_date="2026-10-01",
        end_date="2026-10-10",
        initial_capital=100000.0,
        slippage_pct=0.05,
        brokerage_per_trade=20.0
    )

    result = BacktestEngine.run(request, strategy)
    assert result.total_trades >= 0
    assert result.total_return_pct is not None
    assert result.max_drawdown_pct >= 0.0
    assert len(result.equity_curve) > 0
