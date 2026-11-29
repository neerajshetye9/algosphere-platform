from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import Strategy, User
from backend.app.schemas.schemas import StrategyCreate, StrategyResponse
from backend.app.dependencies import get_current_user

router = APIRouter(prefix="/strategies", tags=["Strategies"])

@router.get("", response_model=List[StrategyResponse])
def list_strategies(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    strategies = db.query(Strategy).filter(Strategy.user_id == current_user.id).all()
    # Provide a starter strategy if user has none
    if not strategies:
        sample_strat = Strategy(
            user_id=current_user.id,
            name="EMA 9/21 Crossover with RSI",
            description="Bullish trend following strategy on 5m timeframe",
            instrument="NIFTY50",
            exchange="NSE",
            timeframe="5m",
            entry_conditions={
                "logic": "AND",
                "conditions": [
                    {
                        "indicator": "EMA",
                        "params": {"period": 9},
                        "operator": "CROSSES_ABOVE",
                        "compare_to": "INDICATOR",
                        "compare_indicator": "EMA",
                        "compare_params": {"period": 21}
                    },
                    {
                        "indicator": "RSI",
                        "params": {"period": 14},
                        "operator": "GREATER_THAN",
                        "compare_to": "VALUE",
                        "compare_value": 50.0
                    }
                ]
            },
            exit_conditions={
                "logic": "OR",
                "conditions": [
                    {
                        "indicator": "EMA",
                        "params": {"period": 9},
                        "operator": "CROSSES_BELOW",
                        "compare_to": "INDICATOR",
                        "compare_indicator": "EMA",
                        "compare_params": {"period": 21}
                    }
                ]
            },
            stop_loss_pct=1.5,
            target_pct=3.0,
            position_size=25,
            is_active=True
        )
        db.add(sample_strat)
        db.commit()
        db.refresh(sample_strat)
        strategies = [sample_strat]

    return [StrategyResponse.model_validate(s) for s in strategies]

@router.post("", response_model=StrategyResponse)
def create_strategy(
    strat_in: StrategyCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    strat = Strategy(
        user_id=current_user.id,
        name=strat_in.name,
        description=strat_in.description,
        instrument=strat_in.instrument,
        exchange=strat_in.exchange,
        timeframe=strat_in.timeframe,
        entry_conditions=strat_in.entry_conditions.model_dump(),
        exit_conditions=strat_in.exit_conditions.model_dump(),
        stop_loss_pct=strat_in.stop_loss_pct,
        target_pct=strat_in.target_pct,
        position_size=strat_in.position_size,
        is_active=True
    )
    db.add(strat)
    db.commit()
    db.refresh(strat)
    return StrategyResponse.model_validate(strat)

@router.get("/{strategy_id}", response_model=StrategyResponse)
def get_strategy(
    strategy_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    strat = db.query(Strategy).filter(
        Strategy.id == strategy_id,
        Strategy.user_id == current_user.id
    ).first()
    if not strat:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return StrategyResponse.model_validate(strat)

@router.put("/{strategy_id}", response_model=StrategyResponse)
def update_strategy(
    strategy_id: str,
    strat_in: StrategyCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    strat = db.query(Strategy).filter(
        Strategy.id == strategy_id,
        Strategy.user_id == current_user.id
    ).first()
    if not strat:
        raise HTTPException(status_code=404, detail="Strategy not found")

    strat.name = strat_in.name
    strat.description = strat_in.description
    strat.instrument = strat_in.instrument
    strat.exchange = strat_in.exchange
    strat.timeframe = strat_in.timeframe
    strat.entry_conditions = strat_in.entry_conditions.model_dump()
    strat.exit_conditions = strat_in.exit_conditions.model_dump()
    strat.stop_loss_pct = strat_in.stop_loss_pct
    strat.target_pct = strat_in.target_pct
    strat.position_size = strat_in.position_size

    db.commit()
    db.refresh(strat)
    return StrategyResponse.model_validate(strat)

@router.delete("/{strategy_id}")
def delete_strategy(
    strategy_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    strat = db.query(Strategy).filter(
        Strategy.id == strategy_id,
        Strategy.user_id == current_user.id
    ).first()
    if not strat:
        raise HTTPException(status_code=404, detail="Strategy not found")
    db.delete(strat)
    db.commit()
    return {"status": "success", "message": "Strategy deleted"}
