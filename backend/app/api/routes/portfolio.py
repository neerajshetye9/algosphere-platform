from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import VirtualPortfolio, Position, Order, Trade, User
from backend.app.schemas.schemas import PortfolioResponse, PositionResponse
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

@router.post("/reset")
def reset_portfolio(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    portfolio = db.query(VirtualPortfolio).filter(VirtualPortfolio.user_id == current_user.id).first()
    if portfolio:
        portfolio.available_cash = portfolio.initial_capital
        portfolio.invested_amount = 0.0
        portfolio.realized_pnl = 0.0
        portfolio.unrealized_pnl = 0.0

    # Clear positions for this user
    db.query(Position).filter(Position.user_id == current_user.id).delete()
    db.commit()
    return {"status": "success", "message": "Virtual portfolio reset successfully to initial capital"}
