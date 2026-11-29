import os
import glob
from typing import List, Optional, Tuple, Dict, Any
from datetime import datetime, date
from functools import lru_cache
import polars as pl
from backend.app.market_data.historical_dataset.schemas import (
    OptionContractBar,
    OptionChainItem,
    OptionChainResponse,
    StraddleBar,
    ExpiryDepthItem,
    Greeks
)

DERIVED = {
    "moneyness": (("strike", "forward"), lambda: pl.col("strike") / pl.col("forward")),
    "basis": (("forward", "spot"), lambda: pl.col("forward") - pl.col("spot")),
    "fut_basis": (("forward", "fut_price"), lambda: pl.col("forward") - pl.col("fut_price")),
}

def _with_derived(lf: pl.LazyFrame) -> pl.LazyFrame:
    have = set(lf.collect_schema().names())
    add = [
        expr().alias(name)
        for name, (needs, expr) in DERIVED.items()
        if name not in have and set(needs) <= have
    ]
    return lf.with_columns(add) if add else lf

class HistoricalOptionsReader:
    def __init__(self, root: str, underlying: str = "NIFTY"):
        self.root = root
        self.underlying = underlying.upper()
        self.opt_dir = os.path.join(root, "options", f"underlying={self.underlying}")
        self.opt_glob = os.path.join(self.opt_dir, "year=*", "month=*", "part.parquet")

    @property
    def is_available(self) -> bool:
        return len(glob.glob(self.opt_glob)) > 0

    def lazy_scan(self) -> pl.LazyFrame:
        """Whole-underlying lazy scan with Hive partitioning pruning."""
        return _with_derived(pl.scan_parquet(self.opt_glob, hive_partitioning=True))

    def _month_glob(self, d: date) -> str:
        return os.path.join(
            self.opt_dir,
            f"year={d.year}",
            f"month={d.month:02d}",
            "part.parquet"
        )

    # ---------------------------------------------------------------- Discovery / Index
    def get_trading_days(self) -> List[date]:
        if not self.is_available:
            return []
        days = (
            pl.scan_parquet(self.opt_glob)
            .select("date")
            .unique()
            .collect()
            .get_column("date")
            .sort()
            .to_list()
        )
        return days

    def get_expiries(self) -> List[date]:
        if not self.is_available:
            return []
        e = (
            pl.scan_parquet(self.opt_glob)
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
        g = self._month_glob(d)
        if not glob.glob(g):
            return []
        q = pl.scan_parquet(g).filter(pl.col("date") == d)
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
        g = self._month_glob(d)
        if not glob.glob(g):
            return []
        
        q = (
            pl.scan_parquet(g)
            .filter(
                (pl.col("date") == d)
                & (pl.col("expiry") == expiry)
                & (pl.col("strike") == strike)
                & (pl.col("right") == right.upper())
            )
        )
        q = _with_derived(q).sort("ts")
        if offset > 0 and limit:
            q = q.slice(offset, limit)
        elif limit and limit > 0:
            q = q.head(limit)

        df = q.collect()
        if df.is_empty():
            return []

        bars: List[OptionContractBar] = []
        for row in df.iter_rows(named=True):
            ts_val = row["ts"]
            ts_str = ts_val.isoformat() if hasattr(ts_val, "isoformat") else str(ts_val)
            date_val = row["date"]
            date_str = date_val.isoformat() if hasattr(date_val, "isoformat") else str(date_val)
            exp_val = row["expiry"]
            exp_str = exp_val.isoformat() if hasattr(exp_val, "isoformat") else str(exp_val)

            # Build Greeks, ensuring nulls/NaNs are handled cleanly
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
                spot=round(float(row["spot"]), 2) if row.get("spot") is not None else 0.0,
                forward=round(float(row["forward"]), 2) if row.get("forward") is not None else 0.0,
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
        hh, mm = (int(x) for x in at_time.split(":"))
        g = self._month_glob(d)
        if not glob.glob(g):
            return OptionChainResponse(
                underlying=self.underlying,
                date=d.isoformat(),
                expiry=expiry.isoformat(),
                at_time=at_time,
                total_strikes=0,
                chain=[]
            )

        q = (
            pl.scan_parquet(g)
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
                spot=round(float(row["spot"]), 2) if row.get("spot") is not None else 0.0,
                forward=round(float(row["forward"]), 2) if row.get("forward") is not None else 0.0,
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
        """
        Calculates ATM strike based on parity forward, returning nearest listed strike.
        If both_legs=True, requires both CE and PE to be listed.
        """
        hh, mm = (int(x) for x in at_time.split(":"))
        g = self._month_glob(d)
        if not glob.glob(g):
            return None

        q = (
            pl.scan_parquet(g)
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
        """
        Constructs CE + PE straddle joined strictly on timestamp (ts).
        """
        g = self._month_glob(d)
        if not glob.glob(g):
            return []

        q = (
            pl.scan_parquet(g)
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
        g = self._month_glob(d)
        if not glob.glob(g):
            return []

        df = pl.scan_parquet(g).filter(pl.col("date") == d).collect()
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
