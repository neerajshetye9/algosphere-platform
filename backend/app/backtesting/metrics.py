import math
from typing import List, Dict, Any, Optional
from backend.app.schemas.schemas import BacktestTradeSchema, EquityPoint

# Standard trading periods per year (NSE: 375 mins/day, 252 trading days/year)
PERIODS_PER_YEAR = {
    "1m": 252 * 375,       # 94,500
    "3m": int(252 * 125),  # 31,500
    "5m": 252 * 75,        # 18,900
    "15m": 252 * 25,       # 6,300
    "30m": int(252 * 12.5),# 3,150
    "1h": int(252 * 6.25), # 1,575
    "1d": 252,             # 252
}


class MetricsCalculator:
    """
    Computes portfolio performance metrics from chronological equity curves and trade logs.
    
    Sharpe Ratio Methodology:
    - Annualized benchmark risk-free rate: R_f = 6.0% per annum (0.06).
    - Periodic risk-free rate: R_f,period = 0.06 / N_periods, where N_periods is derived
      from the candle observation timeframe (e.g. 252 for daily, 18,900 for 5m, 94,500 for 1m).
    - Excess period return = R_t - R_f,period.
    - Annualized Sharpe Ratio = (mean(R_excess) / std(R)) * sqrt(N_periods).
    - Zero volatility (std <= 1e-12) or insufficient observations gracefully evaluate to 0.0.
    """

    @staticmethod
    def compute(
        initial_capital: float,
        trades: List[BacktestTradeSchema],
        equity_series: List[Dict[str, Any]],
        timeframe: str = "1d"
    ) -> Dict[str, Any]:
        tf_key = timeframe.lower() if timeframe else "1d"
        periods_per_year = PERIODS_PER_YEAR.get(tf_key, 252)

        peak = initial_capital
        max_dd_pct = 0.0
        equity_points: List[EquityPoint] = []
        returns: List[float] = []

        if equity_series:
            prev_eq = initial_capital
            for point in equity_series:
                eq = float(point["equity"])
                peak = max(peak, eq)
                dd = ((peak - eq) / peak) * 100.0 if peak > 0 else 0.0
                max_dd_pct = max(max_dd_pct, dd)

                equity_points.append(
                    EquityPoint(
                        timestamp=point["timestamp"],
                        equity=round(eq, 2),
                        drawdown_pct=round(dd, 2)
                    )
                )

                if prev_eq > 0:
                    ret = (eq - prev_eq) / prev_eq
                    returns.append(ret)
                prev_eq = eq

        total_trades = len(trades)
        if total_trades == 0:
            return {
                "total_return_pct": 0.0,
                "net_pnl": 0.0,
                "win_rate_pct": 0.0,
                "total_trades": 0,
                "winning_trades": 0,
                "losing_trades": 0,
                "max_drawdown_pct": round(max_dd_pct, 2),
                "profit_factor": 0.0,
                "sharpe_ratio": 0.0,
                "equity_curve": equity_points
            }

        winning_trades = [t for t in trades if t.pnl > 0]
        losing_trades = [t for t in trades if t.pnl <= 0]

        total_profit = sum(t.pnl for t in winning_trades)
        total_loss = abs(sum(t.pnl for t in losing_trades))
        net_pnl = sum(t.pnl for t in trades)
        total_return_pct = round((net_pnl / initial_capital) * 100.0, 2) if initial_capital > 0 else 0.0
        win_rate_pct = round((len(winning_trades) / total_trades) * 100.0, 2)

        profit_factor = round(total_profit / total_loss, 2) if total_loss > 0 else (99.0 if total_profit > 0 else 0.0)

        # Robust, deterministic frequency-aware Sharpe ratio
        if len(returns) > 1:
            mean_ret = sum(returns) / len(returns)
            variance = sum((r - mean_ret) ** 2 for r in returns) / (len(returns) - 1)
            std_ret = math.sqrt(variance) if variance > 0 else 0.0
            
            # Avoid division by zero or NaN under zero volatility
            if std_ret > 1e-12:
                rf_period = 0.06 / float(periods_per_year)
                raw_sharpe = ((mean_ret - rf_period) / std_ret) * math.sqrt(periods_per_year)
                sharpe = 0.0 if (math.isnan(raw_sharpe) or math.isinf(raw_sharpe)) else round(raw_sharpe, 2)
            else:
                sharpe = 0.0
        else:
            sharpe = 0.0

        return {
            "total_return_pct": total_return_pct,
            "net_pnl": round(net_pnl, 2),
            "win_rate_pct": win_rate_pct,
            "total_trades": total_trades,
            "winning_trades": len(winning_trades),
            "losing_trades": len(losing_trades),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "profit_factor": profit_factor,
            "sharpe_ratio": sharpe,
            "equity_curve": equity_points
        }
