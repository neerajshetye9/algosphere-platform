from typing import List, Optional

def calculate_rsi(prices: List[float], period: int = 14) -> List[Optional[float]]:
    """
    Computes Relative Strength Index (RSI) using Wilder's smoothing method.
    Output bounded between 0 and 100.
    """
    if period <= 0:
        raise ValueError("RSI period must be greater than 0")
        
    n = len(prices)
    result: List[Optional[float]] = [None] * n
    if n <= period:
        return result
    
    gains: List[float] = []
    losses: List[float] = []
    for i in range(1, n):
        diff = prices[i] - prices[i - 1]
        gains.append(max(0.0, diff))
        losses.append(max(0.0, -diff))
        
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    
    if avg_loss == 0:
        result[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        result[period] = round(100.0 - (100.0 / (1.0 + rs)), 2)
        
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        idx = i + 1
        if avg_loss == 0:
            result[idx] = 100.0
        else:
            rs = avg_gain / avg_loss
            result[idx] = round(100.0 - (100.0 / (1.0 + rs)), 2)
            
    return result
