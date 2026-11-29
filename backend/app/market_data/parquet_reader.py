import os
from typing import List, Optional
from datetime import datetime
import pyarrow.parquet as pq
import pyarrow.compute as pc
from backend.app.schemas.schemas import Candle
from backend.app.config import settings
from backend.app.core.logging import logger

import os
from typing import List, Optional, Dict
from datetime import datetime
import pyarrow.parquet as pq
import pyarrow.compute as pc
from backend.app.schemas.schemas import Candle
from backend.app.config import settings
from backend.app.core.logging import logger

class ParquetDataReader:
    @staticmethod
    def get_dataset_path(symbol: str) -> str:
        # Check local parquet directory
        local_file = os.path.join(settings.LOCAL_PARQUET_DIR, f"{symbol}_1m.parquet")
        if os.path.exists(local_file):
            return local_file
        # Look for symbol with any extension
        if os.path.exists(settings.LOCAL_PARQUET_DIR):
            for f in os.listdir(settings.LOCAL_PARQUET_DIR):
                if f.startswith(symbol) and f.endswith(".parquet"):
                    return os.path.join(settings.LOCAL_PARQUET_DIR, f)
        raise FileNotFoundError(f"Parquet dataset for {symbol} not found in {settings.LOCAL_PARQUET_DIR}")

    @classmethod
    def load_candles(
        cls,
        symbol: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        timeframe: str = "1m",
        limit: Optional[int] = None
    ) -> List[Candle]:
        """
        Reads Parquet data via PyArrow, applying column projection, data validation,
        and session/timestamp-aware resampling (1m, 3m, 5m, 15m, 30m, 1h, 1d).
        """
        filepath = cls.get_dataset_path(symbol)
        
        # Select required columns only (projection pushdown)
        columns = ["datetime", "open", "high", "low", "close", "volume", "open_interest"]
        
        # Apply date filters if provided
        filters = []
        if start_date:
            filters.append(("datetime", ">=", f"{start_date} 00:00:00"))
        if end_date:
            filters.append(("datetime", "<=", f"{end_date} 23:59:59"))
            
        pyarrow_filters = filters if filters else None
        
        table = pq.read_table(filepath, columns=columns, filters=pyarrow_filters)
        
        # Sort chronologically by datetime
        table = table.sort_by([("datetime", "ascending")])
        
        pydict = table.to_pydict()
        n = len(pydict["datetime"])
        
        raw_candles: List[Candle] = []
        invalid_count = 0

        for i in range(n):
            o = float(pydict["open"][i])
            h = float(pydict["high"][i])
            l = float(pydict["low"][i])
            c = float(pydict["close"][i])
            v = float(pydict["volume"][i])
            
            # Data validation: reject invalid financial bars
            if h < l or o <= 0 or h <= 0 or l <= 0 or c <= 0 or v < 0:
                invalid_count += 1
                continue

            raw_candles.append(
                Candle(
                    timestamp=pydict["datetime"][i],
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=v,
                    open_interest=float(pydict["open_interest"][i]) if pydict.get("open_interest") else None
                )
            )
            
        if invalid_count > 0:
            logger.warning(f"Filtered out {invalid_count} corrupted or invalid candle bars from {symbol}")

        # Resample if timeframe > 1m
        resampled = cls._resample(raw_candles, timeframe)
        
        if limit and len(resampled) > limit:
            return resampled[-limit:]
        return resampled

    @classmethod
    def _resample(cls, candles: List[Candle], timeframe: str) -> List[Candle]:
        tf = timeframe.lower()
        if tf in ["1m", "1min"] or not candles:
            return candles

        # Map interval in minutes
        minutes_map = {
            "3m": 3, "5m": 5, "15m": 15, "30m": 30,
            "1h": 60, "1d": 1440
        }
        interval = minutes_map.get(tf, 5)

        # Session-aware and timestamp-aligned grouping
        # Prevents cross-session contamination (e.g., merging 15:29 with 09:15 next day)
        grouped_candles: Dict[str, List[Candle]] = {}

        for c in candles:
            # Parse timestamp to extract date and calculate session bucket
            ts_str = c.timestamp.strip()
            date_part = ts_str.split(" ")[0] if " " in ts_str else ts_str.split("T")[0]

            if tf == "1d":
                bucket_key = date_part
            else:
                try:
                    # Parse time to find bucket within day
                    dt = datetime.strptime(ts_str[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
                    minute_of_day = dt.hour * 60 + dt.minute
                    bucket_index = minute_of_day // interval
                    bucket_key = f"{date_part}_{bucket_index}"
                except Exception:
                    # Fallback to date part if parsing fails
                    bucket_key = date_part

            if bucket_key not in grouped_candles:
                grouped_candles[bucket_key] = []
            grouped_candles[bucket_key].append(c)

        resampled: List[Candle] = []
        for bucket_key, chunk in grouped_candles.items():
            if not chunk:
                continue
            
            c_open = chunk[0].open
            c_high = max(c.high for c in chunk)
            c_low = min(c.low for c in chunk)
            c_close = chunk[-1].close
            c_volume = sum(c.volume for c in chunk)
            c_timestamp = chunk[0].timestamp
            
            resampled.append(
                Candle(
                    timestamp=c_timestamp,
                    open=c_open,
                    high=c_high,
                    low=c_low,
                    close=c_close,
                    volume=c_volume
                )
            )
            
        return resampled
