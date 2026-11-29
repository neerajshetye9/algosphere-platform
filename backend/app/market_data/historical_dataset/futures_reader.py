import os
import glob
from typing import List, Optional, Tuple
from datetime import datetime, date
import polars as pl
from backend.app.market_data.historical_dataset.schemas import FuturesBarItem

FUTURES_COLUMNS = ["ts", "symbol", "expiry", "open", "high", "low", "close", "volume", "oi"]

class HistoricalFuturesReader:
    def __init__(self, root: str, underlying: str = "NIFTY"):
        self.root = root
        self.underlying = underlying.upper()
        self.fut_dir = os.path.join(root, "futures", f"underlying={self.underlying}")
        self.fut_glob = os.path.join(self.fut_dir, "futures_1min_*.parquet")

    @property
    def is_available(self) -> bool:
        return len(glob.glob(self.fut_glob)) > 0

    def get_expiries(self) -> List[date]:
        if not self.is_available:
            return []
        lf = pl.scan_parquet(self.fut_glob)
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
        if not self.is_available:
            return []

        lf = pl.scan_parquet(self.fut_glob).select(FUTURES_COLUMNS)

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

        lf = lf.sort(["ts", "expiry"])
        if offset > 0 and limit:
            lf = lf.slice(offset, limit)
        elif limit and limit > 0:
            lf = lf.head(limit)

        df = lf.collect()
        if df.is_empty():
            return []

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
