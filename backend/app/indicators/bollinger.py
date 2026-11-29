import math
from typing import List, Optional, Dict
from backend.app.indicators.sma import calculate_sma

def calculate_bollinger_bands(
    prices: List[float],
    period: int = 20,
    num_std: float = 2.0
) -> Dict[str, List[Optional[float]]]:
    """
    Computes Bollinger Bands:
    Middle Band = 20-period SMA
    Upper Band = Middle Band + (num_std * standard deviation)
    Lower Band = Middle Band - (num_std * standard deviation)
    """
    n = len(prices)
    middle = calculate_sma(prices, period)
    upper: List[Optional[float]] = [None] * n
    lower: List[Optional[float]] = [None] * n
    
    for i in range(period - 1, n):
        slice_window = prices[i - period + 1 : i + 1]
        mean = middle[i]
        variance = sum((x - mean) ** 2 for x in slice_window) / period
        std_dev = math.sqrt(variance)
        upper[i] = round(mean + (num_std * std_dev), 4)
        lower[i] = round(mean - (num_std * std_dev), 4)
        
    return {
        "middle": middle,
        "upper": upper,
        "lower": lower
    }
