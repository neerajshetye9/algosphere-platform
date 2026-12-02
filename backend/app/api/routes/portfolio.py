from typing import List
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import VirtualPortfolio, Position, Order, WalletTransaction, User
from backend.app.schemas.schemas import (
    PortfolioResponse, PositionResponse, WalletFundRequest, WalletTransactionResponse
)
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.dependencies import get_current_user

router = APIRouter(prefix="/portfolio", tags=["Portfolio"])


@router.get("", response_model=PortfolioResponse)
def get_portfolio(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return PaperTradingEngine.get_portfolio_summary(db, current_user.id)


@router.get("/positions", response_model=List[PositionResponse])
def get_positions(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    summary = PaperTradingEngine.get_portfolio_summary(db, current_user.id)
    return summary.positions


@router.post("/funds", response_model=PortfolioResponse)
def adjust_virtual_funds(
    req: WalletFundRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Allows the user to deposit or withdraw variable amounts of virtual cash anytime."""
    PaperTradingEngine.adjust_funds(db, current_user.id, req)
    return PaperTradingEngine.get_portfolio_summary(db, current_user.id)


@router.get("/funds/history", response_model=List[WalletTransactionResponse])
def get_fund_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(WalletTransaction)
        .filter(WalletTransaction.user_id == current_user.id)
        .order_by(WalletTransaction.created_at.desc())
        .limit(100)
        .all()
    )
    return [WalletTransactionResponse.model_validate(r) for r in rows]


@router.post("/reset")
def reset_portfolio(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    portfolio = db.query(VirtualPortfolio).filter(VirtualPortfolio.user_id == current_user.id).first()
    if portfolio:
        portfolio.initial_capital = 1000000.0
        portfolio.available_cash = 1000000.0
        portfolio.invested_amount = 0.0
        portfolio.realized_pnl = 0.0
        portfolio.unrealized_pnl = 0.0

    db.query(Order).filter(
        Order.user_id == current_user.id,
        Order.status == "PENDING",
    ).update({"status": "CANCELLED"}, synchronize_session=False)
    db.query(Position).filter(Position.user_id == current_user.id).delete()
    db.add(
        WalletTransaction(
            user_id=current_user.id,
            action="RESET",
            amount=1000000.0,
            balance_after=1000000.0,
            note="Virtual portfolio reset to ₹10,00,000",
        )
    )
    db.commit()
    return {"status": "success", "message": "Virtual portfolio reset successfully to ₹10,00,000"}
