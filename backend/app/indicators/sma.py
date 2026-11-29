from typing import List, Optional

def calculate_sma(prices: List[float], period: int = 14) -> List[Optional[float]]:
    """
    Computes Simple Moving Average (SMA).
    Returns list of same length as prices, with None for warmup periods.
    """
    if period <= 0:
        raise ValueError("SMA period must be greater than 0")
    
    n = len(prices)
    result: List[Optional[float]] = [None] * n
    if n < period:
        return result
    
    # Running sum optimization
    current_sum = sum(prices[:period])
    result[period - 1] = round(current_sum / period, 4)
    
    for i in range(period, n):
        current_sum += prices[i] - prices[i - period]
        result[i] = round(current_sum / period, 4)
        
    return result
