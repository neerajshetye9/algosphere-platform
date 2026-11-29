from typing import List, Optional

def calculate_ema(prices: List[float], period: int = 20) -> List[Optional[float]]:
    """
    Computes Exponential Moving Average (EMA).
    Warmup begins with SMA of first 'period' values, followed by standard multiplier:
    multiplier = 2 / (period + 1)
    """
    if period <= 0:
        raise ValueError("EMA period must be greater than 0")
        
    n = len(prices)
    result: List[Optional[float]] = [None] * n
    if n < period:
        return result
    
    # Initialize first EMA value as SMA
    initial_sma = sum(prices[:period]) / period
    result[period - 1] = round(initial_sma, 4)
    multiplier = 2.0 / (period + 1)
    
    current_ema = initial_sma
    for i in range(period, n):
        current_ema = (prices[i] - current_ema) * multiplier + current_ema
        result[i] = round(current_ema, 4)
        
    return result
