from typing import List, Optional, Dict
from backend.app.indicators.ema import calculate_ema

def calculate_macd(
    prices: List[float],
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9
) -> Dict[str, List[Optional[float]]]:
    """
    Computes Moving Average Convergence Divergence (MACD).
    Returns dict with 'macd_line', 'signal_line', 'histogram'.
    """
    n = len(prices)
    fast_ema = calculate_ema(prices, fast_period)
    slow_ema = calculate_ema(prices, slow_period)
    
    macd_line: List[Optional[float]] = [None] * n
    for i in range(n):
        if fast_ema[i] is not None and slow_ema[i] is not None:
            macd_line[i] = round(fast_ema[i] - slow_ema[i], 4)
            
    # Calculate signal line as EMA of macd_line
    # Extract defined values for signal EMA
    first_valid_idx = next((i for i, v in enumerate(macd_line) if v is not None), -1)
    signal_line: List[Optional[float]] = [None] * n
    histogram: List[Optional[float]] = [None] * n
    
    if first_valid_idx != -1 and (n - first_valid_idx) >= signal_period:
        valid_macd = [macd_line[i] for i in range(first_valid_idx, n)]
        valid_signal = calculate_ema(valid_macd, signal_period)
        for j, val in enumerate(valid_signal):
            idx = first_valid_idx + j
            signal_line[idx] = val
            if val is not None and macd_line[idx] is not None:
                histogram[idx] = round(macd_line[idx] - val, 4)
                
    return {
        "macd_line": macd_line,
        "signal_line": signal_line,
        "histogram": histogram
    }
