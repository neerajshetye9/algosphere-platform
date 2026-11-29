import os
from typing import List, Optional, Tuple, Union, Iterator
from datetime import datetime, date, timedelta
import polars as pl
from backend.app.schemas.schemas import Candle
from backend.app.market_data.historical_dataset.schemas import SpotPointItem, SpotCandleItem
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery, DatasetRoot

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
        # Default single-root path fallback
        self.spot_path = os.path.join(self.root, "spot", f"underlying={self.underlying}", "spot_1min.parquet")

    def _get_spot_files(self, start_date: Optional[date] = None, end_date: Optional[date] = None) -> List[str]:
        """Resolves existing spot_1min.parquet files across discovered roots."""
        matching_roots = self.discovery.get_roots_for_date_range(self.underlying, start_date, end_date)
        files = []
        for r in matching_roots:
            p = r.get_spot_path(self.underlying)
            if os.path.exists(p) and p not in files:
                files.append(p)

        # Fallback to direct path if no roots found via discovery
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

        # Lazy scan parquet across all matching files
        lf = pl.scan_parquet(files).select(["ts", "spot"])

        if single_date is not None:
            lf = lf.filter(pl.col("ts").dt.date() == single_date)
        else:
            if s_d:
                lf = lf.filter(pl.col("ts").dt.date() >= s_d)
            if e_d:
                lf = lf.filter(pl.col("ts").dt.date() <= e_d)

        # If bounded query on single file without date filters, slice lazily
        if not start_date and not end_date and single_date is None and len(files) == 1 and limit and limit > 0:
            lf = lf.sort("ts").slice(offset, limit)
        else:
            lf = lf.sort("ts")

        df = lf.collect()
        if df.is_empty():
            return df

        # Deduplicate on timestamp across potential multiple root files
        df = df.unique(subset=["ts"], keep="last").sort("ts")
        if offset > 0 and (start_date or end_date or single_date or len(files) > 1):
            df = df.slice(offset, limit)
        elif limit and limit > 0 and (start_date or end_date or single_date or len(files) > 1):
            df = df.head(limit)
        return df

    def get_points(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: Optional[int] = 500,
        offset: int = 0
    ) -> List[SpotPointItem]:
        """
        Case B: Exposes true index-level observations as a pure timestamp/price series,
        without synthetic OHLC projection.
        """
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
        """Streaming batch generator for research and backtesting."""
        df = self.load_df(start_date=start_date, end_date=end_date, limit=None, offset=0)
        if df.is_empty():
            return

        total = len(df)
        for i in range(0, total, batch_size):
            chunk = df.slice(i, batch_size)
            batch: List[SpotPointItem] = []
            for row in chunk.iter_rows(named=True):
                ts_val = row["ts"]
                ts_str = ts_val.isoformat() if hasattr(ts_val, "isoformat") else str(ts_val)
                batch.append(
                    SpotPointItem(
                        timestamp=ts_str,
                        spot=round(float(row["spot"]), 2),
                        is_point=True
                    )
                )
            yield batch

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
        Note: The underlying historical dataset provides index-level spot points rather than
        exchange trade ticks. 1-minute bars represent flat synthetic OHLC (open=high=low=close=spot)
        and are explicitly tagged with is_derived=True. Higher timeframes are resampled across the window.
        """
        df = self.load_df(start_date=start_date, end_date=end_date, limit=None)
        if df.is_empty():
            return []

        tf = timeframe.lower()
        if tf == "1m":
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
            interval_map = {
                "5m": "5m",
                "15m": "15m",
                "30m": "30m",
                "1h": "1h",
                "60m": "1h",
                "1d": "1d",
                "d": "1d"
            }
            resample_rule = interval_map.get(tf, "5m")

            if resample_rule == "1d":
                res_df = (
                    df.group_by_dynamic("ts", every="1d")
                    .agg([
                        pl.col("spot").first().cast(pl.Float64).alias("open"),
                        pl.col("spot").max().cast(pl.Float64).alias("high"),
                        pl.col("spot").min().cast(pl.Float64).alias("low"),
                        pl.col("spot").last().cast(pl.Float64).alias("close"),
                        pl.lit(0).alias("volume"),
                        pl.lit(0).alias("open_interest")
                    ])
                    .sort("ts")
                )
            else:
                res_df = (
                    df.group_by_dynamic("ts", every=resample_rule, offset="15m")
                    .agg([
                        pl.col("spot").first().cast(pl.Float64).alias("open"),
                        pl.col("spot").max().cast(pl.Float64).alias("high"),
                        pl.col("spot").min().cast(pl.Float64).alias("low"),
                        pl.col("spot").last().cast(pl.Float64).alias("close"),
                        pl.lit(0).alias("volume"),
                        pl.lit(0).alias("open_interest")
                    ])
                    .sort("ts")
                )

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
                is_derived=True  # Explicitly identified as derived/synthetic flat OHLC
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
        """Streaming batch generator for candles."""
        candles = self.get_candles(start_date=start_date, end_date=end_date, timeframe=timeframe, limit=None)
        total = len(candles)
        for i in range(0, total, batch_size):
            yield candles[i:i + batch_size]
