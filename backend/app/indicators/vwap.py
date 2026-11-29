from typing import List, Optional

def calculate_vwap(
    highs: List[float],
    lows: List[float],
    closes: List[float],
    volumes: List[float],
    timestamps: Optional[List[str]] = None,
    session_reset: bool = True
) -> List[Optional[float]]:
    """
    Computes Volume Weighted Average Price (VWAP).
    VWAP = Cumulative(Typical Price * Volume) / Cumulative(Volume)
    Typical Price = (High + Low + Close) / 3

    When session_reset=True and timestamps are provided, VWAP resets
    at the start of each daily trading session.
    """
    n = len(closes)
    result: List[Optional[float]] = [None] * n
    if n == 0 or len(volumes) != n:
        return result
        
    cum_pv = 0.0
    cum_vol = 0.0
    current_session_date: Optional[str] = None
    
    for i in range(n):
        if session_reset and timestamps and i < len(timestamps):
            candle_date = timestamps[i].split(" ")[0] if " " in timestamps[i] else timestamps[i].split("T")[0]
            if current_session_date is not None and candle_date != current_session_date:
                # Reset cumulative values at start of new trading session
                cum_pv = 0.0
                cum_vol = 0.0
            current_session_date = candle_date

        typical_price = (highs[i] + lows[i] + closes[i]) / 3.0
        vol = max(0.0, volumes[i])
        cum_pv += typical_price * vol
        cum_vol += vol
        
        if cum_vol > 0:
            result[i] = round(cum_pv / cum_vol, 4)
        else:
            result[i] = round(typical_price, 4)
            
    return result
