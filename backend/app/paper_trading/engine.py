from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError
from backend.app.models.entities import (
    Order, Trade, VirtualPortfolio, Position, AuditLog, UserPreference, WalletTransaction
)
from backend.app.schemas.schemas import (
    OrderCreate, OrderModifyRequest, OrderResponse, PortfolioResponse,
    PositionResponse, TradeResponse, WalletFundRequest, WalletTransactionResponse
)
from backend.app.core.exceptions import (
    InsufficientFundsException, InvalidOrderException, EntityNotFoundException
)
from backend.app.backtesting.costs import (
    BrokerageSettings, CostModel, ZerodhaChargeCalculator, classify_segment_category
)
from backend.app.core.logging import logger


def to_decimal(val: float) -> Decimal:
    return Decimal(str(round(val, 4)))


def round_cur(val: Decimal) -> float:
    return float(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _user_brokerage_settings(db: Session, user_id: str) -> BrokerageSettings:
    pref = db.query(UserPreference).filter(UserPreference.user_id == user_id).first()
    if not pref:
        return BrokerageSettings()
    return BrokerageSettings(
        mode=(pref.brokerage_mode or "ZERODHA_STANDARD").upper(),
        flat_per_order=float(pref.custom_brokerage_flat if pref.custom_brokerage_flat is not None else 20.0),
        pct_cap=float(pref.custom_brokerage_pct if pref.custom_brokerage_pct is not None else 0.03),
        delivery_flat=float(pref.custom_delivery_flat if pref.custom_delivery_flat is not None else 0.0),
        delivery_pct=float(pref.custom_delivery_pct if pref.custom_delivery_pct is not None else 0.0),
        options_flat=float(pref.custom_options_flat if pref.custom_options_flat is not None else 20.0),
    )


def _compute_margin_required(
    *,
    quantity: int,
    price: float,
    side: str,
    product_type: str,
    instrument_type: str,
    segment: str,
    exchange: str,
    lot_size: int = 1,
    symbol: str = "",
) -> Decimal:
    """
    Calculates required margin / cash commitment for opening exposure:
    - CNC Equity Delivery: 100% cash (BUY only)
    - MIS Equity Intraday: 20% margin (5x leverage, long or short)
    - Futures (NSE/BSE/MCX): 20% margin (long or short)
    - Options BUY: 100% premium
    - Options SELL (Writing): max(3x premium, ₹50,000 per lot) or 3x premium if lot_size==1
    """
    category = classify_segment_category(product_type, instrument_type, segment, exchange, symbol=symbol)
    turnover = to_decimal(price) * to_decimal(quantity)

    if category == "EQUITY_DELIVERY":
        return turnover
    if category == "EQUITY_INTRADAY":
        return turnover * Decimal("0.20")
    if category in ("EQUITY_FUTURES", "COMMODITY_FUTURES"):
        return turnover * Decimal("0.20")
    # Options
    if side.upper() == "BUY":
        return turnover
    lots = max(1, quantity // max(1, lot_size))
    if lot_size > 1:
        return max(turnover * Decimal("3.0"), to_decimal(50000.0 * lots))
    return turnover * Decimal("2.5")


class PaperTradingEngine:
    @staticmethod
    def get_or_create_portfolio(
        db: Session,
        user_id: str,
        default_capital: float = 1000000.0,
        lock: bool = False,
    ) -> VirtualPortfolio:
        query = db.query(VirtualPortfolio).filter(VirtualPortfolio.user_id == user_id)
        if lock:
            try:
                query = query.with_for_update()
            except OperationalError:
                pass
        portfolio = query.first()
        if not portfolio:
            portfolio = VirtualPortfolio(
                user_id=user_id,
                initial_capital=default_capital,
                available_cash=default_capital,
                invested_amount=0.0,
                realized_pnl=0.0,
                unrealized_pnl=0.0,
            )
            db.add(portfolio)
            db.commit()
            db.refresh(portfolio)
        return portfolio

    @classmethod
    def adjust_funds(cls, db: Session, user_id: str, req: WalletFundRequest) -> Tuple[VirtualPortfolio, WalletTransaction]:
        """Adds or withdraws variable virtual cash for the user while respecting locked margins & reservations."""
        portfolio = cls.get_or_create_portfolio(db, user_id, lock=True)
        d_amt = to_decimal(req.amount)
        action = req.action.upper()

        if action == "DEPOSIT":
            portfolio.available_cash = round_cur(to_decimal(portfolio.available_cash) + d_amt)
            portfolio.initial_capital = round_cur(to_decimal(portfolio.initial_capital) + d_amt)
        elif action == "WITHDRAW":
            pending_cash, _ = cls.get_pending_reservations(db, user_id)
            free_cash = max(Decimal(0), to_decimal(portfolio.available_cash) - pending_cash)
            if free_cash < d_amt:
                raise InsufficientFundsException(required=round_cur(d_amt), available=round_cur(free_cash))
            portfolio.available_cash = round_cur(to_decimal(portfolio.available_cash) - d_amt)
            portfolio.initial_capital = round_cur(max(Decimal(0), to_decimal(portfolio.initial_capital) - d_amt))
        else:
            raise InvalidOrderException(f"Unsupported wallet action: {req.action}")

        tx = WalletTransaction(
            user_id=user_id,
            action=action,
            amount=round_cur(d_amt),
            balance_after=portfolio.available_cash,
            note=req.note or (f"Virtual {action.lower()}" if not req.note else req.note),
        )
        db.add(tx)
        db.commit()
        db.refresh(portfolio)
        db.refresh(tx)
        return portfolio, tx

    @classmethod
    def get_pending_reservations(
        cls,
        db: Session,
        user_id: str,
        symbol: Optional[str] = None,
        product_type: Optional[str] = None,
    ) -> Tuple[Decimal, int]:
        """
        Calculates total funds reserved in PENDING opening orders and pending sell qty for CNC inventory checks.
        """
        b_cfg = _user_brokerage_settings(db, user_id)
        pending_orders = db.query(Order).filter(
            Order.user_id == user_id,
            Order.status == "PENDING",
        ).all()

        reserved_cash = Decimal(0)
        reserved_sell_qty = 0

        for o in pending_orders:
            role = (o.order_role or "ENTRY").upper()
            prod = (o.product_type or "CNC").upper()
            if role in ("SL", "TP"):
                # Exit legs close existing exposure and do not require fresh buying margin.
                if o.side == "SELL" and prod == "CNC" and symbol and o.symbol.upper() == symbol.upper():
                    reserved_sell_qty += o.quantity
                continue

            est_p = o.limit_price or o.stop_price or 0.0
            if est_p <= 0:
                continue
            charges = ZerodhaChargeCalculator.calculate(
                quantity=o.quantity,
                price=est_p,
                side=o.side,
                product_type=prod,
                instrument_type=o.instrument_type or "EQ",
                segment=o.segment or "NSE_EQ",
                exchange=o.exchange or "NSE",
                symbol=o.symbol,
                brokerage_cfg=b_cfg,
            ).total_charges
            margin_req = _compute_margin_required(
                quantity=o.quantity,
                price=est_p,
                side=o.side,
                product_type=prod,
                instrument_type=o.instrument_type or "EQ",
                segment=o.segment or "NSE_EQ",
                exchange=o.exchange or "NSE",
                lot_size=o.lot_size or 1,
                symbol=o.symbol,
            )
            if o.side == "BUY" or prod != "CNC":
                reserved_cash += margin_req + to_decimal(charges)
            if o.side == "SELL" and prod == "CNC":
                if symbol and o.symbol.upper() == symbol.upper() and (not product_type or prod == product_type.upper()):
                    reserved_sell_qty += o.quantity

        return reserved_cash, reserved_sell_qty

    @staticmethod
    def _find_position(
        db: Session,
        user_id: str,
        symbol: str,
        product_type: str,
        *,
        lock: bool = False,
    ) -> Optional[Position]:
        query = db.query(Position).filter(
            Position.user_id == user_id,
            Position.symbol == symbol.upper(),
            Position.product_type == product_type.upper(),
        )
        if lock:
            try:
                return query.with_for_update().first()
            except OperationalError:
                return query.first()
        return query.first()

    @classmethod
    def _apply_fill_accounting(
        cls,
        *,
        db: Session,
        portfolio: VirtualPortfolio,
        pos: Optional[Position],
        user_id: str,
        sym_clean: str,
        instrument_key: Optional[str],
        exchange: str,
        segment: str,
        product_type: str,
        instrument_type: str,
        lot_size: int,
        side: str,
        quantity: int,
        fill_price: float,
        charges: float,
        available_buying_power: Decimal,
    ) -> Tuple[Position, float]:
        """
        Executes unified multi-product accounting for CNC Delivery, MIS Intraday, Futures, Options & Commodities.
        Supports opening long, opening short, scaling in, closing, and reversing positions cleanly.
        """
        d_fill = to_decimal(fill_price)
        d_qty = to_decimal(quantity)
        d_charges = to_decimal(charges)
        d_turnover = d_fill * d_qty
        category = classify_segment_category(product_type, instrument_type, segment, exchange, symbol=sym_clean)
        signed_delta = quantity if side == "BUY" else -quantity
        old_qty = pos.quantity if pos else 0

        if not pos:
            pos = Position(
                user_id=user_id,
                symbol=sym_clean,
                instrument_key=instrument_key,
                exchange=exchange,
                segment=segment,
                product_type=product_type,
                instrument_type=instrument_type,
                lot_size=lot_size,
                quantity=0,
                average_buy_price=0.0,
                margin_blocked=0.0,
                current_price=fill_price,
                unrealized_pnl=0.0,
            )
            db.add(pos)
        elif instrument_key and not pos.instrument_key:
            pos.instrument_key = instrument_key

        realized_pnl_total = Decimal(0)

        # Split execution into closing portion (against opposite existing qty) and opening portion (new exposure)
        if old_qty != 0 and ((old_qty > 0 and signed_delta < 0) or (old_qty < 0 and signed_delta > 0)):
            close_qty = min(abs(old_qty), quantity)
            open_qty = quantity - close_qty
        else:
            close_qty = 0
            open_qty = quantity

        # Proportionally allocate charges between closing leg and opening leg if a trade flips direction
        if close_qty > 0 and open_qty > 0:
            close_charges = round_cur(d_charges * to_decimal(close_qty) / d_qty)
            open_charges = round_cur(d_charges - to_decimal(close_charges))
        elif close_qty > 0:
            close_charges = charges
            open_charges = 0.0
        else:
            close_charges = 0.0
            open_charges = charges

        # 1. Close existing exposure first
        if close_qty > 0 and pos is not None:
            d_close_qty = to_decimal(close_qty)
            d_abs_old = to_decimal(abs(old_qty))
            released_margin = (to_decimal(pos.margin_blocked) * d_close_qty) / d_abs_old
            if category == "EQUITY_DELIVERY" and old_qty > 0:
                # CNC equity delivery tracks capitalized acquisition cost per unit
                cost_basis = to_decimal(pos.average_buy_price) * d_close_qty
                released_margin = cost_basis

            if old_qty > 0:
                gross_pnl = (d_fill - to_decimal(pos.average_buy_price)) * d_close_qty
            else:
                gross_pnl = (to_decimal(pos.average_buy_price) - d_fill) * d_close_qty

            net_close_pnl = gross_pnl - to_decimal(close_charges)
            realized_pnl_total += net_close_pnl

            portfolio.available_cash = round_cur(
                to_decimal(portfolio.available_cash) + released_margin + net_close_pnl
            )
            pos.margin_blocked = round_cur(max(Decimal(0), to_decimal(pos.margin_blocked) - released_margin))
            portfolio.invested_amount = round_cur(
                max(Decimal(0), to_decimal(portfolio.invested_amount) - released_margin)
            )
            pos.quantity = old_qty + (close_qty if side == "BUY" else -close_qty)
            if pos.quantity == 0:
                pos.average_buy_price = 0.0
                pos.unrealized_pnl = 0.0

        # 2. Open / scale exposure with remaining quantity
        if open_qty > 0:
            if category == "EQUITY_DELIVERY" and side == "SELL":
                raise InvalidOrderException(
                    f"Short selling is not permitted in Equity Delivery (CNC). Use MIS Intraday for short selling {sym_clean}."
                )

            d_open_qty = to_decimal(open_qty)
            d_open_charges = to_decimal(open_charges)
            d_open_turnover = d_fill * d_open_qty
            margin_req = _compute_margin_required(
                quantity=open_qty,
                price=fill_price,
                side=side,
                product_type=product_type,
                instrument_type=instrument_type,
                segment=segment,
                exchange=exchange,
                lot_size=lot_size,
                symbol=sym_clean,
            )
            total_req = margin_req + d_open_charges
            effective_buying_power = available_buying_power if close_qty == 0 else to_decimal(portfolio.available_cash)
            if effective_buying_power < total_req:
                raise InsufficientFundsException(
                    required=round_cur(total_req),
                    available=round_cur(effective_buying_power),
                )

            portfolio.available_cash = round_cur(to_decimal(portfolio.available_cash) - total_req)

            if category == "EQUITY_DELIVERY":
                # Capitalize buy-side charges into CNC cost basis (preserves delivery cost-basis accounting)
                acquisition_cost = d_open_turnover + d_open_charges
                old_cost = to_decimal(pos.quantity) * to_decimal(pos.average_buy_price)
                new_qty = pos.quantity + open_qty
                pos.quantity = new_qty
                pos.average_buy_price = round_cur((old_cost + acquisition_cost) / to_decimal(new_qty))
                pos.margin_blocked = round_cur(to_decimal(pos.margin_blocked) + acquisition_cost)
                portfolio.invested_amount = round_cur(to_decimal(portfolio.invested_amount) + acquisition_cost)
            else:
                # Leveraged MIS / Derivatives: record opening charges in realized P&L so cash == capital + net_pnl
                old_abs = abs(pos.quantity)
                new_abs = old_abs + open_qty
                old_notional = to_decimal(old_abs) * to_decimal(pos.average_buy_price)
                pos.average_buy_price = round_cur((old_notional + d_open_turnover) / to_decimal(new_abs))
                pos.quantity = pos.quantity + (open_qty if side == "BUY" else -open_qty)
                pos.margin_blocked = round_cur(to_decimal(pos.margin_blocked) + margin_req)
                portfolio.invested_amount = round_cur(to_decimal(portfolio.invested_amount) + margin_req)
                realized_pnl_total -= d_open_charges

        if pos.quantity != 0:
            pos.current_price = fill_price
            if pos.quantity > 0:
                pos.unrealized_pnl = round_cur((d_fill - to_decimal(pos.average_buy_price)) * to_decimal(pos.quantity))
            else:
                pos.unrealized_pnl = round_cur((to_decimal(pos.average_buy_price) - d_fill) * to_decimal(abs(pos.quantity)))
        else:
            pos.current_price = fill_price
            pos.unrealized_pnl = 0.0

        portfolio.realized_pnl = round_cur(to_decimal(portfolio.realized_pnl) + realized_pnl_total)
        return pos, round_cur(realized_pnl_total)

    @classmethod
    def _spawn_bracket_legs(
        cls,
        db: Session,
        entry_order: Order,
        *,
        stop_loss_limit_price: Optional[float] = None,
        stop_loss_execution: str = "MARKET",
        target_execution: str = "LIMIT",
    ) -> List[Order]:
        """Creates OCO pending SL (SL-M / SL-L) and/or TP (LIMIT / MARKET-on-touch) legs tied to an entry fill."""
        created: List[Order] = []
        if (entry_order.order_role or "ENTRY").upper() != "ENTRY":
            return created
        exit_side = "SELL" if entry_order.side.upper() == "BUY" else "BUY"
        sl_lim = (
            float(stop_loss_limit_price)
            if stop_loss_execution.upper() == "LIMIT" and stop_loss_limit_price and stop_loss_limit_price > 0
            else (float(entry_order.stop_loss_price) if stop_loss_execution.upper() == "LIMIT" and entry_order.stop_loss_price else None)
        )
        tp_stp = float(entry_order.target_price) if target_execution.upper() == "MARKET" and entry_order.target_price else None
        specs = [
            ("SL", "STOP_LOSS", sl_lim, entry_order.stop_loss_price),
            ("TP", "LIMIT", entry_order.target_price, tp_stp),
        ]
        for role, otype, lim_p, stp_p in specs:
            trigger_val = stp_p or lim_p
            if not trigger_val or trigger_val <= 0:
                continue
            leg = Order(
                user_id=entry_order.user_id,
                symbol=entry_order.symbol,
                instrument_key=entry_order.instrument_key,
                exchange=entry_order.exchange,
                segment=entry_order.segment,
                product_type=entry_order.product_type,
                instrument_type=entry_order.instrument_type,
                lot_size=entry_order.lot_size,
                side=exit_side,
                order_type=otype,
                quantity=entry_order.quantity,
                limit_price=lim_p,
                stop_price=stp_p,
                parent_order_id=entry_order.id,
                order_role=role,
                status="PENDING",
                filled_quantity=0,
                average_price=0.0,
                charges=0.0,
            )
            db.add(leg)
            created.append(leg)
        return created

    @classmethod
    def _cancel_oco_siblings(cls, db: Session, filled_order: Order) -> None:
        if not filled_order.parent_order_id:
            return
        db.query(Order).filter(
            Order.user_id == filled_order.user_id,
            Order.parent_order_id == filled_order.parent_order_id,
            Order.id != filled_order.id,
            Order.status == "PENDING",
        ).update({"status": "CANCELLED"}, synchronize_session=False)

    @classmethod
    def execute_simulated_order(
        cls,
        db: Session,
        user_id: str,
        order_in: OrderCreate,
        current_market_price: float,
        *,
        bid_price: Optional[float] = None,
        ask_price: Optional[float] = None,
    ) -> Order:
        """
        Executes or registers a simulated multi-product order with Zerodha charges,
        L1 spread-aware slippage, margin checks, short selling, and optional OCO SL/TP brackets.
        """
        portfolio = cls.get_or_create_portfolio(db, user_id, lock=True)
        b_cfg = _user_brokerage_settings(db, user_id)

        if order_in.idempotency_key:
            existing = db.query(Order).filter(
                Order.user_id == user_id,
                Order.idempotency_key == order_in.idempotency_key,
            ).first()
            if existing:
                return existing

        side = order_in.side.upper()
        order_type = order_in.order_type.upper()
        quantity = order_in.quantity
        sym_clean = order_in.symbol.upper()
        product_type = (order_in.product_type or "CNC").upper()
        exchange = (order_in.exchange or "NSE").upper()
        segment = (order_in.segment or "NSE_EQ").upper()
        instrument_type = (order_in.instrument_type or "EQ").upper()
        lot_size = max(1, int(order_in.lot_size or 1))
        role = (order_in.order_role or "ENTRY").upper()

        if quantity <= 0:
            raise InvalidOrderException("Order quantity must be at least 1")
        if lot_size > 1 and quantity % lot_size != 0:
            raise InvalidOrderException(f"Quantity {quantity} must be a multiple of lot size {lot_size} for {sym_clean}")
        if product_type == "CNC" and ("FO" in segment or instrument_type in ("FUT", "FUTIDX", "FUTSTK", "CE", "PE", "OPT")):
            raise InvalidOrderException("F&O / Commodity contracts must use NRML or MIS product type, not CNC")

        pos = cls._find_position(db, user_id, sym_clean, product_type, lock=True)
        pending_cash, pending_sell_qty = cls.get_pending_reservations(
            db, user_id, symbol=sym_clean, product_type=product_type
        )
        available_cash_dec = to_decimal(portfolio.available_cash)
        available_buying_power = max(Decimal(0), available_cash_dec - pending_cash)

        if side == "SELL" and product_type == "CNC":
            current_qty = pos.quantity if pos else 0
            free_sell_qty = max(0, current_qty - pending_sell_qty)
            if free_sell_qty < quantity:
                raise InvalidOrderException(
                    f"Insufficient available shares to sell in CNC. Total holding: {current_qty}, "
                    f"reserved in pending orders: {pending_sell_qty}, requested: {quantity}"
                )

        cost_model = CostModel(
            slippage_pct=0.05,
            product_type=product_type,
            instrument_type=instrument_type,
            segment=segment,
            exchange=exchange,
            symbol=sym_clean,
            brokerage_cfg=b_cfg,
        )

        # Evaluate bracket trigger sanity against reference price if supplied
        ref_price = (
            order_in.limit_price if order_type == "LIMIT" and order_in.limit_price
            else (order_in.stop_price if order_type == "STOP_LOSS" and order_in.stop_price else current_market_price)
        )
        if order_in.stop_loss_price:
            if side == "BUY" and order_in.stop_loss_price >= ref_price:
                raise InvalidOrderException("Stop Loss for a BUY order must be below entry price")
            if side == "SELL" and order_in.stop_loss_price <= ref_price:
                raise InvalidOrderException("Stop Loss for a SELL order must be above entry price")
        if order_in.target_price:
            if side == "BUY" and order_in.target_price <= ref_price:
                raise InvalidOrderException("Target Price for a BUY order must be above entry price")
            if side == "SELL" and order_in.target_price >= ref_price:
                raise InvalidOrderException("Target Price for a SELL order must be below entry price")

        should_fill = False
        nominal_exec_price = current_market_price

        if order_type == "MARKET":
            should_fill = True
            nominal_exec_price = current_market_price
        elif order_type == "LIMIT":
            if not order_in.limit_price or order_in.limit_price <= 0:
                raise InvalidOrderException("LIMIT order requires a positive limit_price")
            limit_p = order_in.limit_price
            if side == "BUY":
                exec_candidate = cost_model.calculate_execution_price(
                    current_market_price, "BUY", bid_price=bid_price, ask_price=ask_price
                )
                if exec_candidate <= limit_p:
                    should_fill = True
                    nominal_exec_price = current_market_price
            else:
                exec_candidate = cost_model.calculate_execution_price(
                    current_market_price, "SELL", bid_price=bid_price, ask_price=ask_price
                )
                if exec_candidate >= limit_p:
                    should_fill = True
                    nominal_exec_price = current_market_price
        elif order_type == "STOP_LOSS":
            if not order_in.stop_price or order_in.stop_price <= 0:
                raise InvalidOrderException("STOP_LOSS order requires a positive stop_price")
            stop_p = order_in.stop_price
            if side == "BUY":
                if current_market_price >= stop_p:
                    should_fill = True
                    nominal_exec_price = max(current_market_price, stop_p)
            else:
                if current_market_price <= stop_p:
                    should_fill = True
                    nominal_exec_price = min(current_market_price, stop_p)
        else:
            raise InvalidOrderException(f"Unsupported order type: {order_type}")

        if not should_fill:
            if role == "ENTRY" and (side == "BUY" or product_type != "CNC"):
                est_price = order_in.limit_price if order_in.limit_price else (order_in.stop_price or current_market_price)
                est_charges = cost_model.calculate_charges(quantity, est_price, side=side)
                margin_req = _compute_margin_required(
                    quantity=quantity,
                    price=est_price,
                    side=side,
                    product_type=product_type,
                    instrument_type=instrument_type,
                    segment=segment,
                    exchange=exchange,
                    lot_size=lot_size,
                    symbol=sym_clean,
                )
                est_cost = margin_req + to_decimal(est_charges)
                if available_buying_power < est_cost:
                    raise InsufficientFundsException(
                        required=round_cur(est_cost),
                        available=round_cur(available_buying_power),
                    )

            order = Order(
                user_id=user_id,
                symbol=sym_clean,
                instrument_key=order_in.instrument_key,
                exchange=exchange,
                segment=segment,
                product_type=product_type,
                instrument_type=instrument_type,
                lot_size=lot_size,
                side=side,
                order_type=order_type,
                quantity=quantity,
                limit_price=order_in.limit_price,
                stop_price=order_in.stop_price,
                stop_loss_price=order_in.stop_loss_price,
                target_price=order_in.target_price,
                parent_order_id=order_in.parent_order_id,
                order_role=role,
                status="PENDING",
                filled_quantity=0,
                average_price=0.0,
                charges=0.0,
                idempotency_key=order_in.idempotency_key,
            )
            db.add(order)
            db.commit()
            db.refresh(order)
            return order

        fill_price = cost_model.calculate_execution_price(
            nominal_exec_price, side, bid_price=bid_price, ask_price=ask_price
        )
        if order_type == "LIMIT":
            # A marketable limit fills no worse than limit price
            if side == "BUY":
                fill_price = min(fill_price, float(order_in.limit_price))
            else:
                fill_price = max(fill_price, float(order_in.limit_price))

        breakdown = cost_model.calculate_breakdown(
            quantity,
            fill_price,
            side=side,
            include_dp_charges=(product_type == "CNC" and side == "SELL"),
        )
        charges = breakdown.total_charges
        breakdown_dict = breakdown.to_dict()

        pos, realized_pnl = cls._apply_fill_accounting(
            db=db,
            portfolio=portfolio,
            pos=pos,
            user_id=user_id,
            sym_clean=sym_clean,
            instrument_key=order_in.instrument_key,
            exchange=exchange,
            segment=segment,
            product_type=product_type,
            instrument_type=instrument_type,
            lot_size=lot_size,
            side=side,
            quantity=quantity,
            fill_price=fill_price,
            charges=charges,
            available_buying_power=available_buying_power,
        )

        order = Order(
            user_id=user_id,
            symbol=sym_clean,
            instrument_key=order_in.instrument_key,
            exchange=exchange,
            segment=segment,
            product_type=product_type,
            instrument_type=instrument_type,
            lot_size=lot_size,
            side=side,
            order_type=order_type,
            quantity=quantity,
            limit_price=order_in.limit_price,
            stop_price=order_in.stop_price,
            stop_loss_price=order_in.stop_loss_price,
            target_price=order_in.target_price,
            parent_order_id=order_in.parent_order_id,
            order_role=role,
            status="FILLED",
            filled_quantity=quantity,
            average_price=fill_price,
            charges=charges,
            charge_breakdown=breakdown_dict,
            idempotency_key=order_in.idempotency_key,
        )
        db.add(order)
        db.flush()

        trade = Trade(
            user_id=user_id,
            order_id=order.id,
            symbol=sym_clean,
            instrument_key=order_in.instrument_key,
            exchange=exchange,
            segment=segment,
            product_type=product_type,
            side=side,
            quantity=quantity,
            price=fill_price,
            charges=charges,
            charge_breakdown=breakdown_dict,
            realized_pnl=realized_pnl,
        )
        db.add(trade)

        # Spawn bracket SL/TP child legs if requested on an entry order
        cls._spawn_bracket_legs(
            db,
            order,
            stop_loss_limit_price=getattr(order_in, "stop_loss_limit_price", None),
            stop_loss_execution=getattr(order_in, "stop_loss_execution", "MARKET"),
            target_execution=getattr(order_in, "target_execution", "LIMIT"),
        )
        cls._cancel_oco_siblings(db, order)

        audit = AuditLog(
            user_id=user_id,
            action=f"SIMULATED_ORDER_{side}_{order_type}_{product_type}",
            details={
                "order_id": order.id,
                "symbol": sym_clean,
                "product_type": product_type,
                "quantity": quantity,
                "fill_price": fill_price,
                "charges": charges,
                "charge_breakdown": breakdown_dict,
                "realized_pnl": realized_pnl,
            },
        )
        db.add(audit)
        db.commit()
        db.refresh(order)

        logger.info(
            f"[PAPER TRADING] {user_id} FILLED {product_type} {order_type} {side} {quantity} {sym_clean} "
            f"@ ₹{fill_price:.2f} (Charges: ₹{charges:.2f}, Realized P&L: ₹{realized_pnl:.2f})"
        )
        return order

    @classmethod
    def modify_order(
        cls,
        db: Session,
        user_id: str,
        order_id: str,
        patch: OrderModifyRequest,
    ) -> Order:
        """Modifies pending LIMIT / STOP_LOSS order trigger/limit price (used when dragging SL/TP lines on chart)."""
        order = db.query(Order).filter(
            Order.id == order_id,
            Order.user_id == user_id,
        ).first()
        if not order:
            raise EntityNotFoundException("Order", order_id)
        if order.status != "PENDING":
            raise InvalidOrderException(f"Only PENDING orders can be modified (current: {order.status})")

        if patch.limit_price is not None:
            order.limit_price = float(patch.limit_price)
        if patch.stop_price is not None:
            order.stop_price = float(patch.stop_price)
        if patch.quantity is not None:
            lot = max(1, order.lot_size or 1)
            if lot > 1 and patch.quantity % lot != 0:
                raise InvalidOrderException(f"Quantity must be a multiple of lot size {lot}")
            order.quantity = patch.quantity

        db.commit()
        db.refresh(order)
        return order

    @classmethod
    def attach_or_update_bracket(
        cls,
        db: Session,
        user_id: str,
        position_id: str,
        stop_loss_price: Optional[float],
        target_price: Optional[float],
        *,
        stop_loss_limit_price: Optional[float] = None,
        stop_loss_execution: str = "MARKET",
        target_execution: str = "LIMIT",
        clear_stop_loss: bool = False,
        clear_target: bool = False,
    ) -> List[Order]:
        """Creates, updates, or clears independent SL (SL-M / SL-L) & TP (LIMIT / MARKET) legs on an open position."""
        pos = db.query(Position).filter(
            Position.id == position_id,
            Position.user_id == user_id,
        ).first()
        if not pos or pos.quantity == 0:
            raise EntityNotFoundException("Open Position", position_id)

        is_long = pos.quantity > 0
        abs_qty = abs(pos.quantity)
        exit_side = "SELL" if is_long else "BUY"
        ref = pos.current_price or pos.average_buy_price

        if stop_loss_price is not None and not clear_stop_loss:
            if is_long and stop_loss_price >= ref:
                raise InvalidOrderException("Stop Loss for a LONG position must be below current/entry price")
            if not is_long and stop_loss_price <= ref:
                raise InvalidOrderException("Stop Loss for a SHORT position must be above current/entry price")
        if target_price is not None and not clear_target:
            if is_long and target_price <= ref:
                raise InvalidOrderException("Target Price for a LONG position must be above current/entry price")
            if not is_long and target_price >= ref:
                raise InvalidOrderException("Target Price for a SHORT position must be below current/entry price")

        parent_key = f"pos_bracket_{pos.id}"
        existing_legs = db.query(Order).filter(
            Order.user_id == user_id,
            Order.symbol == pos.symbol,
            Order.product_type == pos.product_type,
            Order.status == "PENDING",
            Order.order_role.in_(["SL", "TP"]),
        ).all()

        updated: List[Order] = []
        by_role = {o.order_role: o for o in existing_legs}

        if clear_stop_loss and "SL" in by_role:
            by_role["SL"].status = "CANCELLED"
        if clear_target and "TP" in by_role:
            by_role["TP"].status = "CANCELLED"

        sl_exec = (stop_loss_execution or "MARKET").upper()
        tp_exec = (target_execution or "LIMIT").upper()
        sl_lim_val = (
            float(stop_loss_limit_price)
            if sl_exec == "LIMIT" and stop_loss_limit_price and stop_loss_limit_price > 0
            else (float(stop_loss_price) if sl_exec == "LIMIT" and stop_loss_price else None)
        )

        for role, otype, new_val, should_clear in [
            ("SL", "STOP_LOSS", stop_loss_price, clear_stop_loss),
            ("TP", "LIMIT", target_price, clear_target),
        ]:
            if should_clear or new_val is None:
                continue
            existing = by_role.get(role)
            if existing:
                if role == "SL":
                    existing.stop_price = float(new_val)
                    existing.limit_price = sl_lim_val
                else:
                    existing.limit_price = float(new_val)
                    existing.stop_price = float(new_val) if tp_exec == "MARKET" else None
                existing.quantity = abs_qty
                updated.append(existing)
            else:
                leg = Order(
                    user_id=user_id,
                    symbol=pos.symbol,
                    instrument_key=pos.instrument_key,
                    exchange=pos.exchange or "NSE",
                    segment=pos.segment or "NSE_EQ",
                    product_type=pos.product_type or "CNC",
                    instrument_type=pos.instrument_type or "EQ",
                    lot_size=pos.lot_size or 1,
                    side=exit_side,
                    order_type=otype,
                    quantity=abs_qty,
                    limit_price=(float(new_val) if role == "TP" else sl_lim_val),
                    stop_price=(float(new_val) if role == "SL" else (float(new_val) if tp_exec == "MARKET" else None)),
                    parent_order_id=parent_key,
                    order_role=role,
                    status="PENDING",
                    filled_quantity=0,
                    average_price=0.0,
                    charges=0.0,
                )
                db.add(leg)
                updated.append(leg)

        db.commit()
        for o in updated:
            db.refresh(o)
        return updated

    @classmethod
    def close_position(
        cls,
        db: Session,
        user_id: str,
        position_id: str,
        current_market_price: float,
    ) -> Order:
        """Squares off an open long or short position and cancels any pending SL/TP legs."""
        pos = db.query(Position).filter(
            Position.id == position_id,
            Position.user_id == user_id,
        ).first()
        if not pos or pos.quantity == 0:
            raise EntityNotFoundException("Open Position", position_id)

        db.query(Order).filter(
            Order.user_id == user_id,
            Order.symbol == pos.symbol,
            Order.product_type == pos.product_type,
            Order.status == "PENDING",
            Order.order_role.in_(["SL", "TP"]),
        ).update({"status": "CANCELLED"}, synchronize_session=False)
        db.commit()

        exit_side = "SELL" if pos.quantity > 0 else "BUY"
        order_req = OrderCreate(
            symbol=pos.symbol,
            instrument_key=pos.instrument_key,
            exchange=pos.exchange or "NSE",
            segment=pos.segment or "NSE_EQ",
            product_type=pos.product_type or "CNC",
            instrument_type=pos.instrument_type or "EQ",
            lot_size=pos.lot_size or 1,
            side=exit_side,
            order_type="MARKET",
            quantity=abs(pos.quantity),
        )
        return cls.execute_simulated_order(
            db, user_id, order_req, current_market_price=current_market_price
        )

    @classmethod
    def cancel_order(cls, db: Session, user_id: str, order_id: str) -> Order:
        updated_count = db.query(Order).filter(
            Order.id == order_id,
            Order.user_id == user_id,
            Order.status == "PENDING",
        ).update({"status": "CANCELLED"}, synchronize_session=False)

        if updated_count == 0:
            order = db.query(Order).filter(Order.id == order_id, Order.user_id == user_id).first()
            if not order:
                raise EntityNotFoundException("Order", order_id)
            raise InvalidOrderException(f"Order cannot be cancelled. Current status: {order.status}")

        db.commit()
        order = db.query(Order).filter(Order.id == order_id, Order.user_id == user_id).first()
        logger.info(f"[PAPER TRADING] Order {order_id} atomically cancelled by user {user_id}")
        return order

    @classmethod
    def process_market_tick(
        cls,
        db: Session,
        symbol: str,
        current_market_price: float,
        user_id: Optional[str] = None,
        source: str = "TRUSTED_MARKET_INGESTION",
        timestamp: Optional[str] = None,
        bar_open: Optional[float] = None,
        bar_high: Optional[float] = None,
        bar_low: Optional[float] = None,
        instrument_key: Optional[str] = None,
        bid_price: Optional[float] = None,
        ask_price: Optional[float] = None,
    ) -> List[Order]:
        """
        Event-driven pending order evaluation and position mark-to-market.
        Supports matching by symbol or canonical instrument_key, L1 bid/ask slippage,
        OCO SL/TP bracket cancellation, and both long/short positions.
        """
        sym_clean = symbol.upper()
        query = db.query(Order).filter(Order.status == "PENDING")
        if instrument_key:
            query = query.filter(
                (Order.symbol == sym_clean) | (Order.instrument_key == instrument_key)
            )
        else:
            query = query.filter(Order.symbol == sym_clean)
        if user_id:
            query = query.filter(Order.user_id == user_id)

        pending_orders = query.all()
        filled_orders: List[Order] = []

        for o_candidate in pending_orders:
            try:
                try:
                    order = db.query(Order).filter(
                        Order.id == o_candidate.id,
                        Order.status == "PENDING",
                    ).with_for_update().first()
                except OperationalError:
                    order = db.query(Order).filter(
                        Order.id == o_candidate.id,
                        Order.status == "PENDING",
                    ).first()

                if not order:
                    continue

                order_user_id = order.user_id
                side = order.side.upper()
                order_type = order.order_type.upper()
                quantity = order.quantity
                prod = (order.product_type or "CNC").upper()
                exch = (order.exchange or "NSE").upper()
                seg = (order.segment or "NSE_EQ").upper()
                inst_t = (order.instrument_type or "EQ").upper()
                lot_sz = max(1, order.lot_size or 1)
                b_cfg = _user_brokerage_settings(db, order_user_id)
                cost_model = CostModel(
                    slippage_pct=0.05,
                    product_type=prod,
                    instrument_type=inst_t,
                    segment=seg,
                    exchange=exch,
                    symbol=order.symbol,
                    brokerage_cfg=b_cfg,
                )

                should_fill = False
                nominal_exec_price = current_market_price

                if order_type == "LIMIT":
                    limit_p = order.limit_price or 0.0
                    if side == "BUY":
                        reference = bar_low if bar_low is not None else current_market_price
                        can_fill = (
                            reference <= limit_p
                            if bar_low is not None
                            else cost_model.calculate_execution_price(
                                reference, "BUY", bid_price=bid_price, ask_price=ask_price
                            ) <= limit_p
                        )
                        if can_fill:
                            should_fill = True
                            nominal_exec_price = min(bar_open, limit_p) if bar_open is not None else current_market_price
                    else:
                        reference = bar_high if bar_high is not None else current_market_price
                        can_fill = (
                            reference >= limit_p
                            if bar_high is not None
                            else cost_model.calculate_execution_price(
                                reference, "SELL", bid_price=bid_price, ask_price=ask_price
                            ) >= limit_p
                        )
                        if can_fill:
                            should_fill = True
                            nominal_exec_price = max(bar_open, limit_p) if bar_open is not None else current_market_price

                elif order_type == "STOP_LOSS":
                    stop_p = order.stop_price or 0.0
                    lim_p = order.limit_price
                    if side == "BUY":
                        reference = bar_high if bar_high is not None else current_market_price
                        if reference >= stop_p:
                            if lim_p is not None and lim_p > 0:
                                check_ref = bar_low if bar_low is not None else current_market_price
                                if check_ref <= lim_p:
                                    should_fill = True
                                    nominal_exec_price = min(lim_p, max(bar_open, stop_p) if bar_open is not None else max(current_market_price, stop_p))
                            else:
                                should_fill = True
                                nominal_exec_price = max(bar_open, stop_p) if bar_open is not None else max(current_market_price, stop_p)
                    else:
                        reference = bar_low if bar_low is not None else current_market_price
                        if reference <= stop_p:
                            if lim_p is not None and lim_p > 0:
                                check_ref = bar_high if bar_high is not None else current_market_price
                                if check_ref >= lim_p:
                                    should_fill = True
                                    nominal_exec_price = max(lim_p, min(bar_open, stop_p) if bar_open is not None else min(current_market_price, stop_p))
                            else:
                                should_fill = True
                                nominal_exec_price = min(bar_open, stop_p) if bar_open is not None else min(current_market_price, stop_p)

                if not should_fill:
                    continue

                portfolio = cls.get_or_create_portfolio(db, order_user_id, lock=True)
                pos = cls._find_position(db, order_user_id, order.symbol, prod, lock=True)

                tp_market_on_touch = (order.order_role or "").upper() == "TP" and order.stop_price is not None
                if order_type == "LIMIT" and not tp_market_on_touch:
                    fill_price = nominal_exec_price
                elif order_type == "STOP_LOSS" and order.limit_price is not None and order.limit_price > 0:
                    slipped = cost_model.calculate_execution_price(
                        nominal_exec_price, side, bid_price=bid_price, ask_price=ask_price
                    )
                    fill_price = min(slipped, float(order.limit_price)) if side == "BUY" else max(slipped, float(order.limit_price))
                else:
                    fill_price = cost_model.calculate_execution_price(
                        nominal_exec_price, side, bid_price=bid_price, ask_price=ask_price
                    )
                breakdown = cost_model.calculate_breakdown(
                    quantity,
                    fill_price,
                    side=side,
                    include_dp_charges=(prod == "CNC" and side == "SELL"),
                )
                charges = breakdown.total_charges
                breakdown_dict = breakdown.to_dict()

                try:
                    pos, realized_pnl = cls._apply_fill_accounting(
                        db=db,
                        portfolio=portfolio,
                        pos=pos,
                        user_id=order_user_id,
                        sym_clean=order.symbol,
                        instrument_key=order.instrument_key or instrument_key,
                        exchange=exch,
                        segment=seg,
                        product_type=prod,
                        instrument_type=inst_t,
                        lot_size=lot_sz,
                        side=side,
                        quantity=quantity,
                        fill_price=fill_price,
                        charges=charges,
                        available_buying_power=to_decimal(portfolio.available_cash),
                    )
                except (InsufficientFundsException, InvalidOrderException) as rej:
                    logger.warning(f"Pending order {order.id} rejected at execution: {rej}")
                    order.status = "REJECTED"
                    db.commit()
                    continue

                order.status = "FILLED"
                order.filled_quantity = quantity
                order.average_price = fill_price
                order.charges = charges
                order.charge_breakdown = breakdown_dict

                trade = Trade(
                    user_id=order_user_id,
                    order_id=order.id,
                    symbol=order.symbol,
                    instrument_key=order.instrument_key or instrument_key,
                    exchange=exch,
                    segment=seg,
                    product_type=prod,
                    side=side,
                    quantity=quantity,
                    price=fill_price,
                    charges=charges,
                    charge_breakdown=breakdown_dict,
                    realized_pnl=realized_pnl,
                )
                db.add(trade)

                cls._spawn_bracket_legs(db, order)
                cls._cancel_oco_siblings(db, order)

                audit = AuditLog(
                    user_id=order_user_id,
                    action=f"SIMULATED_PENDING_FILLED_{side}_{order_type}_{prod}",
                    details={
                        "order_id": order.id,
                        "symbol": order.symbol,
                        "product_type": prod,
                        "quantity": quantity,
                        "fill_price": fill_price,
                        "charges": charges,
                        "charge_breakdown": breakdown_dict,
                        "realized_pnl": realized_pnl,
                        "tick_source": source,
                        "tick_timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
                    },
                )
                db.add(audit)
                db.commit()
                db.refresh(order)
                filled_orders.append(order)

            except Exception as e:
                db.rollback()
                logger.error(f"[PAPER TRADING] Error executing pending order {o_candidate.id}: {e}")
                continue

        # Mark all active open long and short positions against this authoritative tick
        pos_q = db.query(Position).filter(Position.quantity != 0)
        if instrument_key:
            pos_q = pos_q.filter((Position.symbol == sym_clean) | (Position.instrument_key == instrument_key))
        else:
            pos_q = pos_q.filter(Position.symbol == sym_clean)
        if user_id:
            pos_q = pos_q.filter(Position.user_id == user_id)

        positions = pos_q.all()
        for position in positions:
            position.current_price = current_market_price
            if position.quantity > 0:
                position.unrealized_pnl = round_cur(
                    (to_decimal(current_market_price) - to_decimal(position.average_buy_price))
                    * to_decimal(position.quantity)
                )
            else:
                position.unrealized_pnl = round_cur(
                    (to_decimal(position.average_buy_price) - to_decimal(current_market_price))
                    * to_decimal(abs(position.quantity))
                )
        if positions:
            db.commit()

        return filled_orders

    @classmethod
    def get_portfolio_summary(cls, db: Session, user_id: str) -> PortfolioResponse:
        portfolio = cls.get_or_create_portfolio(db, user_id)
        positions = db.query(Position).filter(
            Position.user_id == user_id,
            Position.quantity != 0,
        ).all()

        pos_responses: List[PositionResponse] = []
        total_unrealized = Decimal(0)
        locked_equity = Decimal(0)
        current_gross_val = Decimal(0)

        for p in positions:
            d_abs_qty = to_decimal(abs(p.quantity))
            d_curr = to_decimal(p.current_price)
            d_unr = to_decimal(p.unrealized_pnl)
            total_unrealized += d_unr
            current_gross_val += d_abs_qty * d_curr
            if (p.product_type or "CNC").upper() == "CNC" and p.quantity > 0:
                locked_equity += d_abs_qty * d_curr
            else:
                locked_equity += to_decimal(p.margin_blocked) + d_unr
            pos_responses.append(PositionResponse.model_validate(p))

        portfolio.unrealized_pnl = round_cur(total_unrealized)
        total_equity = round_cur(to_decimal(portfolio.available_cash) + locked_equity)
        net_pnl = round_cur(to_decimal(portfolio.realized_pnl) + to_decimal(portfolio.unrealized_pnl))

        return PortfolioResponse(
            initial_capital=portfolio.initial_capital,
            available_cash=round_cur(to_decimal(portfolio.available_cash)),
            invested_amount=round_cur(current_gross_val),
            total_equity=total_equity,
            realized_pnl=round_cur(to_decimal(portfolio.realized_pnl)),
            unrealized_pnl=round_cur(to_decimal(portfolio.unrealized_pnl)),
            net_pnl=net_pnl,
            positions=pos_responses,
        )

    @classmethod
    def build_trade_pnl_summary(cls, db: Session, user_id: str) -> Dict[str, Any]:
        """
        Matches chronological BUY & SELL executions per (symbol, product_type) via FIFO
        so the UI displays exact Buy/Sell prices & times, Qty, Product, Gross P&L,
        itemized Zerodha Brokerage + Statutory Taxes, and Net Realized P&L.
        """
        trades_asc = (
            db.query(Trade)
            .filter(Trade.user_id == user_id)
            .order_by(Trade.executed_at.asc(), Trade.id.asc())
            .all()
        )
        portfolio = cls.get_portfolio_summary(db, user_id)

        tax_fields = ("brokerage", "stt_ctt", "exchange_txn", "sebi_charges", "stamp_duty", "gst", "dp_charges")
        # Open FIFO queues per (symbol, product_type): list of {"qty": int, "signed": int, "price": float, "time": str, "side": str, "charges_per_unit": float, "bd_per_unit": dict}
        queues: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        closed_trades: List[Dict[str, Any]] = []

        total_gross = Decimal(0)
        total_brok = Decimal(0)
        total_charges = Decimal(0)

        for t in trades_asc:
            bd = t.charge_breakdown if isinstance(t.charge_breakdown, dict) else {}
            qty = int(t.quantity or 0)
            if qty <= 0:
                continue
            key = (t.symbol.upper(), (t.product_type or "CNC").upper())
            q_list = queues.setdefault(key, [])
            side = t.side.upper()
            signed = qty if side == "BUY" else -qty
            t_time = t.executed_at.isoformat() if t.executed_at else ""
            total_brok += to_decimal(float(bd.get("brokerage") or 0.0))
            total_charges += to_decimal(float(t.charges or 0.0))

            rem = qty
            rem_charges = float(t.charges or 0.0)
            rem_bd = {k: float(bd.get(k) or 0.0) for k in tax_fields}

            while rem > 0 and q_list and ((q_list[0]["signed"] > 0 and signed < 0) or (q_list[0]["signed"] < 0 and signed > 0)):
                head = q_list[0]
                match_qty = min(rem, head["qty"])
                exit_ratio = match_qty / rem
                entry_ratio = match_qty / head["qty"]

                exit_chg = rem_charges * exit_ratio
                entry_chg = head["charges"] * entry_ratio
                leg_charges = round(entry_chg + exit_chg, 2)

                merged_bd: Dict[str, float] = {}
                for k in tax_fields:
                    v = head["bd"][k] * entry_ratio + rem_bd[k] * exit_ratio
                    merged_bd[k] = round(v, 2)
                    head["bd"][k] = max(0.0, head["bd"][k] - head["bd"][k] * entry_ratio)
                    rem_bd[k] = max(0.0, rem_bd[k] - rem_bd[k] * exit_ratio)

                direction = "LONG" if head["signed"] > 0 else "SHORT"
                buy_price = head["price"] if direction == "LONG" else float(t.price)
                sell_price = float(t.price) if direction == "LONG" else head["price"]
                buy_time = head["time"] if direction == "LONG" else t_time
                sell_time = t_time if direction == "LONG" else head["time"]

                gross_dec = (
                    (to_decimal(float(t.price)) - to_decimal(head["price"])) * to_decimal(match_qty)
                    if direction == "LONG"
                    else (to_decimal(head["price"]) - to_decimal(float(t.price))) * to_decimal(match_qty)
                )
                gross_val = round_cur(gross_dec)
                net_val = round_cur(gross_dec - to_decimal(leg_charges))
                total_gross += gross_dec

                closed_trades.append(
                    {
                        "symbol": t.symbol,
                        "product_type": (t.product_type or "CNC").upper(),
                        "exchange": t.exchange or "NSE",
                        "segment": t.segment or "NSE_EQ",
                        "direction": direction,
                        "quantity": match_qty,
                        "buy_price": round(buy_price, 2),
                        "sell_price": round(sell_price, 2),
                        "buy_time": buy_time,
                        "sell_time": sell_time,
                        "entry_time": head["time"],
                        "exit_time": t_time,
                        "gross_pnl": gross_val,
                        "brokerage": merged_bd["brokerage"],
                        "taxes": round(leg_charges - merged_bd["brokerage"], 2),
                        "total_charges": leg_charges,
                        "charge_breakdown": merged_bd,
                        "net_pnl": net_val,
                    }
                )

                rem -= match_qty
                rem_charges = max(0.0, rem_charges - exit_chg)
                head["qty"] -= match_qty
                head["charges"] = max(0.0, head["charges"] - entry_chg)
                if head["qty"] <= 0:
                    q_list.pop(0)

            if rem > 0:
                q_list.append(
                    {
                        "qty": rem,
                        "signed": rem if side == "BUY" else -rem,
                        "price": float(t.price),
                        "time": t_time,
                        "side": side,
                        "charges": rem_charges,
                        "bd": rem_bd,
                    }
                )

        closed_trades.reverse()
        executions = [TradeResponse.model_validate(t).model_dump() for t in reversed(trades_asc)]
        total_charges_f = round_cur(total_charges)
        total_brok_f = round_cur(total_brok)
        return {
            "closed_trades": closed_trades,
            "executions": executions,
            "totals": {
                "closed_count": len(closed_trades),
                "execution_count": len(executions),
                "gross_realized_pnl": round_cur(total_gross),
                "total_brokerage": total_brok_f,
                "total_taxes": round(total_charges_f - total_brok_f, 2),
                "total_charges": total_charges_f,
                "net_realized_pnl": portfolio.realized_pnl,
                "unrealized_pnl": portfolio.unrealized_pnl,
                "net_total_pnl": portfolio.net_pnl,
            },
        }
