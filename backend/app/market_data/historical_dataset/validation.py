import os
import glob
from typing import Dict, List, Optional, Any
import polars as pl
from backend.app.market_data.historical_dataset.schemas import (
    ValidationCheckResult,
    DatasetValidationReport
)
from backend.app.market_data.historical_dataset.manifest import ManifestManager

class DatasetValidator:
    def __init__(self, root: str):
        self.root = root
        self.manifest = ManifestManager(root)

    def validate_underlying(self, underlying: str, check_checksums: bool = False) -> DatasetValidationReport:
        u = underlying.upper()
        checks: List[ValidationCheckResult] = []

        opt_dir = os.path.join(self.root, "options", f"underlying={u}")
        opt_glob = os.path.join(opt_dir, "year=*", "month=*", "part.parquet")
        files = sorted(glob.glob(opt_glob))

        if not files:
            checks.append(ValidationCheckResult(
                name="options_files_present",
                passed=False,
                message=f"No options partitions found for {u} under {opt_dir}"
            ))
            return DatasetValidationReport(
                underlying=u,
                checks=checks,
                all_passed=False,
                summary="Validation failed: missing options data"
            )

        checks.append(ValidationCheckResult(
            name="options_files_present",
            passed=True,
            message=f"Found {len(files)} monthly partition files"
        ))

        # Checksum check if requested
        if check_checksums and self.manifest.is_present:
            bad_files = []
            for f in files:
                rel = os.path.relpath(f, self.root).replace(os.sep, "/")
                res = self.manifest.verify_file(rel)
                if res.get("status") not in ("ok", "untracked"):
                    bad_files.append((rel, res.get("status")))
            
            if bad_files:
                checks.append(ValidationCheckResult(
                    name="manifest_checksums",
                    passed=False,
                    message=f"{len(bad_files)} file(s) failed checksum verification",
                    details={"bad_files": bad_files}
                ))
            else:
                checks.append(ValidationCheckResult(
                    name="manifest_checksums",
                    passed=True,
                    message="All checked partition files match manifest checksums"
                ))

        # Lazy scan for data sanity checks
        lf = pl.scan_parquet(opt_glob, hive_partitioning=True)
        schema = lf.collect_schema()
        col_names = set(schema.names())

        # Check 1: ATM delta ~ 0.5 (greeks computed off forward)
        if {"strike", "forward", "dte", "delta"} <= col_names:
            try:
                atm = lf.filter(
                    (pl.col("strike") / pl.col("forward")).is_between(0.99, 1.01)
                    & (pl.col("dte") > 5)
                    & pl.col("delta").is_not_null()
                )
                agg = atm.select([
                    pl.col("delta").abs().mean().alias("abs_delta"),
                    pl.col("iv").mean().alias("iv"),
                    pl.len().alias("n")
                ]).collect()

                n = agg["n"][0]
                if n > 0:
                    abs_delta = float(agg["abs_delta"][0])
                    # Delta should be near 0.5 (within [0.40, 0.60])
                    passed_delta = 0.40 <= abs_delta <= 0.60
                    checks.append(ValidationCheckResult(
                        name="atm_delta_sanity",
                        passed=passed_delta,
                        message=f"ATM |delta| = {abs_delta:.4f} (target ~ 0.50)",
                        details={"abs_delta": abs_delta, "atm_rows": n}
                    ))
                else:
                    checks.append(ValidationCheckResult(
                        name="atm_delta_sanity",
                        passed=False,
                        message="No ATM rows found to check delta"
                    ))
            except Exception as e:
                checks.append(ValidationCheckResult(
                    name="atm_delta_sanity",
                    passed=False,
                    message=f"Failed checking ATM delta: {e}"
                ))

        # Check 2: fut_basis ~ 0 (forward - fut_price)
        if {"forward", "fut_price"} <= col_names:
            try:
                basis_df = (
                    lf.filter(pl.col("fut_price").is_not_null() & pl.col("forward").is_not_null())
                    .select((pl.col("forward") - pl.col("fut_price")).alias("fut_basis"))
                    .select(pl.col("fut_basis").median().alias("med_basis"), pl.len().alias("n"))
                    .collect()
                )
                n = basis_df["n"][0]
                if n > 0 and basis_df["med_basis"][0] is not None:
                    med_basis = float(basis_df["med_basis"][0])
                    # Futures basis median should be close to zero (e.g. within +- 50 pts)
                    passed_basis = abs(med_basis) <= 50.0
                    checks.append(ValidationCheckResult(
                        name="futures_basis_sanity",
                        passed=passed_basis,
                        message=f"fut_basis median = {med_basis:+.2f} pts (target ~ 0)",
                        details={"median_basis": med_basis, "rows_with_fut": n}
                    ))
            except Exception as e:
                checks.append(ValidationCheckResult(
                    name="futures_basis_sanity",
                    passed=False,
                    message=f"Failed checking futures basis: {e}"
                ))

        # Check 3: Check for NaNs (Unsolved Greeks must be NULL, never NaN)
        greek_cols = [c for c in ("iv", "delta", "gamma", "vega", "theta") if c in col_names]
        if greek_cols:
            try:
                nan_exprs = [pl.col(c).is_nan().sum().alias(f"{c}_nan") for c in greek_cols]
                nan_res = lf.select(nan_exprs).collect()
                nan_counts = {c: int(nan_res[f"{c}_nan"][0]) for c in greek_cols}
                total_nans = sum(nan_counts.values())

                checks.append(ValidationCheckResult(
                    name="no_nans_in_greeks",
                    passed=(total_nans == 0),
                    message=f"Total NaNs across Greeks: {total_nans} (unsolved Greeks are NULL)",
                    details={"nan_counts": nan_counts}
                ))
            except Exception as e:
                checks.append(ValidationCheckResult(
                    name="no_nans_in_greeks",
                    passed=False,
                    message=f"Failed checking NaNs in Greeks: {e}"
                ))

        all_passed = all(c.passed for c in checks)
        summary = "All checks passed successfully." if all_passed else "One or more data validation checks failed."
        return DatasetValidationReport(
            underlying=u,
            checks=checks,
            all_passed=all_passed,
            summary=summary
        )
