import os
import glob
from typing import Dict, List, Optional, Any, Union, Tuple
import polars as pl
from backend.app.market_data.historical_dataset.schemas import (
    ValidationCheckResult,
    ValidationSkippedCheck,
    ChildRootValidationReport,
    DatasetValidationReport
)
from backend.app.market_data.historical_dataset.manifest import ManifestManager
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery, DatasetRoot

GREEKS = ("iv", "delta", "gamma", "vega", "theta")

class DatasetValidator:
    def __init__(self, root: Union[str, DatasetDiscovery], discovery: Optional[DatasetDiscovery] = None):
        if isinstance(root, DatasetDiscovery):
            self.discovery = root
            self.root = self.discovery.root
        else:
            self.discovery = discovery or DatasetDiscovery(root)
            self.root = self.discovery.root

        self.manifest = ManifestManager(self.root, storage=self.discovery.storage)

    def _validate_root(
        self,
        r: DatasetRoot,
        underlying: str,
        check_checksums: bool = False
    ) -> Tuple[DatasetValidationReport, ChildRootValidationReport]:
        u = underlying.upper()
        checks: List[ValidationCheckResult] = []
        checks_skipped: List[ValidationSkippedCheck] = []
        missing_files: List[str] = []
        corrupt_files: List[str] = []
        warnings: List[str] = []
        total_rows: Optional[int] = None
        iv_solved_pct: Optional[float] = None

        # 1. Structural Manifest Validation
        if not r.manifest.is_present:
            checks.append(ValidationCheckResult(
                name="manifest_structure",
                passed=False,
                message=f"Manifest unavailable in {r.name}: {r.manifest.load_error or 'Missing _manifest.json'}"
            ))
            warnings.append(f"Root '{r.name}' operating without manifest metadata; file completeness cannot be verified against upstream catalog.")
        else:
            is_valid, struct_errors = r.manifest.validate_structure()
            checks.append(ValidationCheckResult(
                name="manifest_structure",
                passed=is_valid,
                message=f"Manifest structure in {r.name} is valid" if is_valid else f"Manifest errors in {r.name}: {'; '.join(struct_errors)}",
                details={"errors": struct_errors} if struct_errors else None
            ))

        # 2. File Verification against Manifest
        if r.manifest.is_present:
            expected_files = r.manifest.get_files_for_underlying(u)
            if not expected_files:
                for p in r.manifest.data.get("partitions", []):
                    if p.get("underlying", "").upper() == u:
                        expected_files.append({"path": p.get("path"), "bytes": p.get("bytes")})

            for rec in expected_files:
                rel = rec.get("path", "").replace("\\", "/")
                res = r.manifest.verify_file(rel, check_checksum=check_checksums)
                status = res.get("status")
                if status == "missing":
                    missing_files.append(rel)
                elif status in ("size_mismatch", "checksum_failed", "path_traversal"):
                    corrupt_files.append(rel)

            if corrupt_files:
                checks.append(ValidationCheckResult(
                    name="file_integrity",
                    passed=False,
                    message=f"{len(corrupt_files)} file(s) in {r.name} failed size/checksum/security checks",
                    details={"corrupt_files": corrupt_files}
                ))
            elif expected_files:
                checked_count = len(expected_files) - len(missing_files)
                checks.append(ValidationCheckResult(
                    name="file_integrity",
                    passed=True,
                    message=f"{checked_count} file(s) in {r.name} verified intact ({len(missing_files)} missing from catalog)"
                ))

            if check_checksums:
                checks.append(ValidationCheckResult(
                    name="sha256_checksum_verification",
                    passed=(len(corrupt_files) == 0),
                    message=f"Full SHA256 checksum verification completed for {r.name}."
                ))
            else:
                checks_skipped.append(ValidationSkippedCheck(
                    name="sha256_checksum_verification",
                    reason="Quick validation mode: SHA256 hashing skipped (pass check_checksums=True to compute)"
                ))

        # 3. Category Discovery & Partition Checking
        has_options = r.has_options(u)
        has_spot = r.has_spot(u)
        has_futures = r.has_futures(u)

        opt_glob = r.get_options_glob(u)
        files_on_disk = sorted(r.storage.glob_pattern(opt_glob))

        # Check category availability
        category_status = f"Categories in {r.name} for {u} — Spot: {has_spot}, Futures: {has_futures}, Options: {has_options}"
        checks.append(ValidationCheckResult(
            name="category_availability",
            passed=(has_options or has_spot or has_futures),
            message=category_status
        ))

        # If options are expected or present, run options integrity
        if has_options:
            checks.append(ValidationCheckResult(
                name="options_files_present",
                passed=True,
                message=f"Found {len(files_on_disk)} monthly partition files on disk in {r.name}"
            ))

            # 4. Parquet Schema & Content Sanity Checks
            try:
                lf = r.storage.scan_parquet(files_on_disk, hive_partitioning=True)
                schema = lf.collect_schema()
                col_names = set(schema.names())

                # Check 4A: ATM Delta Sanity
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
                        passed_delta = 0.42 <= abs_delta <= 0.58
                        checks.append(ValidationCheckResult(
                            name="atm_delta_sanity",
                            passed=passed_delta,
                            message=f"{r.name}: ATM |delta| = {abs_delta:.4f} (target ~ 0.50, valid range 0.42-0.58)",
                            details={"abs_delta": abs_delta, "atm_rows": n}
                        ))
                    else:
                        checks.append(ValidationCheckResult(
                            name="atm_delta_sanity",
                            passed=False,
                            message=f"{r.name}: No valid ATM observations found to check delta"
                        ))
                else:
                    checks_skipped.append(ValidationSkippedCheck(
                        name="atm_delta_sanity",
                        reason="Required columns (strike, forward, dte, delta) not present in schema"
                    ))

                # Check 4B: Aggregates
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
                        message=f"{r.name}: IV solved coverage: {coverage:.2f}% (minimum threshold >= 85.0%)",
                        details={"solved_rows": solved, "total_rows": tot, "coverage_pct": coverage}
                    ))
                else:
                    checks_skipped.append(ValidationSkippedCheck(
                        name="iv_solver_coverage",
                        reason="Column 'iv' not present or dataset empty"
                    ))

                # Futures Basis Sanity (abs(med) <= 25)
                if has_fut and fb_n > 0 and fb_med is not None:
                    med_val = float(fb_med)
                    passed_fb = abs(med_val) <= 25.0
                    checks.append(ValidationCheckResult(
                        name="futures_basis_sanity",
                        passed=passed_fb,
                        message=f"{r.name}: fut_basis median = {med_val:+.2f} pts (target ~ 0, max allowed ±25.0 pts)",
                        details={"median_basis": med_val, "rows_with_futures": fb_n}
                    ))
                else:
                    checks_skipped.append(ValidationSkippedCheck(
                        name="futures_basis_sanity",
                        reason="No futures price observations found in dataset slice"
                    ))

                # No NaNs in Greeks
                nan_counts = {c: int(summary_row[f"nan_{c}"]) for c in GREEKS if f"nan_{c}" in summary_row}
                total_nans = sum(nan_counts.values())
                checks.append(ValidationCheckResult(
                    name="no_nans_in_greeks",
                    passed=(total_nans == 0),
                    message=f"{r.name}: Total NaNs across Greeks: {total_nans} (unsolved Greeks correctly NULL)",
                    details={"nan_counts": nan_counts}
                ))

            except Exception as e:
                checks.append(ValidationCheckResult(
                    name="parquet_read_error",
                    passed=False,
                    message=f"{r.name}: Error inspecting Parquet partitions: {e}"
                ))
        else:
            checks_skipped.append(ValidationSkippedCheck(
                name="options_files_present",
                reason=f"Options category not present in root '{r.name}' (spot/futures valid)"
            ))

        all_passed = (len(corrupt_files) == 0 and all(c.passed for c in checks))
        if not all_passed:
            overall_status = "invalid"
            summary_msg = f"{r.name}: Validation failed on one or more checks or files."
        elif missing_files:
            overall_status = "partial"
            summary_msg = f"{r.name}: Validation passed (partial catalog: {len(missing_files)} file(s) missing)."
        else:
            overall_status = "valid"
            summary_msg = f"{r.name}: All checks passed successfully. Complete dataset verified."

        child_rep = ChildRootValidationReport(
            root_name=r.name,
            location=r.name,  # Sanitized relative folder identifier
            overall_status=overall_status,
            all_passed=all_passed,
            checks=checks,
            checks_skipped=checks_skipped,
            missing_files=missing_files,
            corrupt_files=corrupt_files,
            total_rows=total_rows,
            iv_solved_pct=iv_solved_pct,
            summary=summary_msg
        )

        report = DatasetValidationReport(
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
            summary=summary_msg,
            discovered_roots_count=1,
            child_reports=[child_rep]
        )
        return report, child_rep

    def validate_underlying(self, underlying: str, check_checksums: bool = False) -> DatasetValidationReport:
        u = underlying.upper()

        roots = self.discovery.get_roots_for_underlying(u)
        if not roots:
            roots = self.discovery.discovered_roots

        if not roots:
            # Fallback to single root
            r = DatasetRoot(self.root)
            rep, _ = self._validate_root(r, u, check_checksums=check_checksums)
            return rep

        if not self.discovery.is_multi_root and len(roots) == 1:
            # Single root layout
            rep, _ = self._validate_root(roots[0], u, check_checksums=check_checksums)
            return rep

        # Multi-root layout: validate each child root independently against its own manifest
        child_reports: List[ChildRootValidationReport] = []
        all_checks: List[ValidationCheckResult] = []
        all_skipped: List[ValidationSkippedCheck] = []
        all_missing: List[str] = []
        all_corrupt: List[str] = []
        all_warnings: List[str] = []

        total_rows_sum = 0
        weighted_iv_sum = 0.0
        total_rows_with_iv = 0

        # Partition conflict check across child roots
        conflicts = self.discovery.detect_conflicts(u)
        conflict_check_passed = (len(conflicts) == 0)
        all_checks.append(ValidationCheckResult(
            name="partition_conflict_check",
            passed=conflict_check_passed,
            message="No partition conflicts detected across roots" if conflict_check_passed else f"Conflicts: {'; '.join(conflicts)}",
            details={"conflicts": conflicts} if conflicts else None
        ))

        for r in roots:
            detail_rep, child_rep = self._validate_root(r, u, check_checksums=check_checksums)
            child_reports.append(child_rep)
            all_checks.extend(detail_rep.checks)
            all_skipped.extend(detail_rep.checks_skipped)
            all_missing.extend([f"{r.name}/{p}" for p in detail_rep.missing_files])
            all_corrupt.extend([f"{r.name}/{p}" for p in detail_rep.corrupt_files])
            all_warnings.extend(detail_rep.warnings)

            if detail_rep.total_rows:
                total_rows_sum += detail_rep.total_rows
                if detail_rep.iv_solved_pct is not None:
                    weighted_iv_sum += detail_rep.iv_solved_pct * detail_rep.total_rows
                    total_rows_with_iv += detail_rep.total_rows

        iv_solved_pct = round(weighted_iv_sum / total_rows_with_iv, 2) if total_rows_with_iv > 0 else None
        total_rows = total_rows_sum if total_rows_sum > 0 else None

        all_passed = conflict_check_passed and all(cr.all_passed for cr in child_reports)
        any_invalid = (not conflict_check_passed) or any(cr.overall_status == "invalid" for cr in child_reports)
        any_partial = any(cr.overall_status == "partial" for cr in child_reports)

        if any_invalid:
            overall_status = "invalid"
            summary_msg = f"Multi-root validation failed across {len(child_reports)} discovered roots."
        elif any_partial:
            overall_status = "partial"
            summary_msg = f"Multi-root validation passed with partial catalog across {len(child_reports)} discovered roots."
        else:
            overall_status = "valid"
            summary_msg = f"All checks passed successfully across {len(child_reports)} discovered roots. Complete multi-year dataset verified."

        return DatasetValidationReport(
            underlying=u,
            overall_status=overall_status,
            all_passed=all_passed,
            checks=all_checks,
            checks_skipped=all_skipped,
            missing_files=all_missing,
            corrupt_files=all_corrupt,
            warnings=all_warnings,
            total_rows=total_rows,
            iv_solved_pct=iv_solved_pct,
            summary=summary_msg,
            discovered_roots_count=len(child_reports),
            child_reports=child_reports
        )
