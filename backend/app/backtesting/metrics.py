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


import math
from typing import List, Dict, Any, Optional
from datetime import datetime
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
      from the observation timeframe or empirical timestamp interval.
    - Excess period return = R_t - R_f,period.
    - Annualized Sharpe Ratio = (mean(R_excess) / std(R)) * sqrt(N_periods).
    - Zero volatility (std <= 1e-12) or insufficient observations gracefully evaluate to 0.0.
    - Computes metrics even when trades list is empty if equity series is present.
    """

    @staticmethod
    def compute(
        initial_capital: float,
        trades: List[BacktestTradeSchema],
        equity_series: List[Dict[str, Any]],
        timeframe: Optional[str] = "1d"
    ) -> Dict[str, Any]:
        tf_key = timeframe.lower() if timeframe else "auto"
        if tf_key != "auto" and tf_key in PERIODS_PER_YEAR:
            periods_per_year = PERIODS_PER_YEAR[tf_key]
        else:
            periods_per_year = 252  # Default to daily
            # Dynamic frequency inference if timestamp intervals indicate intraday or irregular observations
            if len(equity_series) >= 2 and "timestamp" in equity_series[0] and "timestamp" in equity_series[1]:
                try:
                    deltas = []
                    for idx in range(1, min(len(equity_series), 20)):
                        t0 = str(equity_series[idx - 1]["timestamp"])[:19].replace("T", " ")
                        t1 = str(equity_series[idx]["timestamp"])[:19].replace("T", " ")
                        dt0 = datetime.strptime(t0, "%Y-%m-%d %H:%M:%S")
                        dt1 = datetime.strptime(t1, "%Y-%m-%d %H:%M:%S")
                        diff_sec = abs((dt1 - dt0).total_seconds())
                        if diff_sec > 0:
                            deltas.append(diff_sec)
                    if deltas:
                        deltas.sort()
                        med_sec = deltas[len(deltas) // 2]
                        if med_sec >= 80000:
                            periods_per_year = 252
                        elif med_sec >= 3000:
                            periods_per_year = 252 * 6.25
                        elif med_sec >= 1500:
                            periods_per_year = 252 * 12.5
                        elif med_sec >= 700:
                            periods_per_year = 252 * 25
                        elif med_sec >= 200:
                            periods_per_year = 252 * 75
                        elif med_sec >= 100:
                            periods_per_year = 252 * 125
                        else:
                            periods_per_year = 252 * 375
                except Exception:
                    pass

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

        # Calculate robust frequency-aware Sharpe ratio regardless of trade count
        sharpe = 0.0
        if len(returns) > 1:
            mean_ret = sum(returns) / len(returns)
            variance = sum((r - mean_ret) ** 2 for r in returns) / (len(returns) - 1)
            std_ret = math.sqrt(variance) if variance > 0 else 0.0

            if std_ret > 1e-12:
                rf_period = 0.06 / float(periods_per_year)
                raw_sharpe = ((mean_ret - rf_period) / std_ret) * math.sqrt(periods_per_year)
                sharpe = 0.0 if (math.isnan(raw_sharpe) or math.isinf(raw_sharpe)) else round(raw_sharpe, 2)

        total_trades = len(trades)
        if total_trades == 0:
            final_eq = float(equity_series[-1]["equity"]) if equity_series else initial_capital
            net_pnl = final_eq - initial_capital
            total_return_pct = round((net_pnl / initial_capital) * 100.0, 2) if initial_capital > 0 else 0.0
            return {
                "total_return_pct": total_return_pct,
                "net_pnl": round(net_pnl, 2),
                "win_rate_pct": 0.0,
                "total_trades": 0,
                "winning_trades": 0,
                "losing_trades": 0,
                "max_drawdown_pct": round(max_dd_pct, 2),
                "profit_factor": 0.0,
                "sharpe_ratio": sharpe,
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
