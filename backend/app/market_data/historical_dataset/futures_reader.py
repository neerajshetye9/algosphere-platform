import os
import glob
from typing import List, Optional, Tuple, Union, Iterator
from collections import OrderedDict
from datetime import datetime, date
import polars as pl
import pyarrow.parquet as pq
from backend.app.market_data.historical_dataset.schemas import FuturesBarItem
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery, DatasetRoot
from backend.app.core.logging import logger

FUTURES_COLUMNS = ["ts", "symbol", "expiry", "open", "high", "low", "close", "volume", "oi"]

class FuturesDataConflictError(ValueError):
    """Raised when conflicting futures observations exist for the same contract at the exact same timestamp."""
    pass


class HistoricalFuturesReader:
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
        self.fut_dir = self.storage.join(self.root, "futures", f"underlying={self.underlying}")
        self.fut_glob = self.storage.join(self.fut_dir, "futures_1min_*.parquet")

    def _get_futures_files(self) -> List[str]:
        """
        Resolves existing futures parquet files across discovered roots.
        Distinct files sharing a basename are NOT discarded.
        Identical replica files across roots are deduplicated.
        Files are ordered chronologically across roots.
        """
        seen_realpaths = set()
        seen_fingerprints = set()
        files = []
        def root_sort_key(r: DatasetRoot):
            years = r.get_years(self.underlying)
            return (min(years) if years else 9999, r.name)
        matching_roots = sorted(self.discovery.get_roots_for_underlying(self.underlying), key=root_sort_key)
        for r in matching_roots:
            pattern = r.get_futures_glob(self.underlying)
            for f in sorted(r.storage.glob_pattern(pattern)):
                rp = f if r.storage.is_s3 else os.path.realpath(f)
                if rp in seen_realpaths:
                    continue
                seen_realpaths.add(rp)

                try:
                    fsize = r.storage.file_size(f)
                    pf = r.storage.open_parquet(f)
                    min_ts = None
                    max_ts = None
                    if pf.num_row_groups > 0:
                        rg0 = pf.metadata.row_group(0)
                        rgN = pf.metadata.row_group(pf.num_row_groups - 1)
                        for c in range(rg0.num_columns):
                            col = rg0.column(c)
                            if col.path_in_schema == "ts" and col.statistics and col.statistics.has_min_max:
                                min_ts = str(col.statistics.min)
                                break
                        for c in range(rgN.num_columns):
                            col = rgN.column(c)
                            if col.path_in_schema == "ts" and col.statistics and col.statistics.has_min_max:
                                max_ts = str(col.statistics.max)
                                break
                    fingerprint = (fsize, pf.metadata.num_rows if pf.metadata else None, min_ts, max_ts)
                    if fingerprint in seen_fingerprints:
                        continue
                    seen_fingerprints.add(fingerprint)
                except Exception:
                    pass

                files.append(f)

        # Fallback to direct directory glob
        if not files:
            for f in sorted(self.storage.glob_pattern(self.fut_glob)):
                rp = f if self.storage.is_s3 else os.path.realpath(f)
                if rp not in seen_realpaths:
                    seen_realpaths.add(rp)
                    files.append(f)
        return files

    @property
    def is_available(self) -> bool:
        return len(self._get_futures_files()) > 0

    def get_expiries(self) -> List[date]:
        files = self._get_futures_files()
        if not files:
            return []
        lf = self.storage.scan_parquet(files)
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

        lf = self.storage.scan_parquet(files).select(FUTURES_COLUMNS)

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

        # Detect conflicts across roots on (symbol, expiry, ts) across complete observations
        dups = df.filter(pl.struct(["ts", "expiry", "symbol"]).is_duplicated())
        if not dups.is_empty():
            obs_cols = ["open", "high", "low", "close", "volume", "oi"]
            conflicts = (
                dups.group_by(["ts", "expiry", "symbol"])
                .agg([pl.col(c).n_unique().alias(f"u_{c}") for c in obs_cols])
                .filter(
                    (pl.col("u_open") > 1) | (pl.col("u_high") > 1) | (pl.col("u_low") > 1) |
                    (pl.col("u_close") > 1) | (pl.col("u_volume") > 1) | (pl.col("u_oi") > 1)
                )
            )
            if not conflicts.is_empty():
                first_c = conflicts.row(0, named=True)
                diff_fields = [c for c in obs_cols if first_c[f"u_{c}"] > 1]
                raise FuturesDataConflictError(
                    f"Conflicting futures observation for contract {first_c['symbol']} "
                    f"expiring {first_c['expiry']} at {first_c['ts']}: discrepancy in {diff_fields}."
                )

        # Deduplicate identical records deterministically
        df = df.unique(subset=["ts", "expiry", "symbol"], keep="first").sort(["ts", "expiry"])

        if offset > 0 and limit:
            df = df.slice(offset, limit)
        elif limit and limit > 0:
            df = df.head(limit)
        elif offset > 0:
            df = df.slice(offset)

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

    # Convenience alias matching spot reader interface
    load_df = load_futures

    def iter_futures(
        self,
        expiry: Optional[date] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        batch_size: int = 5000
    ) -> Iterator[List[FuturesBarItem]]:
        """
        Bounded streaming batch iterator for futures bars.
        Streams partition by partition / row-group by row-group without full table collection.
        """
        if batch_size < 1 or batch_size > 100000:
            raise ValueError(f"Invalid batch_size {batch_size}. Expected 1..100,000.")

        files = self._get_futures_files()
        if not files:
            return

        s_d = datetime.strptime(start_date[:10], "%Y-%m-%d").date() if start_date else None
        e_d = datetime.strptime(end_date[:10], "%Y-%m-%d").date() if end_date else None

        seen_cache: OrderedDict[Tuple[str, str, str], Tuple[float, float, float, float, int, int]] = OrderedDict()
        last_seen_ts_per_contract: OrderedDict[Tuple[str, str], Tuple[Any, str]] = OrderedDict()
        current_batch: List[FuturesBarItem] = []

        for f in files:
            pf = self.storage.open_parquet(f)
            for rg_idx in range(pf.num_row_groups):
                # Row-group statistics pruning for ts date window
                if s_d or e_d:
                    rg_meta = pf.metadata.row_group(rg_idx)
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
                tbl = pf.read_row_group(rg_idx, columns=FUTURES_COLUMNS)
                ts_col = tbl.column("ts")
                sym_col = tbl.column("symbol")
                exp_col = tbl.column("expiry")
                o_col = tbl.column("open")
                h_col = tbl.column("high")
                l_col = tbl.column("low")
                c_col = tbl.column("close")
                v_col = tbl.column("volume")
                oi_col = tbl.column("oi")

                for i in range(tbl.num_rows):
                    raw_ts = ts_col[i].as_py()
                    if raw_ts is None:
                        continue

                    row_date = raw_ts.date() if hasattr(raw_ts, "date") else None
                    if s_d and row_date and row_date < s_d:
                        continue
                    if e_d and row_date and row_date > e_d:
                        continue

                    raw_exp = exp_col[i].as_py()
                    if expiry is not None and raw_exp != expiry:
                        continue

                    sym_val = str(sym_col[i].as_py())
                    exp_str = raw_exp.isoformat() if hasattr(raw_exp, "isoformat") else str(raw_exp)
                    ts_str = raw_ts.isoformat() if hasattr(raw_ts, "isoformat") else str(raw_ts)

                    o_val = round(float(o_col[i].as_py()), 2)
                    h_val = round(float(h_col[i].as_py()), 2)
                    l_val = round(float(l_col[i].as_py()), 2)
                    c_val = round(float(c_col[i].as_py()), 2)
                    v_val = int(v_col[i].as_py() or 0)
                    oi_val = int(oi_col[i].as_py() or 0)

                    current_obs = (o_val, h_val, l_val, c_val, v_val, oi_val)
                    dedup_key = (ts_str, sym_val, exp_str)
                    contract_key = (sym_val, exp_str)

                    # Monotonic stream order check per contract:
                    # In a chronological stream (t_k >= t_{k-1}), duplicates are guaranteed to be adjacent.
                    # Out-of-order timestamps cannot sneak duplicates past the bounded 1,000-key window.
                    if contract_key in last_seen_ts_per_contract:
                        last_ts, last_ts_str = last_seen_ts_per_contract[contract_key]
                        if raw_ts < last_ts:
                            raise FuturesDataConflictError(
                                f"Non-monotonic or out-of-order futures timestamp detected for contract {sym_val} ({exp_str}): "
                                f"{ts_str} appeared after {last_ts_str}."
                            )
                    last_seen_ts_per_contract[contract_key] = (raw_ts, ts_str)
                    if len(last_seen_ts_per_contract) > 1000:
                        last_seen_ts_per_contract.popitem(last=False)

                    # Bounded sliding window deduplication & full-observation conflict detection (O(1) memory)
                    if dedup_key in seen_cache:
                        existing_obs = seen_cache[dedup_key]
                        if existing_obs == current_obs:
                            continue
                        fields = ["open", "high", "low", "close", "volume", "oi"]
                        diffs = [fields[k] for k in range(len(fields)) if existing_obs[k] != current_obs[k]]
                        raise FuturesDataConflictError(
                            f"Conflicting futures observation for contract {sym_val} expiring {exp_str} at {ts_str}: "
                            f"discrepancy in {diffs} (existing: {existing_obs}, incoming: {current_obs})."
                        )

                    seen_cache[dedup_key] = current_obs
                    if len(seen_cache) > 1000:
                        seen_cache.popitem(last=False)

                    item = FuturesBarItem(
                        timestamp=ts_str,
                        symbol=sym_val,
                        expiry=exp_str,
                        open=o_val,
                        high=h_val,
                        low=l_val,
                        close=c_val,
                        volume=v_val,
                        oi=oi_val
                    )
                    current_batch.append(item)

                    if len(current_batch) >= batch_size:
                        yield current_batch
                        current_batch = []

        if current_batch:
            yield current_batch
