from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import Trade, BacktestJob, User
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.dependencies import get_current_user

router = APIRouter(prefix="/analytics", tags=["Analytics"])

@router.get("/summary")
def get_analytics_summary(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    portfolio = PaperTradingEngine.get_portfolio_summary(db, current_user.id)
    trades = db.query(Trade).filter(Trade.user_id == current_user.id).all()
    
    winning_trades = [t for t in trades if t.realized_pnl > 0]
    losing_trades = [t for t in trades if t.realized_pnl < 0]
    total_trades = len(trades)
    
    win_rate = round((len(winning_trades) / total_trades) * 100.0, 2) if total_trades > 0 else 0.0
    total_charges = round(sum(t.charges for t in trades), 2)
    
    # Backtest statistics
    total_backtests = db.query(BacktestJob).filter(BacktestJob.user_id == current_user.id).count()

    return {
        "virtual_capital": portfolio.initial_capital,
        "available_balance": portfolio.available_cash,
        "invested_amount": portfolio.invested_amount,
        "total_equity": portfolio.total_equity,
        "realized_pnl": portfolio.realized_pnl,
        "unrealized_pnl": portfolio.unrealized_pnl,
        "net_pnl": portfolio.net_pnl,
        "total_paper_trades": total_trades,
        "winning_trades": len(winning_trades),
        "losing_trades": len(losing_trades),
        "win_rate_pct": win_rate,
        "total_brokerage_paid": total_charges,
        "total_backtest_runs": total_backtests,
        "active_positions_count": len(portfolio.positions)
    }
