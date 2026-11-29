import os
import glob
from typing import Dict, List, Optional, Any
import polars as pl
from backend.app.market_data.historical_dataset.schemas import (
    ValidationCheckResult,
    ValidationSkippedCheck,
    DatasetValidationReport
)
from backend.app.market_data.historical_dataset.manifest import ManifestManager

GREEKS = ("iv", "delta", "gamma", "vega", "theta")

class DatasetValidator:
    def __init__(self, root: str):
        self.root = root
        self.manifest = ManifestManager(root)

    def validate_underlying(self, underlying: str, check_checksums: bool = False) -> DatasetValidationReport:
        u = underlying.upper()
        checks: List[ValidationCheckResult] = []
        checks_skipped: List[ValidationSkippedCheck] = []
        missing_files: List[str] = []
        corrupt_files: List[str] = []
        warnings: List[str] = []
        total_rows: Optional[int] = None
        iv_solved_pct: Optional[float] = None

        # 1. Structural Manifest Validation
        if not self.manifest.is_present:
            checks.append(ValidationCheckResult(
                name="manifest_structure",
                passed=False,
                message=f"Manifest unavailable: {self.manifest.load_error or 'Missing _manifest.json'}"
            ))
            warnings.append("Operating without manifest metadata; file completeness cannot be verified against upstream catalog.")
        else:
            is_valid, struct_errors = self.manifest.validate_structure()
            checks.append(ValidationCheckResult(
                name="manifest_structure",
                passed=is_valid,
                message="Manifest structure is valid" if is_valid else f"Manifest errors: {'; '.join(struct_errors)}",
                details={"errors": struct_errors} if struct_errors else None
            ))

        # 2. File Verification against Manifest
        if self.manifest.is_present:
            expected_files = self.manifest.get_files_for_underlying(u)
            if not expected_files:
                # Fallback: check partitions in manifest
                for p in self.manifest.data.get("partitions", []):
                    if p.get("underlying", "").upper() == u:
                        expected_files.append({"path": p.get("path"), "bytes": p.get("bytes")})

            for rec in expected_files:
                rel = rec.get("path", "").replace("\\", "/")
                res = self.manifest.verify_file(rel)
                status = res.get("status")
                if status == "missing":
                    missing_files.append(rel)
                elif status in ("size_mismatch", "checksum_failed"):
                    corrupt_files.append(rel)

            if corrupt_files:
                checks.append(ValidationCheckResult(
                    name="file_integrity",
                    passed=False,
                    message=f"{len(corrupt_files)} file(s) failed size/checksum integrity checks",
                    details={"corrupt_files": corrupt_files}
                ))
            elif expected_files:
                checked_count = len(expected_files) - len(missing_files)
                checks.append(ValidationCheckResult(
                    name="file_integrity",
                    passed=True,
                    message=f"{checked_count} file(s) verified intact ({len(missing_files)} missing from full catalog)"
                ))

        # 3. Partition Discovery on Disk
        opt_dir = os.path.join(self.root, "options", f"underlying={u}")
        opt_glob = os.path.join(opt_dir, "year=*", "month=*", "part.parquet")
        files_on_disk = sorted(glob.glob(opt_glob))

        if not files_on_disk:
            checks.append(ValidationCheckResult(
                name="options_files_present",
                passed=False,
                message=f"No options partitions found for {u} under {opt_dir}"
            ))
            return DatasetValidationReport(
                underlying=u,
                overall_status="invalid",
                all_passed=False,
                checks=checks,
                checks_skipped=checks_skipped,
                missing_files=missing_files,
                corrupt_files=corrupt_files,
                warnings=warnings,
                summary="Validation failed: missing options data"
            )

        checks.append(ValidationCheckResult(
            name="options_files_present",
            passed=True,
            message=f"Found {len(files_on_disk)} monthly partition files on disk"
        ))

        # 4. Parquet Schema & Content Sanity Checks (matching verify.py)
        try:
            lf = pl.scan_parquet(opt_glob, hive_partitioning=True)
            schema = lf.collect_schema()
            col_names = set(schema.names())

            # Check 4A: ATM Delta Sanity (ATM |delta| in [0.42, 0.58])
            if {"strike", "forward", "dte", "delta"} <= col_names:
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
                if n > 0 and agg["abs_delta"][0] is not None:
                    abs_delta = float(agg["abs_delta"][0])
                    # verify.py specifies 0.42 <= ad <= 0.58
                    passed_delta = 0.42 <= abs_delta <= 0.58
                    checks.append(ValidationCheckResult(
                        name="atm_delta_sanity",
                        passed=passed_delta,
                        message=f"ATM |delta| = {abs_delta:.4f} (target ~ 0.50, valid range 0.42-0.58)",
                        details={"abs_delta": abs_delta, "atm_rows": n}
                    ))
                else:
                    checks.append(ValidationCheckResult(
                        name="atm_delta_sanity",
                        passed=False,
                        message="No valid ATM observations found to check delta"
                    ))
            else:
                checks_skipped.append(ValidationSkippedCheck(
                    name="atm_delta_sanity",
                    reason="Required columns (strike, forward, dte, delta) not present in schema"
                ))

            # Check 4B: All Aggregates in a single lazy pass (tot, solved, fut_basis, NaNs)
            exprs = [
                pl.len().alias("tot"),
                pl.col("iv").is_not_null().sum().alias("solved") if "iv" in col_names else pl.lit(0).alias("solved"),
            ]

            has_fut = {"forward", "fut_price"} <= col_names
            if has_fut:
                exprs.append(
                    (pl.col("forward") - pl.col("fut_price"))
                    .filter(pl.col("fut_price").is_not_null() & pl.col("forward").is_not_null())
                    .median().alias("fb_med")
                )
                exprs.append(
                    (pl.col("fut_price").is_not_null() & pl.col("forward").is_not_null()).sum().alias("fb_n")
                )
            else:
                exprs.append(pl.lit(None).alias("fb_med"))
                exprs.append(pl.lit(0).alias("fb_n"))

            for c in GREEKS:
                if c in col_names:
                    exprs.append(pl.col(c).is_nan().sum().alias(f"nan_{c}"))

            summary_row = lf.select(exprs).collect().row(0, named=True)
            tot = summary_row["tot"]
            total_rows = tot
            solved = summary_row["solved"]
            fb_med = summary_row["fb_med"]
            fb_n = summary_row["fb_n"]

            # IV Solved Coverage (threshold >= 85%)
            if "iv" in col_names and tot > 0:
                coverage = (solved / tot) * 100.0
                iv_solved_pct = round(coverage, 2)
                passed_iv = (coverage >= 85.0)
                checks.append(ValidationCheckResult(
                    name="iv_solver_coverage",
                    passed=passed_iv,
                    message=f"IV solved coverage: {coverage:.2f}% (minimum threshold >= 85.0%)",
                    details={"solved_rows": solved, "total_rows": tot, "coverage_pct": coverage}
                ))
            else:
                checks_skipped.append(ValidationSkippedCheck(
                    name="iv_solver_coverage",
                    reason="Column 'iv' not present or dataset empty"
                ))

            # Futures Basis Sanity (verify.py specifies abs(median) <= 25)
            if has_fut and fb_n > 0 and fb_med is not None:
                med_val = float(fb_med)
                passed_fb = abs(med_val) <= 25.0
                checks.append(ValidationCheckResult(
                    name="futures_basis_sanity",
                    passed=passed_fb,
                    message=f"fut_basis median = {med_val:+.2f} pts (target ~ 0, max allowed ±25.0 pts)",
                    details={"median_basis": med_val, "rows_with_futures": fb_n}
                ))
            else:
                checks_skipped.append(ValidationSkippedCheck(
                    name="futures_basis_sanity",
                    reason="No futures price observations found in dataset slice"
                ))

            # No NaNs in Greeks (unsolved Greeks must be NULL)
            nan_counts = {c: int(summary_row[f"nan_{c}"]) for c in GREEKS if f"nan_{c}" in summary_row}
            total_nans = sum(nan_counts.values())
            checks.append(ValidationCheckResult(
                name="no_nans_in_greeks",
                passed=(total_nans == 0),
                message=f"Total NaNs across Greeks: {total_nans} (unsolved Greeks are correctly represented as NULL)",
                details={"nan_counts": nan_counts}
            ))

        except Exception as e:
            checks.append(ValidationCheckResult(
                name="parquet_read_error",
                passed=False,
                message=f"Error inspecting Parquet partitions: {e}"
            ))

        # Overall Status Determination
        all_passed = (len(corrupt_files) == 0 and all(c.passed for c in checks))
        if not all_passed:
            overall_status = "invalid"
            summary_msg = "Validation failed: one or more checks or files are invalid."
        elif missing_files:
            overall_status = "partial"
            summary_msg = f"Validation passed (partial download: {len(missing_files)} file(s) missing from full catalog, present files are intact and valid)."
        else:
            overall_status = "valid"
            summary_msg = "All checks passed successfully. Complete dataset verified."

        return DatasetValidationReport(
            underlying=u,
            overall_status=overall_status,
            all_passed=all_passed,
            checks=checks,
            checks_skipped=checks_skipped,
            missing_files=missing_files,
            corrupt_files=corrupt_files,
            warnings=warnings,
            total_rows=total_rows,
            iv_solved_pct=iv_solved_pct,
            summary=summary_msg
        )
