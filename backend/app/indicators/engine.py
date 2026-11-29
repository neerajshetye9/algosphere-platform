from typing import List, Dict, Any, Optional
from backend.app.schemas.schemas import Candle
from backend.app.indicators.sma import calculate_sma
from backend.app.indicators.ema import calculate_ema
from backend.app.indicators.rsi import calculate_rsi
from backend.app.indicators.macd import calculate_macd
from backend.app.indicators.vwap import calculate_vwap
from backend.app.indicators.bollinger import calculate_bollinger_bands
from backend.app.indicators.atr import calculate_atr

class IndicatorEngine:
    @staticmethod
    def compute(candles: List[Candle], indicator_name: str, params: Dict[str, Any] = None) -> Any:
        params = params or {}
        closes = [c.close for c in candles]
        highs = [c.high for c in candles]
        lows = [c.low for c in candles]
        volumes = [c.volume for c in candles]

        name = indicator_name.upper()
        if name == "SMA":
            period = int(params.get("period", 14))
            return calculate_sma(closes, period)
        elif name == "EMA":
            period = int(params.get("period", 20))
            return calculate_ema(closes, period)
        elif name == "RSI":
            period = int(params.get("period", 14))
            return calculate_rsi(closes, period)
        elif name == "MACD":
            fast = int(params.get("fast_period", 12))
            slow = int(params.get("slow_period", 26))
            signal = int(params.get("signal_period", 9))
            return calculate_macd(closes, fast, slow, signal)
        elif name == "VWAP":
            return calculate_vwap(highs, lows, closes, volumes)
        elif name == "BOLLINGER" or name == "BB":
            period = int(params.get("period", 20))
            std = float(params.get("std", 2.0))
            return calculate_bollinger_bands(closes, period, std)
        elif name == "ATR":
            period = int(params.get("period", 14))
            return calculate_atr(highs, lows, closes, period)
        elif name == "PRICE" or name == "CLOSE":
            return closes
        else:
            raise ValueError(f"Unsupported indicator: {indicator_name}")
