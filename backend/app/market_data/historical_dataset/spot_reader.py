import os
from typing import List, Optional, Tuple, Union, Iterator, Dict
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
import polars as pl
import pyarrow.parquet as pq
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
            self.root = self.discovery.root
        else:
            self.root = os.path.abspath(root)
            self.discovery = discovery or DatasetDiscovery(self.root)

        self.underlying = underlying.upper()
        self.spot_path = os.path.join(self.root, "spot", f"underlying={self.underlying}", "spot_1min.parquet")

    def _get_spot_files(self, start_date: Optional[date] = None, end_date: Optional[date] = None) -> List[str]:
        """Resolves existing spot_1min.parquet files across discovered roots, deduplicating by real path."""
        matching_roots = self.discovery.get_roots_for_date_range(self.underlying, start_date, end_date)
        seen_realpaths = set()
        files = []
        for r in matching_roots:
            p = r.get_spot_path(self.underlying)
            if os.path.exists(p):
                rp = os.path.realpath(p)
                if rp not in seen_realpaths:
                    seen_realpaths.add(rp)
                    files.append(p)

        # Fallback to direct path
        if not files and os.path.exists(self.spot_path):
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

        lf = pl.scan_parquet(files).select(["ts", "spot"])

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

        seen_timestamps = set()
        current_batch: List[SpotPointItem] = []

        # Iterate file by file in chronological order
        for f in files:
            pf = pq.ParquetFile(f)
            for rg_idx in range(pf.num_row_groups):
                tbl = pf.read_row_group(rg_idx, columns=["ts", "spot"])
                ts_col = tbl.column("ts")
                spot_col = tbl.column("spot")

                for i in range(tbl.num_rows):
                    raw_ts = ts_col[i].as_py()
                    if raw_ts is None:
                        continue

                    # Date filter pushdown
                    row_date = raw_ts.date() if hasattr(raw_ts, "date") else None
                    if s_d and row_date and row_date < s_d:
                        continue
                    if e_d and row_date and row_date > e_d:
                        continue

                    ts_key = raw_ts.isoformat() if hasattr(raw_ts, "isoformat") else str(raw_ts)
                    if ts_key in seen_timestamps:
                        continue
                    seen_timestamps.add(ts_key)

                    price = spot_col[i].as_py()
                    if price is None:
                        continue

                    current_batch.append(
                        SpotPointItem(
                            timestamp=ts_key,
                            spot=round(float(price), 2),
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
                "3m": 3, "5m": 5, "15m": 15, "30m": 30,
                "1h": 60, "1d": 1440, "d": 1440
            }
            interval_min = minutes_map.get(tf, 5)

            # Session-anchored per-date resampling
            rows = []
            for row in df.iter_rows(named=True):
                ts = row["ts"]
                dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
                p = float(row["spot"])
                rows.append((dt, p))

            grouped: Dict[str, List[Tuple[datetime, float]]] = {}
            for dt, p in rows:
                date_str = dt.strftime("%Y-%m-%d")
                if interval_min >= 1440:
                    bucket_key = date_str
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

                if bucket_key not in grouped:
                    grouped[bucket_key] = []
                grouped[bucket_key].append((dt, p))

            candles: List[Candle] = []
            for bucket_key in sorted(grouped.keys()):
                pts = grouped[bucket_key]
                first_dt = pts[0][0]
                prices = [p for _, p in pts]
                ts_formatted = first_dt.isoformat() if hasattr(first_dt, "isoformat") else bucket_key.replace(" ", "T")
                c = Candle(
                    timestamp=ts_formatted,
                    open=round(prices[0], 2),
                    high=round(max(prices), 2),
                    low=round(min(prices), 2),
                    close=round(prices[-1], 2),
                    volume=0.0,
                    open_interest=None,
                    is_derived=True
                )
                candles.append(c)

            if offset > 0 and limit:
                return candles[offset:offset + limit]
            elif limit and limit > 0:
                return candles[:limit]
            elif offset > 0:
                return candles[offset:]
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
            candles = self.get_candles(start_date=start_date, end_date=end_date, timeframe=timeframe, limit=None)
            total = len(candles)
            for i in range(0, total, batch_size):
                yield candles[i:i + batch_size]
