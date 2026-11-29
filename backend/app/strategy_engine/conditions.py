from typing import List, Dict, Any, Optional
from backend.app.schemas.schemas import IndicatorCondition, ConditionGroup, Candle
from backend.app.indicators.engine import IndicatorEngine


class ConditionEvaluator:
    @staticmethod
    def _get_series(condition: IndicatorCondition, candles: List[Candle]) -> List[Optional[float]]:
        return IndicatorEngine.compute(candles, condition.indicator, condition.params)

    @classmethod
    def evaluate_condition(
        cls,
        condition: IndicatorCondition,
        candles: List[Candle],
        idx: int,
        cached_series: Dict[str, Any] = None
    ) -> bool:
        """
        Evaluates an individual condition at bar index `idx` (strictly past/current data).
        Zero look-ahead bias guarantee.
        """
        if idx < 1:
            return False

        # Key for caching series
        key_main = f"{condition.indicator}_{str(condition.params)}"
        if cached_series is not None and key_main in cached_series:
            series_main = cached_series[key_main]
        else:
            series_main = cls._get_series(condition, candles)
            if cached_series is not None:
                cached_series[key_main] = series_main

        # Compare target
        if condition.compare_to == "INDICATOR":
            compare_ind = condition.compare_indicator or "PRICE"
            compare_params = condition.compare_params or {}
            key_cmp = f"{compare_ind}_{str(compare_params)}"
            if cached_series is not None and key_cmp in cached_series:
                series_cmp = cached_series[key_cmp]
            else:
                series_cmp = IndicatorEngine.compute(candles, compare_ind, compare_params)
                if cached_series is not None:
                    cached_series[key_cmp] = series_cmp
                    
            curr_target = series_cmp[idx]
            prev_target = series_cmp[idx - 1]
        else:
            curr_target = condition.compare_value
            prev_target = condition.compare_value

        curr_val = series_main[idx]
        prev_val = series_main[idx - 1]

        if curr_val is None or curr_target is None:
            return False

        op = condition.operator.upper()
        if op == "GREATER_THAN":
            return curr_val > curr_target
        elif op == "LESS_THAN":
            return curr_val < curr_target
        elif op == "EQUALS":
            return abs(curr_val - curr_target) < 1e-4
        elif op == "CROSSES_ABOVE":
            if prev_val is None or prev_target is None:
                return False
            return prev_val <= prev_target and curr_val > curr_target
        elif op == "CROSSES_BELOW":
            if prev_val is None or prev_target is None:
                return False
            return prev_val >= prev_target and curr_val < curr_target
        else:
            return False

    @classmethod
    def evaluate_group(
        cls,
        group: ConditionGroup,
        candles: List[Candle],
        idx: int,
        cached_series: Dict[str, Any] = None
    ) -> bool:
        if not group.conditions:
            return False

        results = [
            cls.evaluate_condition(cond, candles, idx, cached_series)
            for cond in group.conditions
        ]

        if group.logic.upper() == "OR":
            return any(results)
        return all(results)
