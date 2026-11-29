import uuid
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from backend.app.models.entities import (
    Order, Trade, VirtualPortfolio, Position, AuditLog, Instrument
)
from backend.app.schemas.schemas import OrderCreate, OrderResponse, PortfolioResponse, PositionResponse
from backend.app.core.exceptions import (
    InsufficientFundsException, InvalidOrderException, EntityNotFoundException
)
from backend.app.backtesting.costs import CostModel
from backend.app.core.logging import logger

class PaperTradingEngine:
    @staticmethod
    def get_or_create_portfolio(db: Session, user_id: str, default_capital: float = 1000000.0) -> VirtualPortfolio:
        portfolio = db.query(VirtualPortfolio).filter(VirtualPortfolio.user_id == user_id).first()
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
    def execute_simulated_order(
        cls,
        db: Session,
        user_id: str,
        order_in: OrderCreate,
        current_market_price: float
    ) -> Order:
        """
        Executes a simulated paper-trading order with isolated virtual capital.
        Strictly forbids real broker order placement.
        """
        portfolio = cls.get_or_create_portfolio(db, user_id)
        cost_model = CostModel(slippage_pct=0.05, brokerage_per_trade=20.0)

        # Idempotency safeguard
        if order_in.idempotency_key:
            existing = db.query(Order).filter(
                Order.user_id == user_id,
                Order.idempotency_key == order_in.idempotency_key
            ).first()
            if existing:
                logger.info(f"Idempotent order duplicate detected: {order_in.idempotency_key}")
                return existing

        fill_price = cost_model.calculate_execution_price(current_market_price, order_in.side)
        charges = cost_model.calculate_charges(order_in.quantity, fill_price)
        total_order_cost = (fill_price * order_in.quantity) + charges

        # Position tracking
        pos = db.query(Position).filter(
            Position.user_id == user_id,
            Position.symbol == order_in.symbol
        ).first()

        if order_in.side == "BUY":
            if portfolio.available_cash < total_order_cost:
                raise InsufficientFundsException(
                    required=total_order_cost,
                    available=portfolio.available_cash
                )

            # Deduct virtual funds
            portfolio.available_cash -= total_order_cost
            portfolio.invested_amount += (fill_price * order_in.quantity)

            if not pos:
                pos = Position(
                    user_id=user_id,
                    symbol=order_in.symbol,
                    quantity=order_in.quantity,
                    average_buy_price=fill_price,
                    current_price=fill_price,
                    unrealized_pnl=0.0
                )
                db.add(pos)
            else:
                total_qty = pos.quantity + order_in.quantity
                avg_price = ((pos.quantity * pos.average_buy_price) + (order_in.quantity * fill_price)) / total_qty
                pos.quantity = total_qty
                pos.average_buy_price = round(avg_price, 2)
                pos.current_price = fill_price
                pos.unrealized_pnl = round((fill_price - avg_price) * total_qty, 2)

            realized_trade_pnl = 0.0

        else:  # SELL
            if not pos or pos.quantity < order_in.quantity:
                current_qty = pos.quantity if pos else 0
                raise InvalidOrderException(
                    f"Insufficient position to sell {order_in.quantity} shares of {order_in.symbol}. Current holding: {current_qty}"
                )

            revenue = (fill_price * order_in.quantity) - charges
            portfolio.available_cash += revenue
            cost_basis = pos.average_buy_price * order_in.quantity
            portfolio.invested_amount = max(0.0, portfolio.invested_amount - cost_basis)

            # Realized P&L
            realized_trade_pnl = round(((fill_price - pos.average_buy_price) * order_in.quantity) - charges, 2)
            portfolio.realized_pnl += realized_trade_pnl

            pos.quantity -= order_in.quantity
            if pos.quantity == 0:
                pos.unrealized_pnl = 0.0
            else:
                pos.current_price = fill_price
                pos.unrealized_pnl = round((fill_price - pos.average_buy_price) * pos.quantity, 2)

        # Create Order record
        order = Order(
            user_id=user_id,
            symbol=order_in.symbol,
            side=order_in.side,
            order_type=order_in.order_type,
            quantity=order_in.quantity,
            limit_price=order_in.limit_price,
            stop_price=order_in.stop_price,
            status="FILLED",
            filled_quantity=order_in.quantity,
            average_price=fill_price,
            charges=charges,
            idempotency_key=order_in.idempotency_key
        )
        db.add(order)
        db.flush()

        # Create Trade record
        trade = Trade(
            user_id=user_id,
            order_id=order.id,
            symbol=order_in.symbol,
            side=order_in.side,
            quantity=order_in.quantity,
            price=fill_price,
            charges=charges,
            realized_pnl=realized_trade_pnl
        )
        db.add(trade)

        # Audit log entry
        audit = AuditLog(
            user_id=user_id,
            action=f"SIMULATED_ORDER_{order_in.side}",
            details={
                "order_id": order.id,
                "symbol": order_in.symbol,
                "quantity": order_in.quantity,
                "fill_price": fill_price,
                "charges": charges,
                "realized_pnl": realized_trade_pnl
            }
        )
        db.add(audit)
        db.commit()
        db.refresh(order)

        logger.info(
            f"[PAPER TRADING] {user_id} executed {order_in.side} {order_in.quantity} {order_in.symbol} "
            f"@ ₹{fill_price:.2f} (Charges: ₹{charges:.2f})"
        )
        return order

    @classmethod
    def get_portfolio_summary(cls, db: Session, user_id: str) -> PortfolioResponse:
        portfolio = cls.get_or_create_portfolio(db, user_id)
        positions = db.query(Position).filter(
            Position.user_id == user_id,
            Position.quantity > 0
        ).all()

        pos_responses: List[PositionResponse] = []
        total_unrealized = 0.0
        current_invested_val = 0.0

        for p in positions:
            pos_val = p.quantity * p.current_price
            current_invested_val += pos_val
            total_unrealized += p.unrealized_pnl
            pos_responses.append(PositionResponse.model_validate(p))

        portfolio.unrealized_pnl = round(total_unrealized, 2)
        total_equity = round(portfolio.available_cash + current_invested_val, 2)
        net_pnl = round(portfolio.realized_pnl + portfolio.unrealized_pnl, 2)

        return PortfolioResponse(
            initial_capital=portfolio.initial_capital,
            available_cash=round(portfolio.available_cash, 2),
            invested_amount=round(current_invested_val, 2),
            total_equity=total_equity,
            realized_pnl=round(portfolio.realized_pnl, 2),
            unrealized_pnl=round(portfolio.unrealized_pnl, 2),
            net_pnl=net_pnl,
            positions=pos_responses
        )
