import os
from abc import ABC, abstractmethod
from typing import List, Optional, Dict, Tuple, Any
from datetime import datetime
import pyarrow as pa
import pyarrow.parquet as pq
import pyarrow.compute as pc
from pyarrow import fs
from backend.app.schemas.schemas import Candle
from backend.app.config import settings
from backend.app.core.logging import logger


class MarketDataStorageProvider(ABC):
    @abstractmethod
    def read_table(
        self,
        symbol: str,
        columns: List[str],
        filters: Optional[List[Tuple[str, str, Any]]] = None
    ) -> pa.Table:
        """Reads Parquet data for symbol with column projection and date filtering."""
        pass


class LocalStorageProvider(MarketDataStorageProvider):
    def get_dataset_path(self, symbol: str) -> str:
        local_file = os.path.join(settings.LOCAL_PARQUET_DIR, f"{symbol}_1m.parquet")
        if os.path.exists(local_file):
            return local_file
        if os.path.exists(settings.LOCAL_PARQUET_DIR):
            for f in os.listdir(settings.LOCAL_PARQUET_DIR):
                if f.startswith(symbol) and f.endswith(".parquet"):
                    return os.path.join(settings.LOCAL_PARQUET_DIR, f)
        raise FileNotFoundError(f"Parquet dataset for '{symbol}' not found in {settings.LOCAL_PARQUET_DIR}")

    def read_table(
        self,
        symbol: str,
        columns: List[str],
        filters: Optional[List[Tuple[str, str, Any]]] = None
    ) -> pa.Table:
        path = self.get_dataset_path(symbol)
        pyarrow_filters = filters if filters else None
        return pq.read_table(path, columns=columns, filters=pyarrow_filters)


class S3StorageProvider(MarketDataStorageProvider):
    def __init__(self, bucket: Optional[str] = None, prefix: Optional[str] = None, region: Optional[str] = None):
        self.bucket = bucket or settings.S3_MARKET_DATA_BUCKET
        self.prefix = prefix or settings.S3_DATASET_PREFIX
        self.region = region or settings.AWS_REGION
        # Uses AWS IAM Role / standard credential chain
        try:
            self.s3_fs = fs.S3FileSystem(region=self.region)
        except Exception as e:
            logger.warning(f"Could not initialize PyArrow S3FileSystem: {e}")
            self.s3_fs = None

    def read_table(
        self,
        symbol: str,
        columns: List[str],
        filters: Optional[List[Tuple[str, str, Any]]] = None
    ) -> pa.Table:
        if not self.s3_fs:
            raise RuntimeError("S3 storage provider unavailable: S3FileSystem not initialized")

        s3_path = f"{self.bucket}/{self.prefix}/{symbol}_1m.parquet" if self.prefix else f"{self.bucket}/{symbol}_1m.parquet"
        pyarrow_filters = filters if filters else None

        try:
            return pq.read_table(
                s3_path,
                filesystem=self.s3_fs,
                columns=columns,
                filters=pyarrow_filters
            )
        except Exception as e:
            logger.error(f"S3 Parquet read error for {s3_path}: {e}")
            raise FileNotFoundError(f"S3 Parquet object '{s3_path}' could not be accessed: {str(e)}")


def get_storage_provider() -> MarketDataStorageProvider:
    backend = settings.STORAGE_BACKEND.lower()
    if backend == "s3":
        return S3StorageProvider()
    return LocalStorageProvider()


class ParquetDataReader:
    @classmethod
    def load_candles(
        cls,
        symbol: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        timeframe: str = "1m",
        limit: Optional[int] = None,
        storage_provider: Optional[MarketDataStorageProvider] = None
    ) -> List[Candle]:
        """
        Reads Parquet data via storage provider, applying projection pushdown,
        strict financial data validation, deduplication, and NSE session-anchored resampling.
        """
        provider = storage_provider or get_storage_provider()
        columns = ["datetime", "open", "high", "low", "close", "volume", "open_interest"]

        # Date filtering pushdown
        filters = []
        if start_date:
            filters.append(("datetime", ">=", f"{start_date} 00:00:00"))
        if end_date:
            filters.append(("datetime", "<=", f"{end_date} 23:59:59"))

        table = provider.read_table(symbol=symbol.upper(), columns=columns, filters=filters if filters else None)

        # Sort chronologically by datetime
        table = table.sort_by([("datetime", "ascending")])
        pydict = table.to_pydict()
        n = len(pydict["datetime"])

        raw_candles: List[Candle] = []
        seen_timestamps = set()
        invalid_count = 0

        for i in range(n):
            ts = pydict["datetime"][i]
            if not ts or not isinstance(ts, str):
                invalid_count += 1
                continue

            ts_clean = ts.strip()
            if ts_clean in seen_timestamps:
                # Deduplicate identical timestamps
                continue

            try:
                o = float(pydict["open"][i])
                h = float(pydict["high"][i])
                l = float(pydict["low"][i])
                c = float(pydict["close"][i])
                v = float(pydict["volume"][i])
            except (ValueError, TypeError):
                invalid_count += 1
                continue

            # Strict financial sanity validation:
            # 1. Non-negative prices and volume
            if o <= 0 or h <= 0 or l <= 0 or c <= 0 or v < 0:
                invalid_count += 1
                continue
            # 2. High must be >= max(open, close) and low <= min(open, close)
            if h < max(o, c) or l > min(o, c) or h < l:
                invalid_count += 1
                continue

            seen_timestamps.add(ts_clean)
            raw_candles.append(
                Candle(
                    timestamp=ts_clean,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=v,
                    open_interest=float(pydict["open_interest"][i]) if pydict.get("open_interest") and pydict["open_interest"][i] is not None else None
                )
            )

        if invalid_count > 0:
            logger.warning(f"Filtered out {invalid_count} corrupted or invalid candle bars for {symbol}")

        # Resample into requested timeframe
        resampled = cls._resample(raw_candles, timeframe)

        if limit and len(resampled) > limit:
            return resampled[-limit:]
        return resampled

    @classmethod
    def _resample(cls, candles: List[Candle], timeframe: str) -> List[Candle]:
        tf = timeframe.lower()
        if tf in ["1m", "1min"] or not candles:
            return candles

        minutes_map = {
            "3m": 3, "5m": 5, "15m": 15, "30m": 30,
            "1h": 60, "1d": 1440
        }
        interval = minutes_map.get(tf, 5)

        # NSE session anchor: market opens at 09:15 IST (555 minutes from midnight)
        SESSION_OPEN_MINUTES = 9 * 60 + 15  # 09:15

        grouped_candles: Dict[str, List[Candle]] = {}

        for c in candles:
            ts_str = c.timestamp.strip()
            date_part = ts_str.split(" ")[0] if " " in ts_str else ts_str.split("T")[0]

            if tf == "1d":
                bucket_key = date_part
            else:
                try:
                    dt = datetime.strptime(ts_str[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
                    minute_of_day = dt.hour * 60 + dt.minute
                    # Calculate session-anchored bucket from 09:15:00
                    if minute_of_day >= SESSION_OPEN_MINUTES:
                        offset = minute_of_day - SESSION_OPEN_MINUTES
                        bucket_idx = offset // interval
                        bucket_start_min = SESSION_OPEN_MINUTES + (bucket_idx * interval)
                    else:
                        bucket_idx = minute_of_day // interval
                        bucket_start_min = bucket_idx * interval

                    b_hour = bucket_start_min // 60
                    b_min = bucket_start_min % 60
                    bucket_key = f"{date_part}_{b_hour:02d}:{b_min:02d}"
                except Exception:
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
            
            # Format clean timestamp for resampled bar
            if tf == "1d":
                c_timestamp = f"{bucket_key} 09:15:00"
            elif "_" in bucket_key:
                d_part, time_part = bucket_key.split("_")
                c_timestamp = f"{d_part} {time_part}:00"
            else:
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
