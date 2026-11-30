import uuid
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone
from typing import List, Optional, Tuple
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError
from backend.app.models.entities import (
    Order, Trade, VirtualPortfolio, Position, AuditLog
)
from backend.app.schemas.schemas import OrderCreate, OrderResponse, PortfolioResponse, PositionResponse
from backend.app.core.exceptions import (
    InsufficientFundsException, InvalidOrderException, EntityNotFoundException
)
from backend.app.backtesting.costs import CostModel
from backend.app.core.logging import logger


def to_decimal(val: float) -> Decimal:
    return Decimal(str(round(val, 4)))


def round_cur(val: Decimal) -> float:
    return float(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


class PaperTradingEngine:
    @staticmethod
    def get_or_create_portfolio(db: Session, user_id: str, default_capital: float = 1000000.0, lock: bool = False) -> VirtualPortfolio:
        query = db.query(VirtualPortfolio).filter(VirtualPortfolio.user_id == user_id)
        if lock:
            try:
                query = query.with_for_update()
            except OperationalError:
                pass  # SQLite does not support SELECT ... FOR UPDATE
        portfolio = query.first()
        if not portfolio:
            portfolio = VirtualPortfolio(
                user_id=user_id,
                initial_capital=default_capital,
                available_cash=default_capital,
                invested_amount=0.0,
                realized_pnl=0.0,
                unrealized_pnl=0.0
            )
            db.add(portfolio)
            db.commit()
            db.refresh(portfolio)
        return portfolio

    @classmethod
    def get_pending_reservations(cls, db: Session, user_id: str, symbol: Optional[str] = None) -> Tuple[Decimal, int]:
        """
        Calculates total reserved funds (for BUYs) and reserved share quantity (for SELLs)
        currently committed in active PENDING orders.
        """
        cost_model = CostModel(slippage_pct=0.05, brokerage_per_trade=20.0)
        pending_orders = db.query(Order).filter(
            Order.user_id == user_id,
            Order.status == "PENDING"
        ).all()

        reserved_cash = Decimal(0)
        reserved_sell_qty = 0

        for o in pending_orders:
            if o.side == "BUY":
                est_p = o.limit_price or o.stop_price or 0.0
                charges = cost_model.calculate_charges(o.quantity, est_p)
                est_total = (to_decimal(est_p) * to_decimal(o.quantity)) + to_decimal(charges)
                reserved_cash += est_total
            elif o.side == "SELL":
                if symbol and o.symbol.upper() == symbol.upper():
                    reserved_sell_qty += o.quantity

        return reserved_cash, reserved_sell_qty

    @classmethod
    def execute_simulated_order(
        cls,
        db: Session,
        user_id: str,
        order_in: OrderCreate,
        current_market_price: float
    ) -> Order:
        """
        Executes or registers a simulated order with strict reservation accounting
        and order type semantics (MARKET, LIMIT, STOP_LOSS).
        """
        portfolio = cls.get_or_create_portfolio(db, user_id, lock=True)
        cost_model = CostModel(slippage_pct=0.05, brokerage_per_trade=20.0)

        # Scoped user idempotency check
        if order_in.idempotency_key:
            existing = db.query(Order).filter(
                Order.user_id == user_id,
                Order.idempotency_key == order_in.idempotency_key
            ).first()
            if existing:
                logger.info(f"Idempotent order duplicate detected for user {user_id}: {order_in.idempotency_key}")
                return existing

        side = order_in.side.upper()
        order_type = order_in.order_type.upper()
        quantity = order_in.quantity
        sym_clean = order_in.symbol.upper()

        if quantity <= 0:
            raise InvalidOrderException("Order quantity must be at least 1")

        # Position tracking
        pos_query = db.query(Position).filter(
            Position.user_id == user_id,
            Position.symbol == sym_clean
        )
        try:
            pos = pos_query.with_for_update().first()
        except OperationalError:
            pos = pos_query.first()

        # Calculate current pending reservations
        pending_cash, pending_sell_qty = cls.get_pending_reservations(db, user_id, symbol=sym_clean)
        available_cash_dec = to_decimal(portfolio.available_cash)
        available_buying_power = max(Decimal(0), available_cash_dec - pending_cash)

        # Validate SELL orders have sufficient inventory accounting for pending reservations
        if side == "SELL":
            current_qty = pos.quantity if pos else 0
            free_sell_qty = max(0, current_qty - pending_sell_qty)
            if free_sell_qty < quantity:
                raise InvalidOrderException(
                    f"Insufficient available shares to sell. Total holding: {current_qty}, "
                    f"reserved in pending orders: {pending_sell_qty}, requested: {quantity}"
                )

        # Check execution condition based on order type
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
                exec_candidate = cost_model.calculate_execution_price(current_market_price, "BUY")
                if exec_candidate <= limit_p:
                    should_fill = True
                    nominal_exec_price = current_market_price
            else:  # SELL
                exec_candidate = cost_model.calculate_execution_price(current_market_price, "SELL")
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
                    # Conservative gap-up: execute at higher current market price
                    nominal_exec_price = max(current_market_price, stop_p)
            else:  # SELL
                if current_market_price <= stop_p:
                    should_fill = True
                    # Conservative gap-down: execute at lower current market price
                    nominal_exec_price = min(current_market_price, stop_p)
        else:
            raise InvalidOrderException(f"Unsupported order type: {order_type}")

        # If conditions not yet met, register as PENDING with reservation validation
        if not should_fill:
            if side == "BUY":
                est_price = order_in.limit_price if order_in.limit_price else (order_in.stop_price or current_market_price)
                est_charges = cost_model.calculate_charges(quantity, est_price)
                est_cost = (to_decimal(est_price) * to_decimal(quantity)) + to_decimal(est_charges)
                if available_buying_power < est_cost:
                    raise InsufficientFundsException(
                        required=round_cur(est_cost),
                        available=round_cur(available_buying_power)
                    )

            order = Order(
                user_id=user_id,
                symbol=sym_clean,
                side=side,
                order_type=order_type,
                quantity=quantity,
                limit_price=order_in.limit_price,
                stop_price=order_in.stop_price,
                status="PENDING",
                filled_quantity=0,
                average_price=0.0,
                charges=0.0,
                idempotency_key=order_in.idempotency_key
            )
            db.add(order)
            db.commit()
            db.refresh(order)
            logger.info(f"[PAPER TRADING] Order {order.id} registered as PENDING ({order_type} {side} {quantity} @ {order_in.limit_price or order_in.stop_price})")
            return order

        # Execute and fill order
        fill_price = cost_model.calculate_execution_price(nominal_exec_price, side)
        charges = cost_model.calculate_charges(quantity, fill_price)

        d_fill = to_decimal(fill_price)
        d_qty = to_decimal(quantity)
        d_charges = to_decimal(charges)
        d_turnover = d_fill * d_qty

        if side == "BUY":
            d_total_req = d_turnover + d_charges
            f_total_req = round_cur(d_total_req)

            if available_buying_power < d_total_req:
                raise InsufficientFundsException(required=f_total_req, available=round_cur(available_buying_power))

            portfolio.available_cash = round_cur(to_decimal(portfolio.available_cash) - d_total_req)
            
            # Capitalize buy-side charges into acquisition cost basis
            acquisition_cost = d_turnover + d_charges
            portfolio.invested_amount = round_cur(to_decimal(portfolio.invested_amount) + acquisition_cost)

            if not pos:
                pos = Position(
                    user_id=user_id,
                    symbol=sym_clean,
                    quantity=quantity,
                    average_buy_price=round_cur(acquisition_cost / d_qty),
                    current_price=fill_price,
                    unrealized_pnl=0.0
                )
                db.add(pos)
            else:
                old_total_cost = to_decimal(pos.quantity) * to_decimal(pos.average_buy_price)
                new_total_cost = old_total_cost + acquisition_cost
                new_qty = pos.quantity + quantity
                pos.quantity = new_qty
                pos.average_buy_price = round_cur(new_total_cost / to_decimal(new_qty))
                pos.current_price = fill_price
                pos.unrealized_pnl = round_cur((to_decimal(fill_price) - to_decimal(pos.average_buy_price)) * to_decimal(new_qty))

            realized_pnl = 0.0

        else:  # SELL
            net_revenue = d_turnover - d_charges
            f_net_revenue = round_cur(net_revenue)
            portfolio.available_cash = round_cur(to_decimal(portfolio.available_cash) + net_revenue)

            # Cost basis of sold quantity
            cost_basis = to_decimal(pos.average_buy_price) * d_qty
            portfolio.invested_amount = round_cur(max(Decimal(0), to_decimal(portfolio.invested_amount) - cost_basis))

            # Realized P&L includes deduction of sell charges
            realized_trade_pnl = net_revenue - cost_basis
            realized_pnl = round_cur(realized_trade_pnl)
            portfolio.realized_pnl = round_cur(to_decimal(portfolio.realized_pnl) + realized_trade_pnl)

            pos.quantity -= quantity
            if pos.quantity == 0:
                pos.unrealized_pnl = 0.0
            else:
                pos.current_price = fill_price
                pos.unrealized_pnl = round_cur((to_decimal(fill_price) - to_decimal(pos.average_buy_price)) * to_decimal(pos.quantity))

        order = Order(
            user_id=user_id,
            symbol=sym_clean,
            side=side,
            order_type=order_type,
            quantity=quantity,
            limit_price=order_in.limit_price,
            stop_price=order_in.stop_price,
            status="FILLED",
            filled_quantity=quantity,
            average_price=fill_price,
            charges=charges,
            idempotency_key=order_in.idempotency_key
        )
        db.add(order)
        db.flush()

        trade = Trade(
            user_id=user_id,
            order_id=order.id,
            symbol=sym_clean,
            side=side,
            quantity=quantity,
            price=fill_price,
            charges=charges,
            realized_pnl=realized_pnl
        )
        db.add(trade)

        audit = AuditLog(
            user_id=user_id,
            action=f"SIMULATED_ORDER_{side}_{order_type}",
            details={
                "order_id": order.id,
                "symbol": sym_clean,
                "quantity": quantity,
                "fill_price": fill_price,
                "charges": charges,
                "realized_pnl": realized_pnl
            }
        )
        db.add(audit)
        db.commit()
        db.refresh(order)

        logger.info(
            f"[PAPER TRADING] {user_id} FILLED {order_type} {side} {quantity} {sym_clean} "
            f"@ ₹{fill_price:.2f} (Charges: ₹{charges:.2f}, Realized P&L: ₹{realized_pnl:.2f})"
        )
        return order

    @classmethod
    def cancel_order(cls, db: Session, user_id: str, order_id: str) -> Order:
        """
        Cancels an eligible pending simulated order atomically with row locking / atomic update.
        """
        # Execute an atomic update to transition strictly from PENDING to CANCELLED
        updated_count = db.query(Order).filter(
            Order.id == order_id,
            Order.user_id == user_id,
            Order.status == "PENDING"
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
        timestamp: Optional[str] = None
    ) -> List[Order]:
        """
        Event-driven pending order evaluation.
        Processes eligible PENDING orders upon authoritative market price update.
        If user_id is provided, strictly restricts evaluation to orders owned by that user.
        Uses database row-locking and atomic state checks to guarantee concurrency safety.
        """
        cost_model = CostModel(slippage_pct=0.05, brokerage_per_trade=20.0)
        sym_clean = symbol.upper()

        query = db.query(Order).filter(
            Order.symbol == sym_clean,
            Order.status == "PENDING"
        )
        if user_id:
            query = query.filter(Order.user_id == user_id)

        pending_orders = query.all()
        filled_orders: List[Order] = []

        for o_candidate in pending_orders:
            try:
                # Atomically lock and refresh the order row to prevent concurrent double-fills
                try:
                    order = db.query(Order).filter(
                        Order.id == o_candidate.id,
                        Order.status == "PENDING"
                    ).with_for_update().first()
                except OperationalError:
                    order = db.query(Order).filter(
                        Order.id == o_candidate.id,
                        Order.status == "PENDING"
                    ).first()
    
                if not order:
                    # Order was already processed, filled, or cancelled by a concurrent transaction
                    continue
    
                order_user_id = order.user_id
                side = order.side.upper()
                order_type = order.order_type.upper()
                quantity = order.quantity
    
                should_fill = False
                nominal_exec_price = current_market_price
    
                if order_type == "LIMIT":
                    limit_p = order.limit_price or 0.0
                    if side == "BUY":
                        candidate_p = cost_model.calculate_execution_price(current_market_price, "BUY")
                        if candidate_p <= limit_p:
                            should_fill = True
                            nominal_exec_price = current_market_price
                    else:  # SELL
                        candidate_p = cost_model.calculate_execution_price(current_market_price, "SELL")
                        if candidate_p >= limit_p:
                            should_fill = True
                            nominal_exec_price = current_market_price
    
                elif order_type == "STOP_LOSS":
                    stop_p = order.stop_price or 0.0
                    if side == "BUY":
                        if current_market_price >= stop_p:
                            should_fill = True
                            nominal_exec_price = max(current_market_price, stop_p)
                    else:  # SELL
                        if current_market_price <= stop_p:
                            should_fill = True
                            nominal_exec_price = min(current_market_price, stop_p)
    
                if not should_fill:
                    continue
    
                portfolio = cls.get_or_create_portfolio(db, order_user_id, lock=True)
                pos_query = db.query(Position).filter(
                    Position.user_id == order_user_id,
                    Position.symbol == sym_clean
                )
                try:
                    pos = pos_query.with_for_update().first()
                except OperationalError:
                    pos = pos_query.first()
    
                fill_price = cost_model.calculate_execution_price(nominal_exec_price, side)
                charges = cost_model.calculate_charges(quantity, fill_price)
    
                d_fill = to_decimal(fill_price)
                d_qty = to_decimal(quantity)
                d_charges = to_decimal(charges)
                d_turnover = d_fill * d_qty
    
                if side == "BUY":
                    d_total_req = d_turnover + d_charges
                    f_total_req = round_cur(d_total_req)
    
                    if portfolio.available_cash < f_total_req:
                        logger.warning(f"Pending order {order.id} rejected due to insufficient funds at execution")
                        order.status = "REJECTED"
                        db.commit()
                        continue
    
                    portfolio.available_cash = round_cur(to_decimal(portfolio.available_cash) - d_total_req)
                    acquisition_cost = d_turnover + d_charges
                    portfolio.invested_amount = round_cur(to_decimal(portfolio.invested_amount) + acquisition_cost)
    
                    if not pos:
                        pos = Position(
                            user_id=order_user_id,
                            symbol=sym_clean,
                            quantity=quantity,
                            average_buy_price=round_cur(acquisition_cost / d_qty),
                            current_price=fill_price,
                            unrealized_pnl=0.0
                        )
                        db.add(pos)
                    else:
                        old_total_cost = to_decimal(pos.quantity) * to_decimal(pos.average_buy_price)
                        new_total_cost = old_total_cost + acquisition_cost
                        new_qty = pos.quantity + quantity
                        pos.quantity = new_qty
                        pos.average_buy_price = round_cur(new_total_cost / to_decimal(new_qty))
                        pos.current_price = fill_price
                        pos.unrealized_pnl = round_cur((to_decimal(fill_price) - to_decimal(pos.average_buy_price)) * to_decimal(new_qty))
    
                    realized_pnl = 0.0
    
                else:  # SELL
                    current_holdings = pos.quantity if pos else 0
                    if current_holdings < quantity:
                        logger.warning(f"Pending order {order.id} rejected due to insufficient position inventory")
                        order.status = "REJECTED"
                        db.commit()
                        continue
    
                    net_revenue = d_turnover - d_charges
                    f_net_revenue = round_cur(net_revenue)
                    portfolio.available_cash = round_cur(to_decimal(portfolio.available_cash) + net_revenue)
    
                    cost_basis = to_decimal(pos.average_buy_price) * d_qty
                    portfolio.invested_amount = round_cur(max(Decimal(0), to_decimal(portfolio.invested_amount) - cost_basis))
    
                    realized_trade_pnl = net_revenue - cost_basis
                    realized_pnl = round_cur(realized_trade_pnl)
                    portfolio.realized_pnl = round_cur(to_decimal(portfolio.realized_pnl) + realized_trade_pnl)
    
                    pos.quantity -= quantity
                    if pos.quantity == 0:
                        pos.unrealized_pnl = 0.0
                    else:
                        pos.current_price = fill_price
                        pos.unrealized_pnl = round_cur((to_decimal(fill_price) - to_decimal(pos.average_buy_price)) * to_decimal(pos.quantity))
    
                order.status = "FILLED"
                order.filled_quantity = quantity
                order.average_price = fill_price
                order.charges = charges
    
                trade = Trade(
                    user_id=order_user_id,
                    order_id=order.id,
                    symbol=sym_clean,
                    side=side,
                    quantity=quantity,
                    price=fill_price,
                    charges=charges,
                    realized_pnl=realized_pnl
                )
                db.add(trade)
    
                audit = AuditLog(
                    user_id=order_user_id,
                    action=f"SIMULATED_PENDING_FILLED_{side}_{order_type}",
                    details={
                        "order_id": order.id,
                        "symbol": sym_clean,
                        "quantity": quantity,
                        "fill_price": fill_price,
                        "charges": charges,
                        "realized_pnl": realized_pnl,
                        "tick_source": source,
                        "tick_timestamp": timestamp or datetime.now(timezone.utc).isoformat()
                    }
                )
                db.add(audit)
                db.commit()
                db.refresh(order)
                filled_orders.append(order)
                logger.info(f"[PAPER TRADING] Pending order {order.id} triggered via {source} and FILLED @ ₹{fill_price:.2f}")

            except Exception as e:
                db.rollback()
                logger.error(f"[PAPER TRADING] Error executing pending order {o_candidate.id}, transaction rolled back: {e}")
                continue

        return filled_orders

    @classmethod
    def get_portfolio_summary(cls, db: Session, user_id: str) -> PortfolioResponse:
        portfolio = cls.get_or_create_portfolio(db, user_id)
        positions = db.query(Position).filter(
            Position.user_id == user_id,
            Position.quantity > 0
        ).all()

        pos_responses: List[PositionResponse] = []
        total_unrealized = Decimal(0)
        current_invested_val = Decimal(0)

        for p in positions:
            d_qty = to_decimal(p.quantity)
            d_curr = to_decimal(p.current_price)
            pos_val = d_qty * d_curr
            current_invested_val += pos_val
            total_unrealized += to_decimal(p.unrealized_pnl)
            pos_responses.append(PositionResponse.model_validate(p))

        portfolio.unrealized_pnl = round_cur(total_unrealized)
        total_equity = round_cur(to_decimal(portfolio.available_cash) + current_invested_val)
        net_pnl = round_cur(to_decimal(portfolio.realized_pnl) + to_decimal(portfolio.unrealized_pnl))

        return PortfolioResponse(
            initial_capital=portfolio.initial_capital,
            available_cash=round_cur(to_decimal(portfolio.available_cash)),
            invested_amount=round_cur(current_invested_val),
            total_equity=total_equity,
            realized_pnl=round_cur(to_decimal(portfolio.realized_pnl)),
            unrealized_pnl=round_cur(to_decimal(portfolio.unrealized_pnl)),
            net_pnl=net_pnl,
            positions=pos_responses
        )
