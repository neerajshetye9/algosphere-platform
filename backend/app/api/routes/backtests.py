import asyncio
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import BacktestJob, BacktestResult, BacktestTrade, Strategy, User
from backend.app.schemas.schemas import (
    BacktestRequest, BacktestResultResponse, BacktestTradeSchema,
    StrategyCreate, ConditionGroup
)
from backend.app.backtesting.engine import BacktestEngine
from backend.app.dependencies import get_current_user
from backend.app.market_data.historical_dataset.service import historical_dataset_service
from backend.app.market_data.upstox_service import upstox_service

router = APIRouter(prefix="/backtests", tags=["Backtesting"])
# Bound concurrent CPU-heavy backtests to isolate live-feed & API responsiveness
_BACKTEST_CONCURRENCY_SEMAPHORE = asyncio.Semaphore(4)

@router.post("/run", response_model=BacktestResultResponse)
async def run_backtest(
    request: BacktestRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    strategy_config: StrategyCreate

    if request.strategy_id:
        strat_model = db.query(Strategy).filter(
            Strategy.id == request.strategy_id,
            Strategy.user_id == current_user.id
        ).first()
        if not strat_model:
            raise HTTPException(status_code=404, detail="Strategy not found")
        strategy_config = StrategyCreate(
            name=strat_model.name,
            description=strat_model.description,
            instrument=strat_model.instrument,
            exchange=strat_model.exchange,
            timeframe=strat_model.timeframe,
            entry_conditions=ConditionGroup(**strat_model.entry_conditions),
            exit_conditions=ConditionGroup(**strat_model.exit_conditions),
            stop_loss_pct=strat_model.stop_loss_pct,
            target_pct=strat_model.target_pct,
            position_size=strat_model.position_size
        )
    elif request.strategy_config:
        strategy_config = request.strategy_config
    else:
        raise HTTPException(
            status_code=400,
            detail="Either strategy_id or strategy_config must be provided"
        )

    # Record Backtest Job
    job = BacktestJob(
        user_id=current_user.id,
        strategy_id=request.strategy_id,
        symbol=request.symbol,
        timeframe=request.timeframe,
        start_date=request.start_date,
        end_date=request.end_date,
        initial_capital=request.initial_capital,
        slippage_pct=request.slippage_pct,
        brokerage_per_trade=request.brokerage_per_trade,
        status="RUNNING"
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    try:
        prefetched_candles = None
        use_upstox = "|" in request.symbol or (
            upstox_service.is_configured()
            and upstox_service.is_user_authorized_for_upstox_distribution(current_user)
            and not (historical_dataset_service.is_configured() and request.symbol.upper() in ("NIFTY", "NIFTY50"))
        )
        if use_upstox:
            try:
                prefetched_candles, _ = await upstox_service.get_candles(
                    request.symbol,
                    timeframe=request.timeframe,
                    start_date=request.start_date,
                    end_date=request.end_date,
                    limit=50000,
                )
            except Exception:
                if "|" in request.symbol:
                    raise
                prefetched_candles = None

        # Execute compute-heavy backtest off the event loop under bounded concurrency
        async with _BACKTEST_CONCURRENCY_SEMAPHORE:
            result = await asyncio.to_thread(
                BacktestEngine.run, request, strategy_config, candles=prefetched_candles
            )

        # Save result record
        job.status = "COMPLETED"
        bt_res = BacktestResult(
            job_id=job.id,
            total_return_pct=result.total_return_pct,
            net_pnl=result.net_pnl,
            win_rate_pct=result.win_rate_pct,
            total_trades=result.total_trades,
            winning_trades=result.winning_trades,
            losing_trades=result.losing_trades,
            max_drawdown_pct=result.max_drawdown_pct,
            profit_factor=result.profit_factor,
            sharpe_ratio=result.sharpe_ratio,
            equity_curve=[p.model_dump() for p in result.equity_curve]
        )
        db.add(bt_res)

        # Save trade records
        for t in result.trades:
            trade_rec = BacktestTrade(
                job_id=job.id,
                symbol=t.symbol,
                side=t.side,
                entry_time=t.entry_time,
                entry_price=t.entry_price,
                exit_time=t.exit_time,
                exit_price=t.exit_price,
                quantity=t.quantity,
                pnl=t.pnl,
                charges=t.charges,
                exit_reason=t.exit_reason
            )
            db.add(trade_rec)

        db.commit()
        result.job_id = job.id
        return result

    except Exception as e:
        job.status = "FAILED"
        job.error_message = str(e)
        db.commit()
        raise HTTPException(status_code=400, detail=f"Backtest execution error: {str(e)}")

@router.get("", response_model=List[dict])
def list_backtests(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    jobs = db.query(BacktestJob).filter(BacktestJob.user_id == current_user.id).order_by(BacktestJob.created_at.desc()).all()
    out = []
    for j in jobs:
        res = j.result
        out.append({
            "job_id": j.id,
            "symbol": j.symbol,
            "timeframe": j.timeframe,
            "start_date": j.start_date,
            "end_date": j.end_date,
            "status": j.status,
            "created_at": j.created_at,
            "total_return_pct": res.total_return_pct if res else None,
            "net_pnl": res.net_pnl if res else None,
            "win_rate_pct": res.win_rate_pct if res else None,
            "total_trades": res.total_trades if res else None
        })
    return out

@router.get("/{job_id}", response_model=BacktestResultResponse)
def get_backtest_result(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    job = db.query(BacktestJob).filter(
        BacktestJob.id == job_id,
        BacktestJob.user_id == current_user.id
    ).first()
    if not job or not job.result:
        raise HTTPException(status_code=404, detail="Backtest result not found")

    res = job.result
    trades = [BacktestTradeSchema.model_validate(t) for t in job.trades]
    equity_curve = res.equity_curve or []

    return BacktestResultResponse(
        id=res.id,
        job_id=job.id,
        total_return_pct=res.total_return_pct,
        net_pnl=res.net_pnl,
        win_rate_pct=res.win_rate_pct,
        total_trades=res.total_trades,
        winning_trades=res.winning_trades,
        losing_trades=res.losing_trades,
        max_drawdown_pct=res.max_drawdown_pct,
        profit_factor=res.profit_factor,
        sharpe_ratio=res.sharpe_ratio,
        equity_curve=equity_curve,
        trades=trades
    )
