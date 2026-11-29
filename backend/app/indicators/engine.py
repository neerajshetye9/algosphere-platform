from typing import List, Dict, Any, Optional, Union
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
    def compute(
        candles: List[Candle],
        indicator_name: str,
        params: Optional[Dict[str, Any]] = None
    ) -> List[Optional[float]]:
        """
        Unified indicator computation interface.
        Always returns a 1D series of List[Optional[float]] matching candle length,
        safely extracting sub-lines for multi-output indicators (MACD, Bollinger Bands).
        """
        params = params or {}
        closes = [c.close for c in candles]
        highs = [c.high for c in candles]
        lows = [c.low for c in candles]
        volumes = [c.volume for c in candles]
        timestamps = [c.timestamp for c in candles]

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

        elif name.startswith("MACD"):
            fast = int(params.get("fast_period", 12))
            slow = int(params.get("slow_period", 26))
            signal = int(params.get("signal_period", 9))
            res = calculate_macd(closes, fast, slow, signal)
            
            output_type = str(params.get("output", "")).lower()
            if name == "MACD_SIGNAL" or output_type in ["signal", "signal_line"]:
                return res["signal_line"]
            elif name == "MACD_HISTOGRAM" or output_type in ["histogram", "hist"]:
                return res["histogram"]
            return res["macd_line"]

        elif name == "VWAP":
            session_reset = bool(params.get("session_reset", True))
            return calculate_vwap(highs, lows, closes, volumes, timestamps=timestamps, session_reset=session_reset)

        elif name in ["BOLLINGER", "BB", "BOLLINGER_BANDS", "BOLLINGER_UPPER", "BOLLINGER_LOWER", "BOLLINGER_MIDDLE", "BB_UPPER", "BB_LOWER"]:
            period = int(params.get("period", 20))
            std = float(params.get("std", 2.0))
            res = calculate_bollinger_bands(closes, period, std)
            
            output_type = str(params.get("output", "")).lower()
            if name in ["BOLLINGER_UPPER", "BB_UPPER"] or output_type == "upper":
                return res["upper"]
            elif name in ["BOLLINGER_LOWER", "BB_LOWER"] or output_type == "lower":
                return res["lower"]
            return res["middle"]

        elif name == "ATR":
            period = int(params.get("period", 14))
            return calculate_atr(highs, lows, closes, period)

        elif name in ["PRICE", "CLOSE"]:
            return closes

        elif name == "OPEN":
            return [c.open for c in candles]

        elif name == "HIGH":
            return highs

        elif name == "LOW":
            return lows

        elif name == "VOLUME":
            return volumes

        else:
            raise ValueError(f"Unsupported indicator: {indicator_name}")
