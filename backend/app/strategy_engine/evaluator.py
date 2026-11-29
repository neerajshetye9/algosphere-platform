from typing import List, Dict, Any, Optional
from backend.app.schemas.schemas import StrategyCreate, Candle
from backend.app.strategy_engine.conditions import ConditionEvaluator

class StrategyEvaluator:
    def __init__(self, strategy: StrategyCreate, candles: List[Candle]):
        self.strategy = strategy
        self.candles = candles
        self.cache: Dict[str, Any] = {}

    def should_enter(self, idx: int) -> bool:
        return ConditionEvaluator.evaluate_group(
            self.strategy.entry_conditions,
            self.candles,
            idx,
            self.cache
        )

    def should_exit(self, idx: int, entry_price: Optional[float] = None) -> bool:
        # Check rule-based exit conditions
        rule_exit = ConditionEvaluator.evaluate_group(
            self.strategy.exit_conditions,
            self.candles,
            idx,
            self.cache
        )
        if rule_exit:
            return True

        # Check Stop Loss & Target if entry price is provided
        if entry_price and entry_price > 0:
            current_close = self.candles[idx].close
            pct_change = ((current_close - entry_price) / entry_price) * 100.0

            # Stop loss hit
            if pct_change <= -self.strategy.stop_loss_pct:
                return True
            # Target reached
            if pct_change >= self.strategy.target_pct:
                return True

        return False
