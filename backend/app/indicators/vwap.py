from typing import List, Optional

def calculate_vwap(
    highs: List[float],
    lows: List[float],
    closes: List[float],
    volumes: List[float]
) -> List[Optional[float]]:
    """
    Computes Volume Weighted Average Price (VWAP).
    VWAP = Cumulative(Typical Price * Volume) / Cumulative(Volume)
    Typical Price = (High + Low + Close) / 3
    """
    n = len(closes)
    result: List[Optional[float]] = [None] * n
    if n == 0 or len(volumes) != n:
        return result
        
    cum_pv = 0.0
    cum_vol = 0.0
    
    for i in range(n):
        typical_price = (highs[i] + lows[i] + closes[i]) / 3.0
        vol = max(0.0, volumes[i])
        cum_pv += typical_price * vol
        cum_vol += vol
        
        if cum_vol > 0:
            result[i] = round(cum_pv / cum_vol, 4)
        else:
            result[i] = round(typical_price, 4)
            
    return result
