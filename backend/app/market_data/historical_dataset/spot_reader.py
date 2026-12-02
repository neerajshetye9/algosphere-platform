import os
from typing import List, Optional, Tuple, Union, Iterator, Dict
from collections import OrderedDict
from datetime import datetime, date, timedelta, time as dtime
from zoneinfo import ZoneInfo
import polars as pl
import pyarrow.parquet as pq
import pyarrow.compute as pc
from backend.app.schemas.schemas import Candle
from backend.app.market_data.historical_dataset.schemas import SpotPointItem, SpotCandleItem
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery, DatasetRoot
from backend.app.core.logging import logger

IST = ZoneInfo("Asia/Kolkata")
SESSION_OPEN_MINUTES = 9 * 60 + 15  # 09:15 IST

class SpotDataConflictError(ValueError):
    """Raised when conflicting price observations exist at the exact same timestamp."""
    pass


class HistoricalSpotReader:
    def __init__(
        self,
        root: Union[str, DatasetDiscovery],
        underlying: str = "NIFTY",
        discovery: Optional[DatasetDiscovery] = None
    ):
        if isinstance(root, DatasetDiscovery):
            self.discovery = root
            self.storage = root.storage
            self.root = self.discovery.root
        else:
            self.discovery = discovery or DatasetDiscovery(root)
            self.storage = self.discovery.storage
            self.root = self.discovery.root

        self.underlying = underlying.upper()
        self.spot_path = self.storage.join(self.root, "spot", f"underlying={self.underlying}", "spot_1min.parquet")

    def get_latest_timestamp(self) -> Optional[datetime]:
        """Returns the latest timestamp present in the spot dataset using Parquet metadata without full table scan."""
        files = self._get_spot_files()
        if not files:
            return None
        try:
            pf = self.storage.open_parquet(files[-1])
            if pf.num_row_groups == 0:
                return None
            rg = pf.metadata.row_group(pf.num_row_groups - 1)
            for c in range(rg.num_columns):
                col = rg.column(c)
                if col.path_in_schema == "ts" and col.statistics and col.statistics.has_min_max:
                    val = col.statistics.max
                    if isinstance(val, datetime):
                        return val
                    try:
                        return datetime.fromisoformat(str(val))
                    except Exception:
                        pass
        except Exception:
            pass
        return None

    def _get_spot_files(self, start_date: Optional[date] = None, end_date: Optional[date] = None) -> List[str]:
        """Resolves existing spot_1min.parquet files across discovered roots, deduplicating identical replicas."""
        matching_roots = self.discovery.get_roots_for_date_range(self.underlying, start_date, end_date)
        # Ensure chronological ordering across child roots
        def root_sort_key(r: DatasetRoot):
            years = r.get_years(self.underlying)
            return (min(years) if years else 9999, r.name)
        matching_roots = sorted(matching_roots, key=root_sort_key)

        seen_realpaths = set()
        files = []
        for r in matching_roots:
            p = r.get_spot_path(self.underlying)
            if r.storage.exists(p):
                rp = p if r.storage.is_s3 else os.path.realpath(p)
                if rp not in seen_realpaths:
                    seen_realpaths.add(rp)
                    files.append(p)

        # Fallback to direct path
        if not files and self.storage.exists(self.spot_path):
            files.append(self.spot_path)
        return files

    @property
    def is_available(self) -> bool:
        return len(self._get_spot_files()) > 0

    def load_df(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        single_date: Optional[date] = None,
        limit: Optional[int] = None,
        offset: int = 0
    ) -> pl.DataFrame:
        s_d = datetime.strptime(start_date[:10], "%Y-%m-%d").date() if start_date else None
        e_d = datetime.strptime(end_date[:10], "%Y-%m-%d").date() if end_date else None
        if single_date is not None:
            s_d = single_date
            e_d = single_date

        files = self._get_spot_files(s_d, e_d)
        if not files:
            return pl.DataFrame()

        lf = self.storage.scan_parquet(files).select(["ts", "spot"])

        if single_date is not None:
            lf = lf.filter(pl.col("ts").dt.date() == single_date)
        else:
            if s_d:
                lf = lf.filter(pl.col("ts").dt.date() >= s_d)
            if e_d:
                lf = lf.filter(pl.col("ts").dt.date() <= e_d)

        # If bounded query on single file without date filters, slice lazily
        if not start_date and not end_date and single_date is None and len(files) == 1 and limit and limit > 0 and offset == 0:
            lf = lf.sort("ts").slice(0, limit)
        else:
            lf = lf.sort("ts")

        df = lf.collect()
        if df.is_empty():
            return df

        # Explicit duplicate policy:
        # Check if identical duplicates or conflicting observations exist at any timestamp
        dups = df.filter(pl.col("ts").is_duplicated())
        if not dups.is_empty():
            # Check for conflicting prices
            conflicts = (
                dups.group_by("ts")
                .agg(pl.col("spot").n_unique().alias("unique_prices"), pl.col("spot").alias("prices"))
                .filter(pl.col("unique_prices") > 1)
            )
            if not conflicts.is_empty():
                first_conflict = conflicts.row(0, named=True)
                raise SpotDataConflictError(
                    f"Conflicting spot observations at {first_conflict['ts']}: prices {first_conflict['prices']}. "
                    f"Data integrity requires identical observation consensus."
                )
            logger.debug(f"Deduplicated {len(dups)} identical spot duplicate observations across multi-root scan.")

        # Deduplicate identical records deterministically
        df = df.unique(subset=["ts"], keep="first").sort("ts")

        if offset > 0:
            df = df.slice(offset, limit)
        elif limit and limit > 0:
            df = df.head(limit)
        return df

    def get_points(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: Optional[int] = 500,
        offset: int = 0
    ) -> List[SpotPointItem]:
        df = self.load_df(start_date=start_date, end_date=end_date, limit=limit, offset=offset)
        if df.is_empty():
            return []

        points: List[SpotPointItem] = []
        for row in df.iter_rows(named=True):
            ts_val = row["ts"]
            ts_str = ts_val.isoformat() if hasattr(ts_val, "isoformat") else str(ts_val)
            points.append(
                SpotPointItem(
                    timestamp=ts_str,
                    spot=round(float(row["spot"]), 2),
                    is_point=True
                )
            )
        return points

    def iter_points(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        batch_size: int = 5000
    ) -> Iterator[List[SpotPointItem]]:
        """
        Genuinely bounded-memory batch iterator for spot points.
        Streams batches row-group by row-group without eagerly collecting the complete multi-year dataset.
        """
        if batch_size < 1 or batch_size > 100000:
            raise ValueError(f"Invalid batch_size {batch_size}. Expected 1..100,000.")

        s_d = datetime.strptime(start_date[:10], "%Y-%m-%d").date() if start_date else None
        e_d = datetime.strptime(end_date[:10], "%Y-%m-%d").date() if end_date else None

        files = self._get_spot_files(s_d, e_d)
        if not files:
            return

        seen_cache: OrderedDict[str, float] = OrderedDict()
        current_batch: List[SpotPointItem] = []
        last_seen_ts: Optional[Any] = None
        last_seen_ts_str: Optional[str] = None

        # Iterate file by file in chronological order
        for f in files:
            pf = self.storage.open_parquet(f)

            # Check if this file was already completely covered by earlier files (identical replica across roots)
            if last_seen_ts is not None and pf.num_row_groups > 0:
                last_rg = pf.metadata.row_group(pf.num_row_groups - 1)
                file_max_ts = None
                for c in range(last_rg.num_columns):
                    col = last_rg.column(c)
                    if col.path_in_schema == "ts" and col.statistics and col.statistics.has_min_max:
                        file_max_ts = col.statistics.max
                        break
                if file_max_ts is not None:
                    if hasattr(last_seen_ts, "tzinfo") and last_seen_ts.tzinfo and hasattr(file_max_ts, "tzinfo") and not file_max_ts.tzinfo:
                        file_max_ts = file_max_ts.replace(tzinfo=last_seen_ts.tzinfo)
                    elif hasattr(file_max_ts, "tzinfo") and file_max_ts.tzinfo and hasattr(last_seen_ts, "tzinfo") and not last_seen_ts.tzinfo:
                        last_seen_ts_comp = last_seen_ts.replace(tzinfo=file_max_ts.tzinfo)
                    else:
                        last_seen_ts_comp = last_seen_ts
                    if file_max_ts <= last_seen_ts_comp:
                        continue

            for rg_idx in range(pf.num_row_groups):
                rg_meta = pf.metadata.row_group(rg_idx)
                # Row group pruning via Parquet column statistics
                if s_d or e_d:
                    skip_rg = False
                    for c_idx in range(rg_meta.num_columns):
                        col_meta = rg_meta.column(c_idx)
                        if col_meta.path_in_schema == "ts" and col_meta.statistics and col_meta.statistics.has_min_max:
                            rg_min = col_meta.statistics.min
                            rg_max = col_meta.statistics.max
                            rg_min_d = rg_min.date() if hasattr(rg_min, "date") else None
                            rg_max_d = rg_max.date() if hasattr(rg_max, "date") else None
                            if s_d and rg_max_d and rg_max_d < s_d:
                                skip_rg = True
                                break
                            if e_d and rg_min_d and rg_min_d > e_d:
                                skip_rg = True
                                break
                    if skip_rg:
                        continue

                tbl = pf.read_row_group(rg_idx, columns=["ts", "spot"])
                if s_d or e_d:
                    try:
                        ts_col_arrow = tbl.column("ts")
                        tz_info = getattr(ts_col_arrow.type, "tz", None)
                        tz_obj = ZoneInfo(tz_info) if tz_info else None
                        if s_d:
                            start_dt = datetime.combine(s_d, dtime.min)
                            if tz_obj:
                                start_dt = start_dt.replace(tzinfo=tz_obj)
                            tbl = tbl.filter(pc.greater_equal(ts_col_arrow, start_dt))
                        if e_d:
                            end_dt = datetime.combine(e_d, dtime.max)
                            if tz_obj:
                                end_dt = end_dt.replace(tzinfo=tz_obj)
                            tbl = tbl.filter(pc.less_equal(tbl.column("ts"), end_dt))
                    except Exception:
                        pass

                ts_list = tbl.column("ts").to_pylist()
                spot_list = tbl.column("spot").to_pylist()

                for raw_ts, raw_price in zip(ts_list, spot_list):
                    if raw_ts is None or raw_price is None:
                        continue

                    # Date filter pushdown fallback if Arrow filter fell back
                    row_date = raw_ts.date() if hasattr(raw_ts, "date") else None
                    if s_d and row_date and row_date < s_d:
                        continue
                    if e_d and row_date and row_date > e_d:
                        continue

                    price = round(float(raw_price), 2)

                    ts_key = raw_ts.isoformat() if hasattr(raw_ts, "isoformat") else str(raw_ts)

                    # Monotonic stream order check:
                    # In a chronological stream (t_k >= t_{k-1}), duplicates are guaranteed to be adjacent.
                    # Out-of-order timestamps cannot sneak duplicates past the bounded 1,000-key window.
                    if last_seen_ts is not None and raw_ts < last_seen_ts:
                        raise SpotDataConflictError(
                            f"Non-monotonic or out-of-order spot timestamp detected: {ts_key} appeared after {last_seen_ts_str}. "
                            f"Chronological ordering across and within files is required."
                        )

                    # Bounded sliding window deduplication & conflict detection (O(1) auxiliary memory)
                    if ts_key in seen_cache:
                        existing_price = seen_cache[ts_key]
                        if abs(existing_price - price) < 1e-4:
                            # Identical duplicate: skip safely
                            continue
                        # Conflicting price at identical timestamp!
                        raise SpotDataConflictError(
                            f"Conflicting spot observations at {ts_key}: prices {[existing_price, price]}. "
                            f"Data integrity requires identical observation consensus."
                        )

                    seen_cache[ts_key] = price
                    if len(seen_cache) > 1000:
                        seen_cache.popitem(last=False)

                    last_seen_ts = raw_ts
                    last_seen_ts_str = ts_key

                    current_batch.append(
                        SpotPointItem(
                            timestamp=ts_key,
                            spot=price,
                            is_point=True
                        )
                    )

                    if len(current_batch) >= batch_size:
                        yield current_batch
                        current_batch = []

        if current_batch:
            yield current_batch

    def get_candles(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        timeframe: str = "1m",
        limit: Optional[int] = None,
        offset: int = 0
    ) -> List[Candle]:
        """
        Returns candles conforming to AlgoSphere's Candle schema.
        Higher-timeframe resampling is strictly anchored per-date to the NSE 09:15 IST session open.
        """
        df = self.load_df(start_date=start_date, end_date=end_date, limit=None)
        if df.is_empty():
            return []

        tf = timeframe.lower()
        if tf in ("1m", "1min"):
            res_df = df.select([
                pl.col("ts"),
                pl.col("spot").cast(pl.Float64).alias("open"),
                pl.col("spot").cast(pl.Float64).alias("high"),
                pl.col("spot").cast(pl.Float64).alias("low"),
                pl.col("spot").cast(pl.Float64).alias("close"),
                pl.lit(0).alias("volume"),
                pl.lit(0).alias("open_interest")
            ])
        else:
            minutes_map = {
                "2m": 2, "3m": 3, "5m": 5, "10m": 10, "15m": 15,
                "30m": 30, "45m": 45, "1h": 60, "4h": 240,
                "1d": 1440, "d": 1440
            }
            interval_min = minutes_map.get(tf, 5)
            if tf in ("1w", "1mo", "1y"):
                interval_min = 1440

            if tf in ("1w", "1mo", "1y"):
                # Vectorized week/month/year anchor resampling in Polars
                trunc_unit = "1w" if tf == "1w" else ("1mo" if tf == "1mo" else "1y")
                res_df = (
                    df.with_columns(
                        pl.col("ts").dt.date().dt.truncate(trunc_unit).alias("bucket_date")
                    )
                    .group_by("bucket_date", maintain_order=True)
                    .agg([
                        pl.col("spot").first().round(2).alias("open"),
                        pl.col("spot").max().round(2).alias("high"),
                        pl.col("spot").min().round(2).alias("low"),
                        pl.col("spot").last().round(2).alias("close"),
                    ])
                    .sort("bucket_date")
                    .with_columns(
                        (pl.col("bucket_date").cast(pl.String) + "T09:15:00").alias("ts_str")
                    )
                )
            elif interval_min >= 1440:
                res_df = (
                    df.with_columns(pl.col("ts").dt.date().alias("bucket_date"))
                    .group_by("bucket_date", maintain_order=True)
                    .agg([
                        pl.col("spot").first().round(2).alias("open"),
                        pl.col("spot").max().round(2).alias("high"),
                        pl.col("spot").min().round(2).alias("low"),
                        pl.col("spot").last().round(2).alias("close"),
                    ])
                    .sort("bucket_date")
                    .with_columns(
                        (pl.col("bucket_date").cast(pl.String) + "T09:15:00").alias("ts_str")
                    )
                )
            else:
                # Vectorized NSE 09:15 IST session-anchored bucket aggregation in Polars
                mod_expr = pl.col("ts").dt.hour().cast(pl.Int32) * 60 + pl.col("ts").dt.minute().cast(pl.Int32)
                b_start_expr = (
                    pl.when(mod_expr >= SESSION_OPEN_MINUTES)
                    .then(SESSION_OPEN_MINUTES + ((mod_expr - SESSION_OPEN_MINUTES) // interval_min) * interval_min)
                    .otherwise((mod_expr // interval_min) * interval_min)
                )
                res_df = (
                    df.with_columns([
                        pl.col("ts").dt.date().alias("bucket_date"),
                        b_start_expr.alias("b_start"),
                    ])
                    .group_by(["bucket_date", "b_start"], maintain_order=True)
                    .agg([
                        pl.col("spot").first().round(2).alias("open"),
                        pl.col("spot").max().round(2).alias("high"),
                        pl.col("spot").min().round(2).alias("low"),
                        pl.col("spot").last().round(2).alias("close"),
                    ])
                    .sort(["bucket_date", "b_start"])
                )

            if offset > 0 and limit:
                res_df = res_df.slice(offset, limit)
            elif limit and limit > 0:
                res_df = res_df.head(limit)
            elif offset > 0:
                res_df = res_df.slice(offset)

            candles: List[Candle] = []
            has_ts_str = "ts_str" in res_df.columns
            for row in res_df.iter_rows(named=True):
                if has_ts_str:
                    ts_formatted = row["ts_str"]
                else:
                    hh, mm = divmod(int(row["b_start"]), 60)
                    ts_formatted = f"{row['bucket_date'].isoformat()}T{hh:02d}:{mm:02d}:00"
                candles.append(
                    Candle(
                        timestamp=ts_formatted,
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=float(row["close"]),
                        volume=0.0,
                        open_interest=None,
                        is_derived=True,
                    )
                )
            return candles

        if offset > 0:
            res_df = res_df.slice(offset, limit)
        elif limit and limit > 0:
            res_df = res_df.head(limit)

        candles: List[Candle] = []
        for row in res_df.iter_rows(named=True):
            ts_val = row["ts"]
            ts_str = ts_val.isoformat() if hasattr(ts_val, "isoformat") else str(ts_val)
            c = Candle(
                timestamp=ts_str,
                open=round(float(row["open"]), 2),
                high=round(float(row["high"]), 2),
                low=round(float(row["low"]), 2),
                close=round(float(row["close"]), 2),
                volume=float(row["volume"]),
                open_interest=float(row["open_interest"]) if row.get("open_interest") is not None else None,
                is_derived=True
            )
            candles.append(c)
        return candles

    def iter_candles(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        timeframe: str = "1m",
        batch_size: int = 5000
    ) -> Iterator[List[Candle]]:
        """Bounded streaming iterator for candles."""
        if batch_size < 1 or batch_size > 100000:
            raise ValueError(f"Invalid batch_size {batch_size}. Expected 1..100,000.")

        tf = timeframe.lower()
        if tf in ("1m", "1min"):
            # Stream 1-minute bars directly from iter_points batches without full table collection
            for point_batch in self.iter_points(start_date=start_date, end_date=end_date, batch_size=batch_size):
                candle_batch = [
                    Candle(
                        timestamp=p.timestamp,
                        open=p.spot,
                        high=p.spot,
                        low=p.spot,
                        close=p.spot,
                        volume=0.0,
                        open_interest=None,
                        is_derived=True
                    )
                    for p in point_batch
                ]
                yield candle_batch
        else:
            minutes_map = {
                "2m": 2, "3m": 3, "5m": 5, "10m": 10, "15m": 15,
                "30m": 30, "45m": 45, "1h": 60, "4h": 240,
                "1d": 1440, "d": 1440
            }
            interval_min = minutes_map.get(tf, 5)
            if tf in ("1w", "1mo", "1y"):
                interval_min = 1440

            # Bounded streaming session-anchored resampling across batches (O(batch_size) memory)
            current_bucket_key: Optional[str] = None
            current_bucket_ts: Optional[str] = None
            cur_open: Optional[float] = None
            cur_high: Optional[float] = None
            cur_low: Optional[float] = None
            cur_close: Optional[float] = None
            current_candle_batch: List[Candle] = []

            for point_batch in self.iter_points(start_date=start_date, end_date=end_date, batch_size=batch_size):
                for p in point_batch:
                    ts_str = p.timestamp
                    try:
                        dt = datetime.fromisoformat(ts_str)
                    except Exception:
                        dt = datetime.strptime(ts_str[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")

                    date_str = dt.strftime("%Y-%m-%d")
                    if tf in ("1w", "1mo", "1y"):
                        start = dt - timedelta(days=dt.weekday()) if tf == "1w" else (dt.replace(day=1) if tf == "1mo" else dt.replace(month=1, day=1))
                        bucket_key = start.strftime("%Y-%m-%d")
                        bucket_ts = f"{bucket_key}T09:15:00"
                    elif interval_min >= 1440:
                        bucket_key = date_str
                        bucket_ts = f"{date_str}T09:15:00"
                    else:
                        mod = dt.hour * 60 + dt.minute
                        if mod >= SESSION_OPEN_MINUTES:
                            b_idx = (mod - SESSION_OPEN_MINUTES) // interval_min
                            b_start = SESSION_OPEN_MINUTES + (b_idx * interval_min)
                        else:
                            b_idx = mod // interval_min
                            b_start = b_idx * interval_min
                        hh, mm = divmod(b_start, 60)
                        bucket_key = f"{date_str} {hh:02d}:{mm:02d}:00"
                        bucket_ts = f"{date_str}T{hh:02d}:{mm:02d}:00"

                    if bucket_key == current_bucket_key:
                        cur_high = max(cur_high, p.spot)
                        cur_low = min(cur_low, p.spot)
                        cur_close = p.spot
                    else:
                        if current_bucket_key is not None:
                            # Emit completed candle
                            current_candle_batch.append(
                                Candle(
                                    timestamp=current_bucket_ts,
                                    open=cur_open,
                                    high=cur_high,
                                    low=cur_low,
                                    close=cur_close,
                                    volume=0.0,
                                    open_interest=None,
                                    is_derived=True
                                )
                            )
                            if len(current_candle_batch) >= batch_size:
                                yield current_candle_batch
                                current_candle_batch = []

                        current_bucket_key = bucket_key
                        current_bucket_ts = bucket_ts
                        cur_open = p.spot
                        cur_high = p.spot
                        cur_low = p.spot
                        cur_close = p.spot

            if current_bucket_key is not None:
                current_candle_batch.append(
                    Candle(
                        timestamp=current_bucket_ts,
                        open=cur_open,
                        high=cur_high,
                        low=cur_low,
                        close=cur_close,
                        volume=0.0,
                        open_interest=None,
                        is_derived=True
                    )
                )

            if current_candle_batch:
                yield current_candle_batch
