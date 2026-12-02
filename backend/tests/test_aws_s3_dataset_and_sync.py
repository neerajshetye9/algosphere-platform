import hashlib
import json
import os
import shutil
import tempfile
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq
import pytest

from backend.app.backtesting.engine import BacktestEngine
from backend.app.market_data.historical_dataset.discovery import DatasetConflictError, DatasetDiscovery
from backend.app.market_data.historical_dataset.service import historical_dataset_service
from backend.app.market_data.historical_dataset.storage import set_test_s3_filesystem
from backend.app.market_data.replay import ReplaySession
from backend.app.schemas.schemas import BacktestRequest, ConditionGroup, IndicatorCondition, StrategyCreate
from scripts.sync_historical_dataset_to_s3 import sync_dataset_to_s3


def _build_partitioned_archive(root_dir: str, bucket_subpath: str = "") -> str:
    base = os.path.join(root_dir, bucket_subpath) if bucket_subpath else root_dir
    ist = ZoneInfo("Asia/Kolkata")

    spot_dir = os.path.join(base, "spot", "underlying=NIFTY")
    fut_dir = os.path.join(base, "futures", "underlying=NIFTY")
    opt_jan_dir = os.path.join(base, "options", "underlying=NIFTY", "year=2026", "month=01")
    os.makedirs(spot_dir, exist_ok=True)
    os.makedirs(fut_dir, exist_ok=True)
    os.makedirs(opt_jan_dir, exist_ok=True)

    # Spot 40 bars across 2026-01-05 (09:15..09:54 IST)
    spot_ts = [datetime(2026, 1, 5, 9, 15, tzinfo=ist).replace(minute=15 + (i % 45), hour=9 + (15 + i) // 60) for i in range(40)]
    spot_ts = []
    for i in range(40):
        hh = 9 + (15 + i) // 60
        mm = (15 + i) % 60
        spot_ts.append(datetime(2026, 1, 5, hh, mm, tzinfo=ist))
    spot_tbl = pa.table({
        "ts": pa.array(spot_ts, type=pa.timestamp("us", tz="Asia/Kolkata")),
        "spot": [24000.0 + i * 2.5 for i in range(40)],
    })
    spot_file = os.path.join(spot_dir, "spot_1min.parquet")
    pq.write_table(spot_tbl, spot_file, row_group_size=20)

    # Futures 2026
    fut_tbl = pa.table({
        "ts": pa.array(spot_ts[:10], type=pa.timestamp("us", tz="Asia/Kolkata")),
        "symbol": ["NIFTY26JANFUT"] * 10,
        "expiry": [date(2026, 1, 29)] * 10,
        "open": [24050.0 + i for i in range(10)],
        "high": [24055.0 + i for i in range(10)],
        "low": [24045.0 + i for i in range(10)],
        "close": [24052.0 + i for i in range(10)],
        "volume": [1000] * 10,
        "oi": [50000] * 10,
    })
    fut_file = os.path.join(fut_dir, "futures_1min_2026.parquet")
    pq.write_table(fut_tbl, fut_file)

    # Options partition 2026-01 (CE + PE at strike 24000 & 24100)
    opt_rows = []
    for strike in (24000.0, 24100.0):
        for right in ("CE", "PE"):
            for i in range(5):
                ts_val = spot_ts[i]
                opt_rows.append({
                    "ts": ts_val,
                    "date": date(2026, 1, 5),
                    "symbol": f"NIFTY26JAN{int(strike)}{right}",
                    "expiry": date(2026, 1, 29),
                    "strike": strike,
                    "right": right,
                    "open": 120.0 + i,
                    "high": 122.0 + i,
                    "low": 118.0 + i,
                    "close": 121.0 + i,
                    "volume": 500 + i * 10,
                    "oi": 10000,
                    "spot": 24000.0 + i * 2.5,
                    "forward": 24020.0,
                    "iv": 0.14,
                    "delta": 0.52 if right == "CE" else -0.48,
                    "gamma": 0.001,
                    "vega": 12.0,
                    "theta": -8.0,
                    "tte": 24 / 365.0,
                    "dte": 24,
                })
    opt_tbl = pa.Table.from_pylist(opt_rows)
    opt_file = os.path.join(opt_jan_dir, "part.parquet")
    pq.write_table(opt_tbl, opt_file)

    def _sha(p):
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    manifest = {
        "name": "NIFTY_S3_TEST",
        "underlyings": {"NIFTY": {"months": 1, "first_date": "2026-01-05", "last_date": "2026-01-05"}},
        "partitions": [
            {
                "underlying": "NIFTY",
                "year": 2026,
                "month": 1,
                "path": "options/underlying=NIFTY/year=2026/month=01/part.parquet",
                "rows": len(opt_rows),
                "first_date": "2026-01-05",
                "last_date": "2026-01-05",
            }
        ],
        "files": [
            {"path": "spot/underlying=NIFTY/spot_1min.parquet", "bytes": os.path.getsize(spot_file), "sha256": _sha(spot_file)},
            {"path": "futures/underlying=NIFTY/futures_1min_2026.parquet", "bytes": os.path.getsize(fut_file), "sha256": _sha(fut_file)},
            {"path": "options/underlying=NIFTY/year=2026/month=01/part.parquet", "bytes": os.path.getsize(opt_file), "sha256": _sha(opt_file)},
        ],
    }
    with open(os.path.join(base, "_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f)
    return base


def test_s3_partitioned_readers_and_discovery_preserve_layout():
    tmp = tempfile.mkdtemp(prefix="s3_hist_test_")
    try:
        _build_partitioned_archive(tmp, "test-bucket/historical/nifty")
        set_test_s3_filesystem(pafs.SubTreeFileSystem(tmp, pafs.LocalFileSystem()))
        s3_uri = "s3://test-bucket/historical/nifty"
        historical_dataset_service.set_root_override(s3_uri)

        avail = historical_dataset_service.get_availability()
        assert avail.configured is True
        assert avail.status == "ready"
        assert avail.underlyings[0].underlying == "NIFTY"
        assert avail.underlyings[0].months_here == 1
        assert avail.underlyings[0].has_spot is True
        assert avail.underlyings[0].has_futures is True
        assert avail.underlyings[0].has_options is True

        # Discovery & validation including S3 SHA-256 streaming verification
        report = historical_dataset_service.validate_dataset("NIFTY", check_checksums=True)
        assert report.all_passed is True
        assert not report.corrupt_files

        # Spot 1m & 5m session-anchored resampling over S3
        pts = historical_dataset_service.get_spot_points("NIFTY", start_date="2026-01-05", end_date="2026-01-05", limit=50)
        assert len(pts) == 40
        candles_5m = historical_dataset_service.get_spot_candles("NIFTY", timeframe="5m", start_date="2026-01-05", end_date="2026-01-05")
        assert len(candles_5m) == 8
        assert candles_5m[0].timestamp == "2026-01-05T09:15:00"

        # Futures & Options readers over S3
        futs = historical_dataset_service.get_futures_bars("NIFTY", start_date="2026-01-05", end_date="2026-01-05")
        assert len(futs) == 10
        expiries = historical_dataset_service.get_option_expiries("NIFTY")
        assert expiries == ["2026-01-29"]
        chain = historical_dataset_service.get_option_chain("NIFTY", query_date="2026-01-05", expiry="2026-01-29", at_time="09:15")
        assert chain.atm_strike == 24000
        assert len(chain.chain) == 4
    finally:
        historical_dataset_service.set_root_override(None)
        set_test_s3_filesystem(None)
        shutil.rmtree(tmp, ignore_errors=True)


def test_s3_sync_script_preserves_structure_resumes_and_never_deletes():
    tmp = tempfile.mkdtemp(prefix="s3_sync_test_")
    try:
        src = _build_partitioned_archive(tmp, "local_src")
        stored: dict[str, bytes] = {"historical/nifty/stale_keep.txt": b"keep-me"}

        class MockPaginator:
            def paginate(self, Bucket, Prefix=""):
                contents = [{"Key": k, "Size": len(v)} for k, v in stored.items() if k.startswith(Prefix)]
                yield {"Contents": contents}

        class MockS3:
            def get_paginator(self, name):
                assert name == "list_objects_v2"
                return MockPaginator()

            def upload_file(self, filename, bucket, key, Config=None):
                with open(filename, "rb") as f:
                    stored[key] = f.read()

        mock_s3 = MockS3()
        dry = sync_dataset_to_s3(src, "my-bucket", "historical/nifty", dry_run=True, s3_client=mock_s3)
        assert dry["total_files"] == 4
        assert dry["uploaded"] == 4
        assert len(stored) == 1  # dry-run uploaded nothing

        first = sync_dataset_to_s3(src, "my-bucket", "historical/nifty", dry_run=False, s3_client=mock_s3)
        assert first["uploaded"] == 4
        assert first["mismatches"] == 0
        assert "historical/nifty/stale_keep.txt" in stored  # never deleted existing object
        assert "historical/nifty/options/underlying=NIFTY/year=2026/month=01/part.parquet" in stored

        second = sync_dataset_to_s3(src, "my-bucket", "historical/nifty", dry_run=False, s3_client=mock_s3)
        assert second["uploaded"] == 0
        assert second["skipped_existing"] == 4
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_replay_seek_reproducibility_and_backtest_parity():
    tmp = tempfile.mkdtemp(prefix="replay_seek_test_")
    try:
        src = _build_partitioned_archive(tmp, "dataset")
        historical_dataset_service.set_root_override(src)
        candles = historical_dataset_service.get_spot_candles("NIFTY", timeframe="1m", start_date="2026-01-05", end_date="2026-01-05")
        assert len(candles) == 40

        sess = ReplaySession("sess_seek", owner_id="u1")
        sess.load_dataset("NIFTY50", start_date="2026-01-05", timeframe="1m", candles=candles)
        seek_out = sess.seek("2026-01-05T09:30:00")
        assert seek_out["current_index"] == 15
        assert sess.replay_clock.startswith("2026-01-05T09:30:00")

        # Backtest Engine parity check
        strat = StrategyCreate(
            name="TestParity",
            description="Deterministic check",
            instrument="NIFTY50",
            timeframe="1m",
            entry_conditions=ConditionGroup(
                logic="AND",
                conditions=[
                    IndicatorCondition(
                        indicator="RSI",
                        params={"period": 5},
                        operator="GREATER_THAN",
                        compare_to="VALUE",
                        compare_value=10.0,
                    )
                ],
            ),
            exit_conditions=ConditionGroup(
                logic="AND",
                conditions=[
                    IndicatorCondition(
                        indicator="RSI",
                        params={"period": 5},
                        operator="LESS_THAN",
                        compare_to="VALUE",
                        compare_value=5.0,
                    )
                ],
            ),
            stop_loss_pct=1.0,
            target_pct=2.0,
            position_size=10,
        )
        req = BacktestRequest(symbol="NIFTY50", timeframe="1m", start_date="2026-01-05", end_date="2026-01-05", initial_capital=500000.0)
        r1 = BacktestEngine.run(req, strat, candles=candles)
        r2 = BacktestEngine.run(req, strat, candles=candles)
        assert r1.net_pnl == r2.net_pnl
        assert r1.total_trades == r2.total_trades
    finally:
        historical_dataset_service.set_root_override(None)
        shutil.rmtree(tmp, ignore_errors=True)
