import math
from typing import List, Dict, Any
from backend.app.schemas.schemas import BacktestTradeSchema, EquityPoint

class MetricsCalculator:
    @staticmethod
    def compute(
        initial_capital: float,
        trades: List[BacktestTradeSchema],
        equity_series: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        # Calculate equity points and drawdown regardless of trade count
        peak = initial_capital
        max_dd_pct = 0.0
        equity_points: List[EquityPoint] = []
        returns = []
        prev_eq = initial_capital

        for point in equity_series:
            eq = point["equity"]
            peak = max(peak, eq)
            dd = ((peak - eq) / peak) * 100.0 if peak > 0 else 0.0
            max_dd_pct = max(max_dd_pct, dd)

            equity_points.append(EquityPoint(
                timestamp=point["timestamp"],
                equity=round(eq, 2),
                drawdown_pct=round(dd, 2)
            ))

            ret = (eq - prev_eq) / prev_eq if prev_eq > 0 else 0.0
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
        total_return_pct = round((net_pnl / initial_capital) * 100.0, 2)
        win_rate_pct = round((len(winning_trades) / total_trades) * 100.0, 2)
        
        profit_factor = round(total_profit / total_loss, 2) if total_loss > 0 else (99.0 if total_profit > 0 else 0.0)

        # Sharpe ratio (annualized, assuming risk-free rate 0.06 / 252)
        if len(returns) > 1:
            mean_ret = sum(returns) / len(returns)
            variance = sum((r - mean_ret) ** 2 for r in returns) / (len(returns) - 1)
            std_ret = math.sqrt(variance)
            rf_daily = 0.06 / 252.0
            sharpe = round(((mean_ret - rf_daily) / std_ret) * math.sqrt(252), 2) if std_ret > 0 else 0.0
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
