#!/usr/bin/env python3
"""
AlgoSphere Historical Replay & Query Performance Benchmark.

Measures rows/second, elapsed latency, and peak Python heap allocation (`tracemalloc`)
on either the configured multi-year NIFTY historical archive (`HISTORICAL_DATA_ROOT` or
`/home/neerajshetye/TY/AWS/Dataset`) or a deterministic multi-year synthetic Parquet archive.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import tracemalloc
from datetime import datetime
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.backtesting.engine import BacktestEngine
from backend.app.market_data.historical_dataset.service import historical_dataset_service
from backend.app.market_data.replay import ReplaySession
from backend.app.schemas.schemas import BacktestRequest, ConditionGroup, IndicatorCondition, StrategyCreate


def _create_benchmark_dataset(tmp_dir: str, rows: int = 100_000) -> str:
    ist = ZoneInfo("Asia/Kolkata")
    spot_dir = os.path.join(tmp_dir, "spot", "underlying=NIFTY")
    os.makedirs(spot_dir, exist_ok=True)
    base_ts = int(datetime(2025, 1, 1, 9, 15, tzinfo=ist).timestamp() * 1_000_000)
    ts_arr = pa.array([base_ts + i * 60_000_000 for i in range(rows)], type=pa.timestamp("us", tz="Asia/Kolkata"))
    spot_arr = pa.array([24000.0 + (i % 500) * 0.5 for i in range(rows)], type=pa.float64())
    tbl = pa.table({"ts": ts_arr, "spot": spot_arr})
    pq.write_table(tbl, os.path.join(spot_dir, "spot_1min.parquet"), row_group_size=25_000)
    return tmp_dir


def main() -> int:
    real_root = "/home/neerajshetye/TY/AWS/Dataset"
    tmp_dir = None
    if os.path.isdir(real_root):
        root = real_root
        start_date = "2025-01-01"
        end_date = "2025-06-30"
        label = f"real_dataset ({real_root})"
    else:
        tmp_dir = tempfile.mkdtemp(prefix="bench_replay_")
        root = _create_benchmark_dataset(tmp_dir, rows=100_000)
        start_date = "2025-01-01"
        end_date = "2025-06-30"
        label = "synthetic_100k_parquet"

    historical_dataset_service.set_root_override(root)
    try:
        # 1. Spot 1m streaming iteration
        tracemalloc.start()
        t0 = time.perf_counter()
        total_points = 0
        for batch in historical_dataset_service.iter_spot_points("NIFTY", start_date=start_date, end_date=end_date, batch_size=5000):
            total_points += len(batch)
        elapsed_stream = time.perf_counter() - t0
        _, peak_stream = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        # 2. Vectorized 5m Spot Candle Resampling
        t0 = time.perf_counter()
        candles_5m = historical_dataset_service.get_spot_candles(
            "NIFTY", timeframe="5m", start_date=start_date, end_date=end_date, limit=5000
        )
        elapsed_5m = time.perf_counter() - t0

        # 3. ReplaySession load + seek latency
        t0 = time.perf_counter()
        sess = ReplaySession("bench_sess", owner_id="bench_user")
        sess.load_dataset("NIFTY50", start_date=start_date, timeframe="5m", candles=candles_5m)
        elapsed_load = time.perf_counter() - t0
        if candles_5m:
            mid_ts = candles_5m[len(candles_5m) // 2].timestamp
            t0 = time.perf_counter()
            sess.seek(mid_ts)
            elapsed_seek_us = (time.perf_counter() - t0) * 1e6
        else:
            elapsed_seek_us = 0.0

        # 4. Backtest Engine throughput
        strat = StrategyCreate(
            name="BenchEMA",
            instrument="NIFTY50",
            timeframe="5m",
            entry_conditions=ConditionGroup(
                logic="AND",
                conditions=[
                    IndicatorCondition(
                        indicator="RSI",
                        params={"period": 14},
                        operator="GREATER_THAN",
                        compare_to="VALUE",
                        compare_value=50.0,
                    )
                ],
            ),
            exit_conditions=ConditionGroup(
                logic="AND",
                conditions=[
                    IndicatorCondition(
                        indicator="RSI",
                        params={"period": 14},
                        operator="LESS_THAN",
                        compare_to="VALUE",
                        compare_value=45.0,
                    )
                ],
            ),
            stop_loss_pct=1.0,
            target_pct=2.0,
            position_size=10,
        )
        req = BacktestRequest(symbol="NIFTY50", timeframe="5m", start_date=start_date, end_date=end_date, initial_capital=1000000.0)
        t0 = time.perf_counter()
        res = BacktestEngine.run(req, strat, candles=candles_5m) if len(candles_5m) >= 30 else None
        elapsed_bt = time.perf_counter() - t0

        print(f"Benchmark Source: {label}")
        print(f"Stream Spot Points ({start_date}..{end_date}): {total_points} rows in {elapsed_stream*1000:.1f} ms ({total_points/max(elapsed_stream,1e-6):,.0f} rows/s), peak_mem={peak_stream/(1024*1024):.2f} MiB")
        print(f"Vectorized 5m Resample: {len(candles_5m)} bars in {elapsed_5m*1000:.1f} ms")
        print(f"Replay Load ({sess.candles_loaded} bars): {elapsed_load*1000:.1f} ms | O(log N) Seek: {elapsed_seek_us:.1f} us")
        if res:
            print(f"Backtest Engine ({len(candles_5m)} bars): {elapsed_bt*1000:.1f} ms ({len(candles_5m)/max(elapsed_bt,1e-6):,.0f} bars/s), trades={res.total_trades}, net_pnl={res.net_pnl}")
    finally:
        historical_dataset_service.set_root_override(None)
        if tmp_dir:
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
