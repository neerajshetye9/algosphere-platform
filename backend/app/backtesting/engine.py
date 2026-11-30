import uuid
from typing import List, Optional, Dict, Any
from backend.app.schemas.schemas import (
    BacktestRequest, BacktestResultResponse, BacktestTradeSchema,
    StrategyCreate, Candle
)
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.strategy_engine.evaluator import StrategyEvaluator
from backend.app.backtesting.costs import CostModel
from backend.app.backtesting.metrics import MetricsCalculator
from backend.app.core.logging import logger

class BacktestEngine:
    @classmethod
    def run(
        cls,
        request: BacktestRequest,
        strategy: StrategyCreate,
        candles: Optional[List[Candle]] = None
    ) -> BacktestResultResponse:
        """
        Executes a historical backtest with zero look-ahead bias:
        Signals generated at close of candle[i] are filled at open of candle[i+1].
        """
        if candles is None:
            candles = ParquetDataReader.load_candles(
                symbol=request.symbol,
                start_date=request.start_date,
                end_date=request.end_date,
                timeframe=request.timeframe
            )

        if len(candles) < 30:
            raise ValueError(f"Insufficient historical candle data for {request.symbol} in date range")

        cost_model = CostModel(request.slippage_pct, request.brokerage_per_trade)
        evaluator = StrategyEvaluator(strategy, candles)

        cash = request.initial_capital
        position_qty = 0
        entry_price = 0.0
        entry_time = ""
        entry_charges = 0.0

        executed_trades: List[BacktestTradeSchema] = []
        equity_series: List[Dict[str, Any]] = []

        pending_signal: Optional[str] = None  # "ENTER" or "EXIT"
        pending_exit_reason: str = "SIGNAL"

        for i in range(len(candles)):
            current_candle = candles[i]

            # 1. Execute any pending signal from previous candle at current candle's OPEN
            if pending_signal == "ENTER" and position_qty == 0:
                fill_price = cost_model.calculate_execution_price(current_candle.open, "BUY")
                order_qty = strategy.position_size
                required_capital = fill_price * order_qty
                charges = cost_model.calculate_charges(order_qty, fill_price)

                if cash >= (required_capital + charges):
                    cash -= (required_capital + charges)
                    position_qty = order_qty
                    entry_price = fill_price
                    entry_time = current_candle.timestamp
                    entry_charges = charges
                else:
                    logger.warning(
                        f"Backtest entry skipped for {request.symbol} at {current_candle.timestamp}: "
                        f"Insufficient cash (available: {cash:.2f}, required: {required_capital + charges:.2f} for qty {order_qty} @ {fill_price:.2f})"
                    )
                pending_signal = None

            elif pending_signal == "EXIT" and position_qty > 0:
                fill_price = cost_model.calculate_execution_price(current_candle.open, "SELL")
                charges = cost_model.calculate_charges(position_qty, fill_price)
                revenue = (position_qty * fill_price) - charges
                cash += revenue

                gross_pnl = (fill_price - entry_price) * position_qty
                net_pnl = gross_pnl - entry_charges - charges

                executed_trades.append(
                    BacktestTradeSchema(
                        symbol=request.symbol,
                        side="BUY",
                        entry_time=entry_time,
                        entry_price=entry_price,
                        exit_time=current_candle.timestamp,
                        exit_price=fill_price,
                        quantity=position_qty,
                        pnl=round(net_pnl, 2),
                        charges=round(entry_charges + charges, 2),
                        exit_reason=pending_exit_reason
                    )
                )

                position_qty = 0
                entry_price = 0.0
                pending_signal = None

            # 2. Check Intraday Stop-Loss or Target during current candle
            if position_qty > 0:
                sl_price = entry_price * (1.0 - (strategy.stop_loss_pct / 100.0))
                target_price = entry_price * (1.0 + (strategy.target_pct / 100.0))

                sl_hit = current_candle.low <= sl_price
                target_hit = current_candle.high >= target_price

                # If both SL and Target are within candle range (collision), prioritize Stop Loss
                if sl_hit and target_hit:
                    # Intraday collision: Conservative worst-case execution executes Stop Loss
                    fill_basis = current_candle.open if current_candle.open <= sl_price else sl_price
                    exit_p = cost_model.calculate_execution_price(fill_basis, "SELL")
                    charges = cost_model.calculate_charges(position_qty, exit_p)
                    cash += (position_qty * exit_p) - charges
                    net_pnl = ((exit_p - entry_price) * position_qty) - entry_charges - charges

                    executed_trades.append(
                        BacktestTradeSchema(
                            symbol=request.symbol,
                            side="BUY",
                            entry_time=entry_time,
                            entry_price=entry_price,
                            exit_time=current_candle.timestamp,
                            exit_price=exit_p,
                            quantity=position_qty,
                            pnl=round(net_pnl, 2),
                            charges=round(entry_charges + charges, 2),
                            exit_reason="STOP_LOSS"
                        )
                    )
                    position_qty = 0
                    entry_price = 0.0

                elif sl_hit:
                    # Intraday Stop Loss hit with gap-through handling
                    fill_basis = current_candle.open if current_candle.open <= sl_price else sl_price
                    exit_p = cost_model.calculate_execution_price(fill_basis, "SELL")
                    charges = cost_model.calculate_charges(position_qty, exit_p)
                    cash += (position_qty * exit_p) - charges
                    net_pnl = ((exit_p - entry_price) * position_qty) - entry_charges - charges

                    executed_trades.append(
                        BacktestTradeSchema(
                            symbol=request.symbol,
                            side="BUY",
                            entry_time=entry_time,
                            entry_price=entry_price,
                            exit_time=current_candle.timestamp,
                            exit_price=exit_p,
                            quantity=position_qty,
                            pnl=round(net_pnl, 2),
                            charges=round(entry_charges + charges, 2),
                            exit_reason="STOP_LOSS"
                        )
                    )
                    position_qty = 0
                    entry_price = 0.0

                elif target_hit:
                    # Intraday Target hit with gap-through handling
                    fill_basis = current_candle.open if current_candle.open >= target_price else target_price
                    exit_p = cost_model.calculate_execution_price(fill_basis, "SELL")
                    charges = cost_model.calculate_charges(position_qty, exit_p)
                    cash += (position_qty * exit_p) - charges
                    net_pnl = ((exit_p - entry_price) * position_qty) - entry_charges - charges

                    executed_trades.append(
                        BacktestTradeSchema(
                            symbol=request.symbol,
                            side="BUY",
                            entry_time=entry_time,
                            entry_price=entry_price,
                            exit_time=current_candle.timestamp,
                            exit_price=exit_p,
                            quantity=position_qty,
                            pnl=round(net_pnl, 2),
                            charges=round(entry_charges + charges, 2),
                            exit_reason="TARGET"
                        )
                    )
                    position_qty = 0
                    entry_price = 0.0

            # 3. Evaluate closing signals for next candle
            if position_qty == 0 and pending_signal is None:
                if evaluator.should_enter(i):
                    pending_signal = "ENTER"
            elif position_qty > 0 and pending_signal is None:
                if evaluator.should_exit(i, entry_price):
                    pending_signal = "EXIT"
                    pending_exit_reason = "SIGNAL"

            # 4. Mark-to-market equity recording at candle close
            current_equity = cash + (position_qty * current_candle.close)
            equity_series.append({
                "timestamp": current_candle.timestamp,
                "equity": round(current_equity, 2)
            })

        # 5. Liquidate any remaining open position at end of backtest period
        if position_qty > 0:
            last_candle = candles[-1]
            exit_p = cost_model.calculate_execution_price(last_candle.close, "SELL")
            charges = cost_model.calculate_charges(position_qty, exit_p)
            cash += (position_qty * exit_p) - charges
            net_pnl = ((exit_p - entry_price) * position_qty) - entry_charges - charges

            executed_trades.append(
                BacktestTradeSchema(
                    symbol=request.symbol,
                    side="BUY",
                    entry_time=entry_time,
                    entry_price=entry_price,
                    exit_time=last_candle.timestamp,
                    exit_price=exit_p,
                    quantity=position_qty,
                    pnl=round(net_pnl, 2),
                    charges=round(entry_charges + charges, 2),
                    exit_reason="END_OF_SESSION"
                )
            )
            position_qty = 0
            # Reconcile final equity point with liquidation net cash
            if equity_series:
                equity_series[-1]["equity"] = round(cash, 2)

        # 6. Compute metrics
        metrics = MetricsCalculator.compute(
            request.initial_capital,
            executed_trades,
            equity_series,
            timeframe=request.timeframe
        )

        job_id = str(uuid.uuid4())
        return BacktestResultResponse(
            id=str(uuid.uuid4()),
            job_id=job_id,
            total_return_pct=metrics["total_return_pct"],
            net_pnl=metrics["net_pnl"],
            win_rate_pct=metrics["win_rate_pct"],
            total_trades=metrics["total_trades"],
            winning_trades=metrics["winning_trades"],
            losing_trades=metrics["losing_trades"],
            max_drawdown_pct=metrics["max_drawdown_pct"],
            profit_factor=metrics["profit_factor"],
            sharpe_ratio=metrics["sharpe_ratio"],
            equity_curve=metrics["equity_curve"],
            trades=executed_trades
        )
