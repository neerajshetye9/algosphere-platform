import os
import re
import glob
from typing import List, Optional, Tuple, Dict, Any, Union, Iterator
from collections import OrderedDict
from datetime import datetime, date
import polars as pl
import pyarrow.parquet as pq
from backend.app.market_data.historical_dataset.schemas import (
    OptionContractBar,
    OptionChainItem,
    OptionChainResponse,
    StraddleBar,
    ExpiryDepthItem,
    Greeks
)
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery, DatasetRoot, DatasetConflictError

DERIVED = {
    "moneyness": (("strike", "forward"), lambda: pl.col("strike") / pl.col("forward")),
    "basis": (("forward", "spot"), lambda: pl.col("forward") - pl.col("spot")),
    "fut_basis": (("forward", "fut_price"), lambda: pl.col("forward") - pl.col("fut_price")),
}

TIME_REGEX = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

def _with_derived(lf: pl.LazyFrame) -> pl.LazyFrame:
    have = set(lf.collect_schema().names())
    add = [
        expr().alias(name)
        for name, (needs, expr) in DERIVED.items()
        if name not in have and set(needs) <= have
    ]
    return lf.with_columns(add) if add else lf

class HistoricalOptionsReader:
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
        self.opt_dir = self.storage.join(self.root, "options", f"underlying={self.underlying}")
        self.opt_glob = self.storage.join(self.opt_dir, "year=*", "month=*", "part.parquet")

    def _get_options_files(self) -> List[str]:
        """Resolves all part.parquet files across discovered roots, deduplicating identical keys/paths."""
        seen_realpaths = set()
        files = []
        matching_roots = self.discovery.get_roots_for_underlying(self.underlying)
        for r in matching_roots:
            for f in r.storage.glob_pattern(r.get_options_glob(self.underlying)):
                rp = f if r.storage.is_s3 else os.path.realpath(f)
                if rp not in seen_realpaths:
                    seen_realpaths.add(rp)
                    files.append(f)
        if not files:
            for f in self.storage.glob_pattern(self.opt_glob):
                rp = f if self.storage.is_s3 else os.path.realpath(f)
                if rp not in seen_realpaths:
                    seen_realpaths.add(rp)
                    files.append(f)
        return sorted(files)

    @property
    def is_available(self) -> bool:
        return len(self._get_options_files()) > 0

    def lazy_scan(self) -> pl.LazyFrame:
        """Whole-underlying lazy scan across all discovered roots with Hive partitioning pruning."""
        files = self._get_options_files()
        if not files:
            return pl.LazyFrame()
        return _with_derived(self.storage.scan_parquet(files, hive_partitioning=True))

    def _month_file(self, d: date) -> Optional[str]:
        """
        Resolves exact partition file for the given date's year and month.
        Raises DatasetConflictError if multiple roots ambiguously define the same partition.
        """
        root = self.discovery.get_root_for_year(self.underlying, d.year, month=d.month)
        if root:
            p = root.storage.join(
                root.root_path,
                "options",
                f"underlying={self.underlying}",
                f"year={d.year}",
                f"month={d.month:02d}",
                "part.parquet"
            )
            if root.storage.exists(p):
                return p

        # Fallback to direct path
        p = self.storage.join(
            self.opt_dir,
            f"year={d.year}",
            f"month={d.month:02d}",
            "part.parquet"
        )
        return p if self.storage.exists(p) else None

    def _month_glob(self, d: date) -> str:
        mf = self._month_file(d)
        if mf:
            return mf
        return self.storage.join(
            self.opt_dir,
            f"year={d.year}",
            f"month={d.month:02d}",
            "part.parquet"
        )

    # ---------------------------------------------------------------- Discovery / Index
    def get_trading_days(self) -> List[date]:
        files = self._get_options_files()
        if not files:
            return []
        days = (
            self.storage.scan_parquet(files)
            .select("date")
            .unique()
            .collect()
            .get_column("date")
            .sort()
            .to_list()
        )
        return days

    def get_expiries(self) -> List[date]:
        files = self._get_options_files()
        if not files:
            return []
        e = (
            self.storage.scan_parquet(files)
            .select("expiry")
            .unique()
            .collect()
            .get_column("expiry")
            .sort()
            .to_list()
        )
        return e

    def get_monthly_expiries(self) -> List[date]:
        """Last expiry in each calendar month."""
        per: Dict[Tuple[int, int], date] = {}
        for e in self.get_expiries():
            k = (e.year, e.month)
            if k not in per or e > per[k]:
                per[k] = e
        return sorted(per.values())

    def get_strikes(self, d: date, expiry: Optional[date] = None) -> List[float]:
        mf = self._month_file(d)
        if not mf or not self.storage.exists(mf):
            return []
        cols = ["date", "strike"] + (["expiry"] if expiry is not None else [])
        q = self.storage.scan_parquet(mf).select(cols).filter(pl.col("date") == d)
        if expiry is not None:
            q = q.filter(pl.col("expiry") == expiry)
        res = q.select("strike").unique().collect().get_column("strike").sort().to_list()
        return [float(x) for x in res]

    # ---------------------------------------------------------------- Contract bars
    def get_contract_bars(
        self,
        d: date,
        expiry: date,
        strike: float,
        right: str,
        limit: Optional[int] = 500,
        offset: int = 0
    ) -> List[OptionContractBar]:
        r_clean = right.strip().upper()
        if r_clean not in ("CE", "PE"):
            raise ValueError(f"Invalid option right '{right}'. Expected 'CE' or 'PE'.")
        if strike <= 0:
            raise ValueError(f"Invalid strike price {strike}. Must be positive.")

        mf = self._month_file(d)
        if not mf or not self.storage.exists(mf):
            return []

        q = (
            self.storage.scan_parquet(mf)
            .filter(
                (pl.col("date") == d)
                & (pl.col("expiry") == expiry)
                & (pl.col("strike") == strike)
                & (pl.col("right") == r_clean)
            )
        )
        q = _with_derived(q).sort("ts")
        if offset > 0 and limit:
            q = q.slice(offset, limit)
        elif limit and limit > 0:
            q = q.head(limit)
        elif offset > 0:
            q = q.slice(offset)

        df = q.collect()
        if df.is_empty():
            return []

        return self._rows_to_bars(df)

    def get_contract_bars_range(
        self,
        expiry: date,
        strike: float,
        right: str,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        limit: Optional[int] = 500,
        offset: int = 0
    ) -> List[OptionContractBar]:
        r_clean = right.strip().upper()
        if r_clean not in ("CE", "PE"):
            raise ValueError(f"Invalid option right '{right}'. Expected 'CE' or 'PE'.")
        if strike <= 0:
            raise ValueError(f"Invalid strike price {strike}. Must be positive.")

        matching_roots = self.discovery.get_roots_for_date_range(self.underlying, start_date, end_date)
        candidate_files = []
        for r in matching_roots:
            for y, m in r.discover_partitions(self.underlying):
                if start_date and (y < start_date.year or (y == start_date.year and m < start_date.month)):
                    continue
                if end_date and (y > end_date.year or (y == end_date.year and m > end_date.month)):
                    continue
                p = r.storage.join(
                    r.root_path,
                    "options",
                    f"underlying={self.underlying}",
                    f"year={y}",
                    f"month={m:02d}",
                    "part.parquet"
                )
                if r.storage.exists(p):
                    candidate_files.append(p)

        if not candidate_files:
            return []

        q = (
            self.storage.scan_parquet(candidate_files)
            .filter(
                (pl.col("expiry") == expiry)
                & (pl.col("strike") == strike)
                & (pl.col("right") == r_clean)
            )
        )
        if start_date:
            q = q.filter(pl.col("date") >= start_date)
        if end_date:
            q = q.filter(pl.col("date") <= end_date)

        q = _with_derived(q).sort("ts")
        if offset > 0 and limit:
            q = q.slice(offset, limit)
        elif limit and limit > 0:
            q = q.head(limit)
        elif offset > 0:
            q = q.slice(offset)

        df = q.collect()
        if df.is_empty():
            return []

        return self._rows_to_bars(df)

    def iter_contract_bars(
        self,
        expiry: date,
        strike: float,
        right: str,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        batch_size: int = 5000
    ) -> Iterator[List[OptionContractBar]]:
        """
        Bounded streaming batch iterator for option contract bars.
        Processes partition files one by one chronologically without eagerly reading all multi-year data.
        """
        if batch_size < 1 or batch_size > 100000:
            raise ValueError(f"Invalid batch_size {batch_size}. Expected 1..100,000.")

        r_clean = right.strip().upper()
        if r_clean not in ("CE", "PE"):
            raise ValueError(f"Invalid option right '{right}'. Expected 'CE' or 'PE'.")
        if strike <= 0:
            raise ValueError(f"Invalid strike price {strike}. Must be positive.")

        matching_roots = self.discovery.get_roots_for_date_range(self.underlying, start_date, end_date)
        def root_sort_key(r: DatasetRoot):
            years = r.get_years(self.underlying)
            return (min(years) if years else 9999, r.name)
        matching_roots = sorted(matching_roots, key=root_sort_key)

        # Collect relevant partition files sorted chronologically, deduplicating by real path
        candidate_files = []
        seen_realpaths = set()
        for r in matching_roots:
            for y, m in r.discover_partitions(self.underlying):
                if start_date and (y < start_date.year or (y == start_date.year and m < start_date.month)):
                    continue
                if end_date and (y > end_date.year or (y == end_date.year and m > end_date.month)):
                    continue
                p = r.storage.join(
                    r.root_path,
                    "options",
                    f"underlying={self.underlying}",
                    f"year={y}",
                    f"month={m:02d}",
                    "part.parquet"
                )
                if r.storage.exists(p):
                    rp = p if r.storage.is_s3 else os.path.realpath(p)
                    if rp not in seen_realpaths:
                        seen_realpaths.add(rp)
                        candidate_files.append((y, m, p))

        candidate_files.sort(key=lambda t: (t[0], t[1]))
        current_batch: List[OptionContractBar] = []
        seen_cache: OrderedDict[str, float] = OrderedDict()

        for _, _, p in candidate_files:
            q = (
                self.storage.scan_parquet(p)
                .filter(
                    (pl.col("expiry") == expiry)
                    & (pl.col("strike") == strike)
                    & (pl.col("right") == r_clean)
                )
            )
            if start_date:
                q = q.filter(pl.col("date") >= start_date)
            if end_date:
                q = q.filter(pl.col("date") <= end_date)

            df = _with_derived(q).sort("ts").collect()
            if df.is_empty():
                continue

            bars = self._rows_to_bars(df)
            for bar in bars:
                # Bounded sliding window deduplication across partition boundary
                if bar.timestamp in seen_cache:
                    continue
                seen_cache[bar.timestamp] = bar.close
                if len(seen_cache) > 1000:
                    seen_cache.popitem(last=False)

                current_batch.append(bar)
                if len(current_batch) >= batch_size:
                    yield current_batch
                    current_batch = []

        if current_batch:
            yield current_batch

    def _rows_to_bars(self, df: pl.DataFrame) -> List[OptionContractBar]:
        bars: List[OptionContractBar] = []
        for row in df.iter_rows(named=True):
            ts_val = row["ts"]
            ts_str = ts_val.isoformat() if hasattr(ts_val, "isoformat") else str(ts_val)
            date_val = row["date"]
            date_str = date_val.isoformat() if hasattr(date_val, "isoformat") else str(date_val)
            exp_val = row["expiry"]
            exp_str = exp_val.isoformat() if hasattr(exp_val, "isoformat") else str(exp_val)

            def clean_float(val):
                if val is None:
                    return None
                try:
                    f = float(val)
                    import math
                    return None if math.isnan(f) else round(f, 6)
                except Exception:
                    return None

            greeks = Greeks(
                iv=clean_float(row.get("iv")),
                delta=clean_float(row.get("delta")),
                gamma=clean_float(row.get("gamma")),
                vega=clean_float(row.get("vega")),
                theta=clean_float(row.get("theta")),
                tte=clean_float(row.get("tte")),
                dte=int(row["dte"]) if row.get("dte") is not None else None
            )

            spot_val = clean_float(row.get("spot"))
            fwd_val = clean_float(row.get("forward"))

            bar = OptionContractBar(
                timestamp=ts_str,
                date=date_str,
                symbol=str(row.get("symbol", "")),
                expiry=exp_str,
                strike=float(row["strike"]),
                right=str(row["right"]),
                open=round(float(row["open"]), 2),
                high=round(float(row["high"]), 2),
                low=round(float(row["low"]), 2),
                close=round(float(row["close"]), 2),
                volume=int(row.get("volume", 0)),
                oi=int(row.get("oi", 0)),
                spot=spot_val,
                forward=fwd_val,
                greeks=greeks,
                moneyness=clean_float(row.get("moneyness")),
                basis=clean_float(row.get("basis")),
                fut_basis=clean_float(row.get("fut_basis")),
                fut_price=clean_float(row.get("fut_price"))
            )
            bars.append(bar)

        return bars

    # ---------------------------------------------------------------- Option Chain & ATM
    def get_option_chain(
        self,
        d: date,
        expiry: date,
        at_time: str = "15:10"
    ) -> OptionChainResponse:
        if not TIME_REGEX.match(at_time.strip()):
            raise ValueError(f"Invalid at_time format '{at_time}'. Expected 'HH:MM' (24-hour).")

        hh, mm = (int(x) for x in at_time.split(":"))
        mf = self._month_file(d)
        if not mf or not self.storage.exists(mf):
            return OptionChainResponse(
                underlying=self.underlying,
                date=d.isoformat(),
                expiry=expiry.isoformat(),
                at_time=at_time,
                total_strikes=0,
                chain=[]
            )

        q = (
            self.storage.scan_parquet(mf)
            .filter((pl.col("date") == d) & (pl.col("expiry") == expiry))
            .filter((pl.col("ts").dt.hour() == hh) & (pl.col("ts").dt.minute() == mm))
        )
        df = _with_derived(q).collect().sort(["strike", "right"])
        if df.is_empty():
            return OptionChainResponse(
                underlying=self.underlying,
                date=d.isoformat(),
                expiry=expiry.isoformat(),
                at_time=at_time,
                total_strikes=0,
                chain=[]
            )

        # ATM strike selection via parity forward
        atm_strike = self.get_atm_strike(d, expiry, at_time=at_time, both_legs=True)

        spot_val = None
        fwd_val = None
        if "spot" in df.columns and not df["spot"].drop_nulls().is_empty():
            spot_val = round(float(df["spot"].drop_nulls()[0]), 2)
        if "forward" in df.columns and not df["forward"].drop_nulls().is_empty():
            fwd_val = round(float(df["forward"].drop_nulls()[0]), 2)

        items: List[OptionChainItem] = []
        for row in df.iter_rows(named=True):
            def clean_float(val):
                if val is None:
                    return None
                try:
                    f = float(val)
                    import math
                    return None if math.isnan(f) else round(f, 6)
                except Exception:
                    return None

            s_val = clean_float(row.get("spot"))
            f_val = clean_float(row.get("forward"))

            item = OptionChainItem(
                strike=float(row["strike"]),
                right=str(row["right"]),
                symbol=str(row.get("symbol", "")),
                open=round(float(row["open"]), 2),
                high=round(float(row["high"]), 2),
                low=round(float(row["low"]), 2),
                close=round(float(row["close"]), 2),
                volume=int(row.get("volume", 0)),
                oi=int(row.get("oi", 0)),
                spot=s_val,
                forward=f_val,
                iv=clean_float(row.get("iv")),
                delta=clean_float(row.get("delta")),
                gamma=clean_float(row.get("gamma")),
                vega=clean_float(row.get("vega")),
                theta=clean_float(row.get("theta")),
                dte=int(row["dte"]) if row.get("dte") is not None else None,
                moneyness=clean_float(row.get("moneyness"))
            )
            items.append(item)

        unique_strikes = sorted(set(x.strike for x in items))
        return OptionChainResponse(
            underlying=self.underlying,
            date=d.isoformat(),
            expiry=expiry.isoformat(),
            at_time=at_time,
            atm_strike=atm_strike,
            spot=spot_val,
            forward=fwd_val,
            total_strikes=len(unique_strikes),
            chain=items
        )

    def get_atm_strike(
        self,
        d: date,
        expiry: date,
        at_time: str = "15:10",
        both_legs: bool = True
    ) -> Optional[int]:
        if not TIME_REGEX.match(at_time.strip()):
            raise ValueError(f"Invalid at_time format '{at_time}'. Expected 'HH:MM' (24-hour).")

        hh, mm = (int(x) for x in at_time.split(":"))
        mf = self._month_file(d)
        if not mf or not self.storage.exists(mf):
            return None

        q = (
            self.storage.scan_parquet(mf)
            .select(["date", "expiry", "ts", "strike", "right", "forward"])
            .filter((pl.col("date") == d) & (pl.col("expiry") == expiry))
            .filter((pl.col("ts").dt.hour() == hh) & (pl.col("ts").dt.minute() == mm))
        )
        ch = q.collect()
        if ch.is_empty():
            return None

        fwd = ch["forward"].drop_nulls()
        if fwd.is_empty():
            return None
        f = float(fwd[0])

        cand = ch
        if both_legs:
            cand = (
                ch.group_by("strike")
                .agg(pl.col("right").n_unique().alias("legs"))
                .filter(pl.col("legs") >= 2)
            )
        if cand.is_empty():
            return None

        ks = cand["strike"].unique().to_list()
        if not ks:
            return None
        return int(min(ks, key=lambda k: abs(k - f)))

    # ---------------------------------------------------------------- Straddle
    def get_straddle(
        self,
        d: date,
        expiry: date,
        strike: float,
        limit: Optional[int] = 500,
        offset: int = 0
    ) -> List[StraddleBar]:
        if strike <= 0:
            raise ValueError(f"Invalid strike price {strike}. Must be positive.")

        mf = self._month_file(d)
        if not mf or not self.storage.exists(mf):
            return []

        q = (
            self.storage.scan_parquet(mf)
            .filter(
                (pl.col("date") == d)
                & (pl.col("expiry") == expiry)
                & (pl.col("strike") == strike)
            )
        )
        all_bars = q.collect()
        if all_bars.is_empty():
            return []

        ce = all_bars.filter(pl.col("right") == "CE")
        pe = all_bars.filter(pl.col("right") == "PE")
        if ce.is_empty() or pe.is_empty():
            return []

        keep = [c for c in ["ts", "close", "iv", "delta", "gamma", "vega", "theta", "forward", "spot"] if c in ce.columns]
        j = (
            ce.select(keep).rename({c: f"ce_{c}" for c in keep if c != "ts"})
            .join(pe.select(keep).rename({c: f"pe_{c}" for c in keep if c != "ts"}), on="ts", how="inner")
        )

        if j.is_empty():
            return []

        res = j.with_columns([
            (pl.col("ce_close") + pl.col("pe_close")).alias("straddle"),
            (pl.col("ce_delta") + pl.col("pe_delta")).alias("net_delta"),
            ((pl.col("ce_iv") + pl.col("pe_iv")) / 2.0).alias("avg_iv"),
            (pl.col("ce_theta") + pl.col("pe_theta")).alias("net_theta"),
            (pl.col("ce_vega") + pl.col("pe_vega")).alias("net_vega"),
        ]).sort("ts")

        if offset > 0 and limit:
            res = res.slice(offset, limit)
        elif limit and limit > 0:
            res = res.head(limit)
        elif offset > 0:
            res = res.slice(offset)

        bars: List[StraddleBar] = []
        for row in res.iter_rows(named=True):
            ts_val = row["ts"]
            ts_str = ts_val.isoformat() if hasattr(ts_val, "isoformat") else str(ts_val)

            def clean_float(val):
                if val is None:
                    return None
                try:
                    f = float(val)
                    import math
                    return None if math.isnan(f) else round(f, 6)
                except Exception:
                    return None

            bar = StraddleBar(
                timestamp=ts_str,
                straddle=round(float(row["straddle"]), 2),
                ce_close=round(float(row["ce_close"]), 2),
                pe_close=round(float(row["pe_close"]), 2),
                net_delta=clean_float(row.get("net_delta")),
                avg_iv=clean_float(row.get("avg_iv")),
                net_theta=clean_float(row.get("net_theta")),
                net_vega=clean_float(row.get("net_vega")),
                forward=clean_float(row.get("ce_forward")),
                spot=clean_float(row.get("ce_spot"))
            )
            bars.append(bar)

        return bars

    # ---------------------------------------------------------------- Expiry Depth
    def get_expiry_depth(self, d: date) -> List[ExpiryDepthItem]:
        mf = self._month_file(d)
        if not mf or not self.storage.exists(mf):
            return []

        df = (
            self.storage.scan_parquet(mf)
            .select(["date", "expiry", "strike", "forward", "volume"])
            .filter(pl.col("date") == d)
            .collect()
        )
        if df.is_empty():
            return []

        depth_df = (
            df.group_by("expiry")
            .agg([
                pl.len().alias("rows"),
                pl.col("strike").n_unique().alias("strikes"),
                pl.col("strike").min().alias("strike_min"),
                pl.col("strike").max().alias("strike_max"),
                pl.col("forward").drop_nulls().median().alias("forward"),
                (pl.col("volume") > 0).sum().alias("traded_bars")
            ])
            .with_columns((pl.col("expiry") - pl.lit(d)).dt.total_days().alias("dte"))
            .sort("strikes", descending=True)
        )

        items: List[ExpiryDepthItem] = []
        for row in depth_df.iter_rows(named=True):
            exp_val = row["expiry"]
            exp_str = exp_val.isoformat() if hasattr(exp_val, "isoformat") else str(exp_val)
            fwd = float(row["forward"]) if row.get("forward") is not None else None

            item = ExpiryDepthItem(
                expiry=exp_str,
                dte=int(row["dte"]),
                strikes=int(row["strikes"]),
                rows=int(row["rows"]),
                traded_bars=int(row["traded_bars"]),
                strike_min=float(row["strike_min"]),
                strike_max=float(row["strike_max"]),
                forward=round(fwd, 2) if fwd is not None else None
            )
            items.append(item)

        return items
