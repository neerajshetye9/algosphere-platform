from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Header, status
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import Order, Trade, User
from backend.app.schemas.schemas import OrderCreate, OrderResponse, TradeResponse, MarketTickIngest
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.dependencies import get_current_user, verify_internal_worker_token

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
def process_ticks_internal(
    payload: MarketTickIngest,
    _authorized: bool = Depends(verify_internal_worker_token),
    db: Session = Depends(get_db)
):
    """
    Internal endpoint for trusted market ingestion worker.
    Evaluates pending orders using authoritative tick prices.
    Ordinary frontend users are forbidden from calling this.
    """
    filled = PaperTradingEngine.process_market_tick(
        db,
        symbol=payload.symbol,
        current_market_price=payload.price,
        user_id=payload.user_id,
        source=payload.source
    )
    return [OrderResponse.model_validate(o) for o in filled]

@router.post("/orders/evaluate-pending", response_model=List[OrderResponse])
def evaluate_my_pending_orders(
    symbol: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    User-safe pending order evaluation.
    Fetches authoritative price from market data; never trusts user-supplied price.
    Strictly evaluates only the calling user's orders.
    """
    candles = ParquetDataReader.load_candles(symbol.upper(), limit=1)
    if not candles:
        raise HTTPException(status_code=400, detail=f"No authoritative market price for {symbol}")
    authoritative_price = candles[-1].close

    filled = PaperTradingEngine.process_market_tick(
        db,
        symbol=symbol,
        current_market_price=authoritative_price,
        user_id=current_user.id,
        source="USER_TRIGGERED_AUTHORITATIVE_EVALUATION"
    )
    return [OrderResponse.model_validate(o) for o in filled]

@router.get("/trades", response_model=List[TradeResponse])
def get_trades(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    trades = db.query(Trade).filter(Trade.user_id == current_user.id).order_by(Trade.executed_at.desc()).all()
    return [TradeResponse.model_validate(t) for t in trades]
