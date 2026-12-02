from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import Order, Trade, User
from backend.app.schemas.schemas import (
    OrderCreate, OrderModifyRequest, OrderPreviewRequest, OrderResponse,
    TradeResponse, MarketTickIngest, ReplayPaperOrderRequest, PositionBracketRequest
)
from backend.app.paper_trading.engine import (
    PaperTradingEngine, _compute_margin_required, _user_brokerage_settings, round_cur
)
from backend.app.backtesting.costs import ZerodhaChargeCalculator
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.market_data.upstox_service import upstox_service
from backend.app.dependencies import get_current_user, verify_internal_worker_token
from backend.app.market_data.replay import replay_manager

router = APIRouter(prefix="", tags=["Paper Trading & Orders"])


async def _resolve_market_price_and_depth(order_in_sym: str, inst_key: Optional[str] = None):
    lookup = inst_key or order_in_sym
    if upstox_service.is_configured() or upstox_service.get_cached_tick(lookup):
        return await upstox_service.get_authoritative_price(lookup)
    # Offline unit test fallback
    candles = ParquetDataReader.load_candles(order_in_sym.upper(), limit=1)
    if not candles:
        raise RuntimeError(f"No market data available for {order_in_sym}; configure UPSTOX_ACCESS_TOKEN for live/historical prices")
    resolved_key, _ = upstox_service.resolve_instrument(lookup)
    return float(candles[-1].close), None, None, resolved_key


@router.post("/orders/preview-charges")
def preview_order_charges(
    req: OrderPreviewRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Returns exact Zerodha-style brokerage + statutory tax breakdown and margin required for the order."""
    b_cfg = _user_brokerage_settings(db, current_user.id)
    inst_key, inst = upstox_service.resolve_instrument(req.instrument_key or req.symbol)
    lot_size = inst.lot_size if inst else 1
    segment = inst.segment if inst and inst.segment else req.segment
    exchange = inst.exchange if inst and inst.exchange else req.exchange
    inst_type = inst.instrument_type if inst and inst.instrument_type else req.instrument_type

    breakdown = ZerodhaChargeCalculator.calculate(
        quantity=req.quantity,
        price=req.price,
        side=req.side,
        product_type=req.product_type,
        instrument_type=inst_type,
        segment=segment,
        exchange=exchange,
        symbol=req.symbol,
        brokerage_cfg=b_cfg,
        include_dp_charges=req.include_dp_charges,
    )
    margin_req = _compute_margin_required(
        quantity=req.quantity,
        price=req.price,
        side=req.side,
        product_type=req.product_type,
        instrument_type=inst_type,
        segment=segment,
        exchange=exchange,
        lot_size=lot_size,
        symbol=req.symbol,
    )
    return {
        "instrument_key": inst_key,
        "trading_symbol": inst.trading_symbol if inst else req.symbol,
        "lot_size": lot_size,
        "segment": segment,
        "instrument_type": inst_type,
        "brokerage_mode": b_cfg.mode,
        "required_margin": round_cur(margin_req),
        "total_capital_required": round_cur(margin_req) + breakdown.total_charges,
        "breakdown": breakdown.to_dict(),
    }


@router.post("/orders", response_model=OrderResponse)
async def place_order(
    order_in: OrderCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    resolved_key, inst = upstox_service.resolve_instrument(order_in.instrument_key or order_in.symbol)
    if inst:
        if not order_in.instrument_key:
            order_in.instrument_key = inst.instrument_key
        if inst.exchange:
            order_in.exchange = inst.exchange
        if inst.segment:
            order_in.segment = inst.segment
        if inst.instrument_type:
            order_in.instrument_type = inst.instrument_type
        if inst.lot_size and inst.lot_size > 1:
            order_in.lot_size = inst.lot_size

    try:
        current_market_price, bid_price, ask_price, _ = await _resolve_market_price_and_depth(
            order_in.symbol, order_in.instrument_key or resolved_key
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Unable to fetch price for {order_in.symbol}: {str(e)}")

    order = PaperTradingEngine.execute_simulated_order(
        db=db,
        user_id=current_user.id,
        order_in=order_in,
        current_market_price=current_market_price,
        bid_price=bid_price,
        ask_price=ask_price,
    )
    return OrderResponse.model_validate(order)


@router.post("/orders/replay", response_model=OrderResponse)
def place_replay_order(
    request: ReplayPaperOrderRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Place a virtual order using only the authenticated session's replay price."""
    try:
        replay_session = replay_manager.get_session(request.session_id, owner_id=current_user.id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Replay session not found") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Replay session does not belong to this account") from exc

    candle = replay_session.current_replay_candle()
    if candle is None:
        raise HTTPException(status_code=409, detail="Wait for replay to emit its first candle before placing an order")
    if request.order.symbol.upper() != replay_session.current_symbol.upper():
        raise HTTPException(status_code=409, detail="Order symbol must match the active replay instrument")

    order = PaperTradingEngine.execute_simulated_order(
        db=db,
        user_id=current_user.id,
        order_in=request.order,
        current_market_price=candle.close,
    )
    return OrderResponse.model_validate(order)


@router.get("/orders", response_model=List[OrderResponse])
def get_orders(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    orders = db.query(Order).filter(Order.user_id == current_user.id).order_by(Order.created_at.desc()).all()
    return [OrderResponse.model_validate(o) for o in orders]


@router.patch("/orders/{order_id}", response_model=OrderResponse)
def modify_order(
    order_id: str,
    patch: OrderModifyRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Modifies pending LIMIT / STOP_LOSS / SL / TP prices (including drag-to-modify on chart)."""
    order = PaperTradingEngine.modify_order(db=db, user_id=current_user.id, order_id=order_id, patch=patch)
    return OrderResponse.model_validate(order)


@router.delete("/orders/{order_id}", response_model=OrderResponse)
def cancel_order(
    order_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    order = PaperTradingEngine.cancel_order(db=db, user_id=current_user.id, order_id=order_id)
    return OrderResponse.model_validate(order)


@router.post("/orders/positions/{position_id}/bracket", response_model=List[OrderResponse])
def update_position_bracket(
    position_id: str,
    payload: PositionBracketRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Attaches, updates, or clears independent SL & TP bracket legs on an existing open position."""
    orders = PaperTradingEngine.attach_or_update_bracket(
        db=db,
        user_id=current_user.id,
        position_id=position_id,
        stop_loss_price=payload.stop_loss_price,
        target_price=payload.target_price,
        stop_loss_limit_price=payload.stop_loss_limit_price,
        stop_loss_execution=payload.stop_loss_execution,
        target_execution=payload.target_execution,
        clear_stop_loss=payload.clear_stop_loss,
        clear_target=payload.clear_target,
    )
    return [OrderResponse.model_validate(o) for o in orders]


@router.post("/orders/positions/{position_id}/close", response_model=OrderResponse)
async def close_open_position(
    position_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """One-click square off for an open long or short paper position."""
    from backend.app.models.entities import Position
    pos = db.query(Position).filter(Position.id == position_id, Position.user_id == current_user.id).first()
    if not pos or pos.quantity == 0:
        raise HTTPException(status_code=404, detail="Open position not found")
    try:
        price, _, _, _ = await _resolve_market_price_and_depth(pos.symbol, pos.instrument_key)
    except Exception:
        price = float(pos.current_price or pos.average_buy_price)

    order = PaperTradingEngine.close_position(
        db=db, user_id=current_user.id, position_id=position_id, current_market_price=price
    )
    return OrderResponse.model_validate(order)


@router.post("/orders/process-ticks", response_model=List[OrderResponse])
def process_ticks_internal(
    payload: MarketTickIngest,
    _authorized: bool = Depends(verify_internal_worker_token),
    db: Session = Depends(get_db)
):
    filled = PaperTradingEngine.process_market_tick(
        db,
        symbol=payload.symbol,
        current_market_price=payload.price,
        user_id=payload.user_id,
        source=payload.source
    )
    return [OrderResponse.model_validate(o) for o in filled]


@router.post("/orders/evaluate-pending", response_model=List[OrderResponse])
async def evaluate_my_pending_orders(
    symbol: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    try:
        authoritative_price, bid_price, ask_price, inst_key = await _resolve_market_price_and_depth(symbol)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    filled = PaperTradingEngine.process_market_tick(
        db,
        symbol=symbol,
        current_market_price=authoritative_price,
        user_id=current_user.id,
        source="USER_TRIGGERED_AUTHORITATIVE_EVALUATION",
        instrument_key=inst_key,
        bid_price=bid_price,
        ask_price=ask_price,
    )
    return [OrderResponse.model_validate(o) for o in filled]


@router.get("/trades", response_model=List[TradeResponse])
def get_trades(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    trades = db.query(Trade).filter(Trade.user_id == current_user.id).order_by(Trade.executed_at.desc()).all()
    return [TradeResponse.model_validate(t) for t in trades]


@router.get("/trades/summary")
def get_trade_summary(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Returns FIFO closed round-trip trades (buy/sell prices, product, qty, itemized brokerage & taxes, net P&L) plus all executions."""
    return PaperTradingEngine.build_trade_pnl_summary(db, current_user.id)
