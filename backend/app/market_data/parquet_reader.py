import os
from abc import ABC, abstractmethod
from typing import List, Optional, Dict, Tuple, Any, Iterator
from collections import OrderedDict
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import pyarrow as pa
import pyarrow.parquet as pq
import pyarrow.compute as pc
from pyarrow import fs
from backend.app.schemas.schemas import Candle
from backend.app.config import settings
from backend.app.core.logging import logger

IST_ZONE = ZoneInfo("Asia/Kolkata")


class MarketDataStorageProvider(ABC):
    def iter_batches(
        self,
        symbol: str,
        columns: List[str],
        batch_size: int = 65536,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> Iterator[pa.RecordBatch]:
        """Streams RecordBatch chunks without full dataset materialization."""
        table = self.read_table(symbol=symbol, columns=columns)
        yield from table.to_batches()

    @abstractmethod
    def read_table(
        self,
        symbol: str,
        columns: List[str],
        filters: Optional[List[Tuple[str, str, Any]]] = None
    ) -> pa.Table:
        """Reads Parquet data for symbol with column projection (legacy batch path)."""
        pass


def _prune_row_groups(
    pf: pq.ParquetFile,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None
) -> Optional[List[int]]:
    """
    Evaluates Parquet row group column statistics to prune row groups outside the requested date range,
    avoiding reading unnecessary data chunks from disk or S3.
    """
    if not start_date and not end_date:
        return None
    start_ts = f"{start_date} 00:00:00" if start_date else None
    end_ts = f"{end_date} 23:59:59" if end_date else None

    selected: List[int] = []
    for rg_idx in range(pf.num_row_groups):
        rg_meta = pf.metadata.row_group(rg_idx)
        dt_stats = None
        for c_idx in range(rg_meta.num_columns):
            col_meta = rg_meta.column(c_idx)
            if col_meta.path_in_schema == "datetime" and col_meta.statistics:
                dt_stats = col_meta.statistics
                break

        if dt_stats and dt_stats.has_min_max:
            rg_min = ParquetDataReader._normalize_timestamp(dt_stats.min)
            rg_max = ParquetDataReader._normalize_timestamp(dt_stats.max)
            if rg_min and end_ts and rg_min > end_ts:
                continue
            if rg_max and start_ts and rg_max < start_ts:
                continue
        selected.append(rg_idx)
    return selected


class LocalStorageProvider(MarketDataStorageProvider):
    def get_dataset_path(self, symbol: str) -> str:
        from backend.app.market_data.historical_dataset.service import historical_dataset_service
        if historical_dataset_service.is_configured() and symbol.upper() in ("NIFTY", "NIFTY50"):
            target_und = "NIFTY"
            try:
                reader = historical_dataset_service.get_spot_reader(target_und)
                if reader.is_available:
                    raise FileNotFoundError(f"Delegating {symbol} to historical spot reader")
            except FileNotFoundError:
                raise
            except Exception:
                pass

        local_file = os.path.join(settings.LOCAL_PARQUET_DIR, f"{symbol}_1m.parquet")
        if os.path.exists(local_file):
            return local_file
        local_exact = os.path.join(settings.LOCAL_PARQUET_DIR, f"{symbol}.parquet")
        if os.path.exists(local_exact):
            return local_exact

        if os.path.exists(settings.LOCAL_PARQUET_DIR):
            for f in os.listdir(settings.LOCAL_PARQUET_DIR):
                if f.startswith(symbol) and f.endswith(".parquet"):
                    return os.path.join(settings.LOCAL_PARQUET_DIR, f)
        raise FileNotFoundError(f"Parquet dataset for '{symbol}' not found in {settings.LOCAL_PARQUET_DIR}")

    def get_parquet_file(self, symbol: str) -> Tuple[pq.ParquetFile, str]:
        path = self.get_dataset_path(symbol)
        try:
            return pq.ParquetFile(path), path
        except FileNotFoundError:
            raise
        except Exception as e:
            err_msg = str(e).lower()
            if "permission" in err_msg or "access" in err_msg:
                raise PermissionError(f"Access denied reading Parquet dataset for '{symbol}' at {path}: {e}") from e
            elif "not found" in err_msg or "does not exist" in err_msg:
                raise FileNotFoundError(f"Parquet dataset for '{symbol}' not found at {path}: {e}") from e
            else:
                raise IOError(f"I/O error opening Parquet dataset for '{symbol}' at {path}: {e}") from e

    def iter_batches(
        self,
        symbol: str,
        columns: List[str],
        batch_size: int = 65536,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> Iterator[pa.RecordBatch]:
        pf, _ = self.get_parquet_file(symbol)
        row_groups = _prune_row_groups(pf, start_date, end_date)
        yield from pf.iter_batches(batch_size=batch_size, columns=columns, row_groups=row_groups)

    def read_table(
        self,
        symbol: str,
        columns: List[str],
        filters: Optional[List[Tuple[str, str, Any]]] = None
    ) -> pa.Table:
        path = self.get_dataset_path(symbol)
        try:
            return pq.read_table(path, columns=columns, filters=filters)
        except Exception as e:
            logger.debug(f"Local pushdown filter bypassed due to type incompatibility ({e})")
            return pq.read_table(path, columns=columns)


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

    def get_parquet_file(self, symbol: str) -> Tuple[pq.ParquetFile, str]:
        if not self.s3_fs:
            raise RuntimeError("S3 storage provider unavailable: S3FileSystem not initialized")

        s3_path = f"{self.bucket}/{self.prefix}/{symbol}_1m.parquet" if self.prefix else f"{self.bucket}/{symbol}_1m.parquet"
        try:
            return pq.ParquetFile(s3_path, filesystem=self.s3_fs), s3_path
        except Exception as e:
            err_msg = str(e).lower()
            logger.error(f"S3 Parquet open error for {s3_path}: {e}")
            if "accessdenied" in err_msg or "forbidden" in err_msg or "permission" in err_msg:
                raise PermissionError(f"Access denied reading S3 object '{s3_path}': {e}") from e
            elif "nosuchkey" in err_msg or "not found" in err_msg or "does not exist" in err_msg:
                raise FileNotFoundError(f"S3 Parquet object '{s3_path}' not found: {e}") from e
            else:
                raise IOError(f"I/O error opening S3 Parquet object '{s3_path}': {e}") from e

    def iter_batches(
        self,
        symbol: str,
        columns: List[str],
        batch_size: int = 65536,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> Iterator[pa.RecordBatch]:
        pf, _ = self.get_parquet_file(symbol)
        row_groups = _prune_row_groups(pf, start_date, end_date)
        yield from pf.iter_batches(batch_size=batch_size, columns=columns, row_groups=row_groups)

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
            err_msg = str(e).lower()
            if "kernel matching input types" in err_msg or "type error" in err_msg:
                try:
                    return pq.read_table(s3_path, filesystem=self.s3_fs, columns=columns)
                except Exception as inner_e:
                    e = inner_e
                    err_msg = str(e).lower()

            logger.error(f"S3 Parquet read error for {s3_path}: {e}")
            if "accessdenied" in err_msg or "forbidden" in err_msg or "permission" in err_msg:
                raise PermissionError(f"Access denied reading S3 object '{s3_path}': {e}") from e
            elif "nosuchkey" in err_msg or "not found" in err_msg or "does not exist" in err_msg:
                raise FileNotFoundError(f"S3 Parquet object '{s3_path}' not found: {e}") from e
            else:
                raise IOError(f"I/O error reading S3 Parquet object '{s3_path}': {e}") from e


def get_storage_provider() -> MarketDataStorageProvider:
    backend = settings.STORAGE_BACKEND.lower()
    if backend == "s3":
        return S3StorageProvider()
    return LocalStorageProvider()


class ParquetDataConflictError(ValueError):
    """Raised when conflicting OHLCV/OI candle observations exist at the exact same timestamp."""
    pass


class ParquetDataReader:
    @classmethod
    def _normalize_timestamp(cls, val: Any) -> Optional[str]:
        if val is None:
            return None
        if isinstance(val, datetime):
            # Explicit Timezone Policy:
            # 1. Naive datetimes (e.g. from local FYERS Parquet datasets) are already
            #    documented exchange wall-clock time (Asia/Kolkata). Retain them as-is.
            # 2. Timezone-aware datetimes (e.g. UTC timestamp[us, tz=UTC] or Asia/Kolkata):
            #    Convert represented instant to Asia/Kolkata local exchange time.
            if val.tzinfo is not None:
                val = val.astimezone(IST_ZONE)
            return val.strftime("%Y-%m-%d %H:%M:%S")

        if isinstance(val, str):
            s = val.strip()
            if not s:
                return None
            if s.endswith("Z"):
                try:
                    dt = datetime.fromisoformat(s[:-1] + "+00:00").astimezone(IST_ZONE)
                    return dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    pass
            elif "+" in s:
                try:
                    dt = datetime.fromisoformat(s).astimezone(IST_ZONE)
                    return dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    pass
            elif len(s) > 10 and "-" in s[10:]:
                try:
                    dt = datetime.fromisoformat(s).astimezone(IST_ZONE)
                    return dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    pass

            s = s.replace("T", " ")
            return s[:19].strip()

        s = str(val).strip().replace("T", " ")
        if s.endswith("Z") or "+" in s:
            try:
                iso_s = (s[:-1] + "+00:00") if s.endswith("Z") else s
                dt = datetime.fromisoformat(iso_s).astimezone(IST_ZONE)
                return dt.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
        return s[:19].strip() if s else None

    @classmethod
    def iter_candles(
        cls,
        symbol: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        timeframe: str = "1m",
        batch_size: int = 5000,
        storage_provider: Optional[MarketDataStorageProvider] = None
    ) -> Iterator[List[Candle]]:
        """
        Incrementally streams resampled candles in batches without full dataset materialization.
        Maintains resampler state across batch chunks so higher-timeframe boundaries are correctly preserved.
        """
        provider = storage_provider or get_storage_provider()
        columns = ["datetime", "open", "high", "low", "close", "volume", "open_interest"]

        # If single-file dataset is not found, check if historical dataset service provides spot data
        try:
            if hasattr(provider, "get_parquet_file"):
                provider.get_parquet_file(symbol.upper())
        except FileNotFoundError:
            from backend.app.market_data.historical_dataset.service import historical_dataset_service
            if historical_dataset_service.is_configured():
                target_und = "NIFTY" if symbol.upper() in ("NIFTY", "NIFTY50") else symbol.upper()
                try:
                    reader = historical_dataset_service.get_spot_reader(target_und)
                    if reader.is_available:
                        yield from reader.iter_candles(
                            start_date=start_date,
                            end_date=end_date,
                            timeframe=timeframe,
                            batch_size=batch_size
                        )
                        return
                except Exception as e:
                    logger.debug(f"Historical spot fallback failed in iter_candles for {symbol}: {e}")
            raise

        start_bound = f"{start_date} 00:00:00" if start_date else None
        end_bound = f"{end_date} 23:59:59" if end_date else None

        seen_cache: OrderedDict[str, Tuple[float, float, float, float, float, Optional[float]]] = OrderedDict()
        invalid_count = 0

        tf = timeframe.lower()
        is_1m = tf in ["1m", "1min"]
        minutes_map = {
            "2m": 2, "3m": 3, "5m": 5, "10m": 10, "15m": 15,
            "30m": 30, "45m": 45, "1h": 60, "4h": 240, "1d": 1440
        }
        interval_min = minutes_map.get(tf, 5) if not is_1m else 1
        SESSION_OPEN_MINUTES = 9 * 60 + 15

        current_candle_batch: List[Candle] = []

        # Higher-timeframe state across batches
        current_bucket_key: Optional[str] = None
        current_bucket_ts: Optional[str] = None
        cur_open: Optional[float] = None
        cur_high: Optional[float] = None
        cur_low: Optional[float] = None
        cur_close: Optional[float] = None
        cur_volume: float = 0.0
        cur_oi: Optional[float] = None

        for batch in provider.iter_batches(
            symbol=symbol.upper(),
            columns=columns,
            start_date=start_date,
            end_date=end_date
        ):
            col_names = batch.schema.names
            dt_idx = col_names.index("datetime") if "datetime" in col_names else -1
            o_idx = col_names.index("open") if "open" in col_names else -1
            h_idx = col_names.index("high") if "high" in col_names else -1
            l_idx = col_names.index("low") if "low" in col_names else -1
            c_idx = col_names.index("close") if "close" in col_names else -1
            v_idx = col_names.index("volume") if "volume" in col_names else -1
            oi_idx = col_names.index("open_interest") if "open_interest" in col_names else -1

            if dt_idx == -1 or o_idx == -1 or h_idx == -1 or l_idx == -1 or c_idx == -1 or v_idx == -1:
                raise ValueError(f"Parquet batch for '{symbol}' missing required OHLCV columns: {col_names}")

            dt_col = batch.column(dt_idx)
            open_col = batch.column(o_idx)
            high_col = batch.column(h_idx)
            low_col = batch.column(l_idx)
            close_col = batch.column(c_idx)
            vol_col = batch.column(v_idx)
            oi_col = batch.column(oi_idx) if oi_idx != -1 else None

            for i in range(batch.num_rows):
                raw_dt = dt_col[i].as_py()
                ts_clean = cls._normalize_timestamp(raw_dt)
                if not ts_clean:
                    invalid_count += 1
                    continue

                if start_bound and ts_clean < start_bound:
                    continue
                if end_bound and ts_clean > end_bound:
                    continue

                try:
                    o = float(open_col[i].as_py())
                    h = float(high_col[i].as_py())
                    l = float(low_col[i].as_py())
                    c = float(close_col[i].as_py())
                    v = float(vol_col[i].as_py())
                except (ValueError, TypeError):
                    invalid_count += 1
                    continue

                # Strict financial sanity validation:
                if o <= 0 or h <= 0 or l <= 0 or c <= 0 or v < 0:
                    invalid_count += 1
                    continue
                if h < max(o, c) or l > min(o, c) or h < l:
                    invalid_count += 1
                    continue

                oi_val = None
                if oi_col is not None:
                    raw_oi = oi_col[i].as_py()
                    if raw_oi is not None:
                        try:
                            oi_val = float(raw_oi)
                        except (ValueError, TypeError):
                            oi_val = None

                # Bounded sliding window deduplication & conflict detection (O(1) memory)
                if ts_clean in seen_cache:
                    existing = seen_cache[ts_clean]
                    incoming = (o, h, l, c, v, oi_val)
                    if existing == incoming:
                        continue
                    fields = ["open", "high", "low", "close", "volume", "open_interest"]
                    diffs = [fields[k] for k in range(len(fields)) if existing[k] != incoming[k]]
                    raise ParquetDataConflictError(
                        f"Conflicting candle observation for {symbol} at {ts_clean}: "
                        f"discrepancy in {diffs} (existing: {existing}, incoming: {incoming}). "
                        f"Data integrity requires identical observation consensus."
                    )

                seen_cache[ts_clean] = (o, h, l, c, v, oi_val)
                if len(seen_cache) > 1000:
                    seen_cache.popitem(last=False)

                if is_1m:
                    current_candle_batch.append(
                        Candle(
                            timestamp=ts_clean,
                            open=o,
                            high=h,
                            low=l,
                            close=c,
                            volume=v,
                            open_interest=oi_val
                        )
                    )
                    if len(current_candle_batch) >= batch_size:
                        yield current_candle_batch
                        current_candle_batch = []
                else:
                    # Higher-timeframe session-anchored resampling on the fly
                    date_part = ts_clean.split(" ")[0] if " " in ts_clean else ts_clean.split("T")[0]
                    if tf == "1d":
                        bucket_key = date_part
                        bucket_ts = f"{date_part} 09:15:00"
                    elif tf in ("1w", "1mo", "1y"):
                        dt = datetime.strptime(date_part, "%Y-%m-%d")
                        if tf == "1w":
                            start = dt - timedelta(days=dt.weekday())
                        elif tf == "1mo":
                            start = dt.replace(day=1)
                        else:
                            start = dt.replace(month=1, day=1)
                        bucket_key = f"{tf}_{start:%Y-%m-%d}"
                        bucket_ts = f"{start:%Y-%m-%d} 09:15:00"
                    else:
                        try:
                            dt = datetime.strptime(ts_clean[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
                            mod = dt.hour * 60 + dt.minute
                            if mod >= SESSION_OPEN_MINUTES:
                                b_idx = (mod - SESSION_OPEN_MINUTES) // interval_min
                                b_start = SESSION_OPEN_MINUTES + (b_idx * interval_min)
                            else:
                                b_idx = mod // interval_min
                                b_start = b_idx * interval_min
                            hh, mm = divmod(b_start, 60)
                            bucket_key = f"{date_part}_{hh:02d}:{mm:02d}"
                            bucket_ts = f"{date_part} {hh:02d}:{mm:02d}:00"
                        except Exception:
                            bucket_key = date_part
                            bucket_ts = f"{date_part} 09:15:00"

                    if bucket_key == current_bucket_key:
                        cur_high = max(cur_high, h)
                        cur_low = min(cur_low, l)
                        cur_close = c
                        cur_volume += v
                        if oi_val is not None:
                            cur_oi = oi_val
                    else:
                        if current_bucket_key is not None:
                            current_candle_batch.append(
                                Candle(
                                    timestamp=current_bucket_ts,
                                    open=cur_open,
                                    high=cur_high,
                                    low=cur_low,
                                    close=cur_close,
                                    volume=cur_volume,
                                    open_interest=cur_oi
                                )
                            )
                            if len(current_candle_batch) >= batch_size:
                                yield current_candle_batch
                                current_candle_batch = []

                        current_bucket_key = bucket_key
                        current_bucket_ts = bucket_ts
                        cur_open = o
                        cur_high = h
                        cur_low = l
                        cur_close = c
                        cur_volume = v
                        cur_oi = oi_val

        if not is_1m and current_bucket_key is not None:
            current_candle_batch.append(
                Candle(
                    timestamp=current_bucket_ts,
                    open=cur_open,
                    high=cur_high,
                    low=cur_low,
                    close=cur_close,
                    volume=cur_volume,
                    open_interest=cur_oi
                )
            )

        if current_candle_batch:
            yield current_candle_batch

        if invalid_count > 0:
            logger.warning(f"Filtered out {invalid_count} corrupted or invalid candle bars for {symbol}")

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
        Loads candles via incremental streaming iterator, avoiding full raw table duplication.
        Preserves chronological ordering and applies requested limit.
        """
        # Tail optimization for bounded recency queries (e.g. chart or latest quote check)
        if start_date is None and end_date is None and limit is not None and limit > 0:
            from backend.app.market_data.historical_dataset.service import historical_dataset_service
            if historical_dataset_service.is_configured() and symbol.upper() in ("NIFTY", "NIFTY50"):
                reader = historical_dataset_service.get_spot_reader("NIFTY")
                if reader.is_available:
                    latest_ts = reader.get_latest_timestamp() if hasattr(reader, "get_latest_timestamp") else None
                    if latest_ts:
                        tf_map = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "1d": 375}
                        mins_per_candle = tf_map.get(timeframe.lower(), 5)
                        total_mins = limit * mins_per_candle
                        trading_days = max(2, (total_mins // 375) + 3)
                        cal_days = max(14, trading_days * 3 + 10)
                        est_start = (latest_ts - timedelta(days=cal_days)).strftime("%Y-%m-%d")
                        sub_candles = cls.load_candles(
                            symbol=symbol,
                            start_date=est_start,
                            end_date=end_date,
                            timeframe=timeframe,
                            limit=None,
                            storage_provider=storage_provider
                        )
                        if len(sub_candles) >= limit:
                            return sub_candles[-limit:]

        candles: List[Candle] = []
        needs_sort = False
        last_ts = None

        for batch in cls.iter_candles(
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            timeframe=timeframe,
            batch_size=5000,
            storage_provider=storage_provider
        ):
            for c in batch:
                if last_ts and c.timestamp < last_ts:
                    needs_sort = True
                last_ts = c.timestamp
                candles.append(c)

        if needs_sort:
            candles.sort(key=lambda c: c.timestamp)

        # Full-scan duplicate check across the entire candle set (catches duplicates separated by >1,000 in unsorted streams)
        deduped: List[Candle] = []
        for c in candles:
            if deduped and deduped[-1].timestamp == c.timestamp:
                prev = deduped[-1]
                prev_obs = (prev.open, prev.high, prev.low, prev.close, prev.volume, prev.open_interest)
                c_obs = (c.open, c.high, c.low, c.close, c.volume, c.open_interest)
                if prev_obs != c_obs:
                    fields = ["open", "high", "low", "close", "volume", "open_interest"]
                    diffs = [fields[k] for k in range(len(fields)) if prev_obs[k] != c_obs[k]]
                    raise ParquetDataConflictError(
                        f"Conflicting candle observation for {symbol} at {c.timestamp}: "
                        f"discrepancy in {diffs} (existing: {prev_obs}, incoming: {c_obs}). "
                        f"Data integrity requires identical observation consensus."
                    )
                # Identical duplicate: deduplicate safely
                continue
            deduped.append(c)
        candles = deduped

        if limit and len(candles) > limit:
            return candles[-limit:]
        return candles

    @classmethod
    def _resample(cls, candles: List[Candle], timeframe: str) -> List[Candle]:
        tf = timeframe.lower()
        if tf in ["1m", "1min"] or not candles:
            return candles

        minutes_map = {
            "2m": 2, "3m": 3, "5m": 5, "10m": 10, "15m": 15,
            "30m": 30, "45m": 45, "1h": 60, "4h": 240, "1d": 1440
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
            elif tf in ("1w", "1mo", "1y"):
                dt = datetime.strptime(date_part, "%Y-%m-%d")
                if tf == "1w":
                    start = dt - timedelta(days=dt.weekday())
                elif tf == "1mo":
                    start = dt.replace(day=1)
                else:
                    start = dt.replace(month=1, day=1)
                bucket_key = f"{tf}_{start:%Y-%m-%d}"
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
            elif tf in ("1w", "1mo", "1y"):
                c_timestamp = f"{bucket_key.split('_', 1)[1]} 09:15:00"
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
