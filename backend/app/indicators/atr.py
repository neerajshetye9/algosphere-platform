from typing import List, Optional

def calculate_atr(
    highs: List[float],
    lows: List[float],
    closes: List[float],
    period: int = 14
) -> List[Optional[float]]:
    """
    Computes Average True Range (ATR) using Wilder's smoothing.
    TR = max(High - Low, abs(High - Previous Close), abs(Low - Previous Close))
    """
    n = len(closes)
    result: List[Optional[float]] = [None] * n
    if n <= period:
        return result
        
    true_ranges: List[float] = [highs[0] - lows[0]]
    for i in range(1, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1])
        )
        true_ranges.append(tr)
        
    current_atr = sum(true_ranges[:period]) / period
    result[period - 1] = round(current_atr, 4)
    
    for i in range(period, n):
        current_atr = (current_atr * (period - 1) + true_ranges[i]) / period
        result[i] = round(current_atr, 4)
        
    return result
