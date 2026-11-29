import os
import glob
from typing import List, Optional, Tuple, Union, Iterator
from datetime import datetime, date
import polars as pl
from backend.app.market_data.historical_dataset.schemas import FuturesBarItem
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery, DatasetRoot

FUTURES_COLUMNS = ["ts", "symbol", "expiry", "open", "high", "low", "close", "volume", "oi"]

class HistoricalFuturesReader:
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
        self.fut_dir = os.path.join(self.root, "futures", f"underlying={self.underlying}")
        self.fut_glob = os.path.join(self.fut_dir, "futures_1min_*.parquet")

    def _get_futures_files(self) -> List[str]:
        """Resolves existing futures parquet files across discovered roots, deduplicating by basename."""
        seen_basenames = set()
        files = []
        matching_roots = self.discovery.get_roots_for_underlying(self.underlying)
        for r in matching_roots:
            pattern = r.get_futures_glob(self.underlying)
            for f in sorted(glob.glob(pattern)):
                bname = os.path.basename(f)
                if bname not in seen_basenames:
                    seen_basenames.add(bname)
                    files.append(f)

        # Fallback to direct directory glob if no roots found via discovery
        if not files:
            files = sorted(glob.glob(self.fut_glob))
        return files

    @property
    def is_available(self) -> bool:
        return len(self._get_futures_files()) > 0

    def get_expiries(self) -> List[date]:
        files = self._get_futures_files()
        if not files:
            return []
        lf = pl.scan_parquet(files)
        expiries = (
            lf.select("expiry")
            .unique()
            .collect()
            .get_column("expiry")
            .sort()
            .to_list()
        )
        return expiries

    def load_futures(
        self,
        expiry: Optional[date] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        single_date: Optional[date] = None,
        limit: Optional[int] = 500,
        offset: int = 0
    ) -> List[FuturesBarItem]:
        files = self._get_futures_files()
        if not files:
            return []

        lf = pl.scan_parquet(files).select(FUTURES_COLUMNS)

        if expiry is not None:
            lf = lf.filter(pl.col("expiry") == expiry)

        if single_date is not None:
            lf = lf.filter(pl.col("ts").dt.date() == single_date)
        else:
            if start_date:
                s_d = datetime.strptime(start_date[:10], "%Y-%m-%d").date()
                lf = lf.filter(pl.col("ts").dt.date() >= s_d)
            if end_date:
                e_d = datetime.strptime(end_date[:10], "%Y-%m-%d").date()
                lf = lf.filter(pl.col("ts").dt.date() <= e_d)

        # Order and collect LazyFrame
        lf = lf.sort(["ts", "expiry"])
        df = lf.collect()
        if df.is_empty():
            return []

        # Deduplicate across files
        df = df.unique(subset=["ts", "expiry", "symbol"], keep="last").sort(["ts", "expiry"])

        if offset > 0 and limit:
            df = df.slice(offset, limit)
        elif limit and limit > 0:
            df = df.head(limit)

        items: List[FuturesBarItem] = []
        for row in df.iter_rows(named=True):
            ts_val = row["ts"]
            ts_str = ts_val.isoformat() if hasattr(ts_val, "isoformat") else str(ts_val)
            exp_val = row["expiry"]
            exp_str = exp_val.isoformat() if hasattr(exp_val, "isoformat") else str(exp_val)

            item = FuturesBarItem(
                timestamp=ts_str,
                symbol=str(row["symbol"]),
                expiry=exp_str,
                open=round(float(row["open"]), 2),
                high=round(float(row["high"]), 2),
                low=round(float(row["low"]), 2),
                close=round(float(row["close"]), 2),
                volume=int(row["volume"]),
                oi=int(row["oi"])
            )
            items.append(item)

        return items

    def iter_futures(
        self,
        expiry: Optional[date] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        batch_size: int = 5000
    ) -> Iterator[List[FuturesBarItem]]:
        """Streaming batch generator for futures bars."""
        items = self.load_futures(expiry=expiry, start_date=start_date, end_date=end_date, limit=None, offset=0)
        total = len(items)
        for i in range(0, total, batch_size):
            yield items[i:i + batch_size]
