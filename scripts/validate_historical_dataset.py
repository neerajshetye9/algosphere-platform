#!/usr/bin/env python3
"""
AlgoSphere Historical Market Dataset Validation and Provenance Script.

Validates that an extracted historical dataset (single root or multi-year parent directory)
is intact, conforms to required schemas, and meets algorithmic data integrity standards.

Usage:
    python scripts/validate_historical_dataset.py [--root /path/to/dataset] [--underlying NIFTY] [--checksums]
"""
import os
import sys
import argparse

# Add repo root to path
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from backend.app.market_data.historical_dataset.config import get_dataset_root
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery
from backend.app.market_data.historical_dataset.validation import DatasetValidator

def main():
    parser = argparse.ArgumentParser(description="Validate AlgoSphere Historical Market Dataset")
    parser.add_argument("--root", type=str, default=None, help="Path to extracted dataset root directory")
    parser.add_argument("--underlying", type=str, default="NIFTY", help="Target underlying (default: NIFTY)")
    parser.add_argument("--checksums", action="store_true", help="Perform SHA256 checksum validation against manifest")
    args = parser.parse_args()

    root = args.root or get_dataset_root()
    if not root or not os.path.isdir(root):
        print(f"Error: Dataset root not found. Pass --root or set HISTORICAL_DATA_ROOT environment variable.")
        sys.exit(1)

    print("=" * 70)
    print("AlgoSphere Historical Dataset Validator")
    print(f"Dataset root: {root}")
    print(f"Target underlying: {args.underlying.upper()}")
    print("=" * 70)

    discovery = DatasetDiscovery(root)
    underlyings = discovery.discover_underlyings()
    print(f"\nDiscovered underlyings on disk: {', '.join(underlyings) if underlyings else 'None'}")
    print(f"Discovered dataset roots: {len(discovery.discovered_roots)}")
    for r in discovery.discovered_roots:
        print(f"  - {r.name}: {r.root_path}")

    summary = discovery.get_summary(args.underlying)
    print("\nDataset Summary:")
    print(f"  Underlying          : {summary.underlying}")
    print(f"  Total roots         : {summary.discovered_roots_count}")
    print(f"  Months present      : {summary.months_here} " + (f"(of {summary.months_in_full_set} in full set)" if summary.months_in_full_set else ""))
    print(f"  Trading dates span  : {summary.first_date or '?'} -> {summary.last_date or '?'}")
    print(f"  Rows present        : {summary.rows_here:,}" if summary.rows_here else "  Rows: Not indexed")
    print(f"  Spot dataset        : {'Present' if summary.has_spot else 'Missing'}")
    print(f"  Futures files       : {summary.futures_files_count} file(s)")
    print(f"  Complete download   : {'Yes' if summary.complete else 'Partial download (valid slice)'}")

    if summary.child_roots:
        print("\nChild Root Breakdown:")
        for cr in summary.child_roots:
            print(f"  [{cr.name}] {cr.months} month(s), span: {cr.first_date or '?'} -> {cr.last_date or '?'}, spot: {cr.has_spot}, fut: {cr.has_futures}, opt: {cr.has_options}")

    missing = discovery.get_missing_partitions(args.underlying)
    if missing:
        print(f"\n  Missing partitions  : {len(missing)} partition(s) from catalog (normal for slice downloads)")

    print("\nRunning Financial Data Sanity Checks:")
    validator = DatasetValidator(root)
    report = validator.validate_underlying(args.underlying, check_checksums=args.checksums)

    for c in report.checks:
        status_tag = "[PASS]" if c.passed else "[FAIL]"
        print(f"  {status_tag} {c.name:<30}: {c.message}")

    if report.child_reports:
        print("\nChild Root Validation Reports:")
        for cr in report.child_reports:
            print(f"  [{cr.root_name}] Status: {cr.overall_status.upper()} | Passed: {cr.all_passed} | Rows: {cr.total_rows or 'N/A'} | IV Solved: {cr.iv_solved_pct}%")

    if report.checks_skipped:
        print("\nSkipped Checks:")
        for s in report.checks_skipped:
            print(f"  [SKIP] {s.name:<30}: {s.reason}")

    if report.corrupt_files:
        print("\nCorrupt Files Detected:")
        for cf in report.corrupt_files:
            print(f"  ! {cf}")

    print("\n" + "=" * 70)
    print(f"OVERALL STATUS: {report.overall_status.upper()}")
    print(f"SUMMARY: {report.summary}")
    print("=" * 70)

    if report.overall_status in ("valid", "partial") and report.all_passed:
        sys.exit(0)
    else:
        sys.exit(1)

if __name__ == "__main__":
    main()
