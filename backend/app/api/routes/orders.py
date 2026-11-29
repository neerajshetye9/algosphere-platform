from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import Order, Trade, User
from backend.app.schemas.schemas import OrderCreate, OrderResponse, TradeResponse
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.dependencies import get_current_user

router = APIRouter(prefix="", tags=["Paper Trading & Orders"])

@router.post("/orders", response_model=OrderResponse)
def place_order(
    order_in: OrderCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Fetch current market price
    try:
        candles = ParquetDataReader.load_candles(order_in.symbol.upper(), limit=1)
        if not candles:
            raise HTTPException(status_code=400, detail=f"No market data for {order_in.symbol}")
        current_market_price = candles[-1].close
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Unable to fetch price for {order_in.symbol}: {str(e)}")

    order = PaperTradingEngine.execute_simulated_order(
        db=db,
        user_id=current_user.id,
        order_in=order_in,
        current_market_price=current_market_price
    )
    return OrderResponse.model_validate(order)

@router.get("/orders", response_model=List[OrderResponse])
def get_orders(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    orders = db.query(Order).filter(Order.user_id == current_user.id).order_by(Order.created_at.desc()).all()
    return [OrderResponse.model_validate(o) for o in orders]

@router.delete("/orders/{order_id}", response_model=OrderResponse)
def cancel_order(
    order_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    order = PaperTradingEngine.cancel_order(db=db, user_id=current_user.id, order_id=order_id)
    return OrderResponse.model_validate(order)

@router.post("/orders/process-ticks", response_model=List[OrderResponse])
def process_ticks(
    symbol: str,
    price: float,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    filled = PaperTradingEngine.process_market_tick(db, symbol=symbol, current_market_price=price)
    user_filled = [o for o in filled if o.user_id == current_user.id]
    return [OrderResponse.model_validate(o) for o in user_filled]

@router.get("/trades", response_model=List[TradeResponse])
def get_trades(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    trades = db.query(Trade).filter(Trade.user_id == current_user.id).order_by(Trade.executed_at.desc()).all()
    return [TradeResponse.model_validate(t) for t in trades]
