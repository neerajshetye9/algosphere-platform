# AlgoSphere — Historical Market Dataset Integration Guide

## 1. Overview & Objective

AlgoSphere provides high-performance, contract-aware integration for multi-asset historical market datasets, specifically supporting the **NIFTY 50 (2026)** 1-minute historical dataset alongside spot and multi-expiry futures.

The integration is architected without altering raw Parquet files, without compromising authentication or tenant boundaries, and without breaking existing single-file Parquet reading, backtesting, or paper-trading replay.

---

## 2. Dataset Architecture & Directory Layout

AlgoSphere supports both **single-root yearly datasets** and **multi-year parent directory layouts** seamlessly:

### A. Multi-Year Parent Directory Layout (Recommended)
`HISTORICAL_DATA_ROOT` points to a parent directory containing independent yearly dataset roots:

```text
<HISTORICAL_DATA_ROOT>/ (e.g., /path/to/dataset)
├── NIFTY_1MIN_2024/
│   ├── _manifest.json
│   ├── market_data.py
│   ├── verify.py
│   ├── spot/underlying=NIFTY/spot_1min.parquet
│   ├── futures/underlying=NIFTY/futures_1min_*.parquet
│   └── options/underlying=NIFTY/year=2024/month=*/part.parquet
├── NIFTY_1MIN_2025/
│   ├── _manifest.json
│   ├── market_data.py
│   ├── verify.py
│   ├── spot/underlying=NIFTY/spot_1min.parquet
│   ├── futures/underlying=NIFTY/futures_1min_*.parquet
│   └── options/underlying=NIFTY/year=2025/month=*/part.parquet
└── NIFTY_1MIN_2026/
    ├── _manifest.json
    ├── market_data.py
    ├── verify.py
    ├── spot/underlying=NIFTY/spot_1min.parquet
    ├── futures/underlying=NIFTY/futures_1min_*.parquet
    └── options/underlying=NIFTY/year=2026/month=*/part.parquet
```

AlgoSphere auto-discovers each child root, detects its valid partitions, and presents the entire archive as **one unified logical NIFTY dataset**. Single-year queries route with zero overhead to the exact root, while cross-year queries fan out and merge transparently.

### B. Legacy Single-Root Layout (Fully Backward-Compatible)
`HISTORICAL_DATA_ROOT` can also point directly to any individual dataset root:

```text
<HISTORICAL_DATA_ROOT>/ (e.g., /path/to/NIFTY_1MIN_2026)
├── _manifest.json              # Dataset catalog, row counts, partition list & SHA256 checksums
├── market_data.py              # Reference Polars lazy reader
├── README.md                   # Upstream documentation & convention guide
├── TERMS.md                    # Educational / non-redistribution research license
├── verify.py                   # Upstream validation suite
│
├── spot/
│   └── underlying=NIFTY/
│       └── spot_1min.parquet   # 1-minute index level with Asia/Kolkata timestamps
│
├── futures/
│   └── underlying=NIFTY/
│       ├── futures_1min_2019.parquet
│       └── ...
│       └── futures_1min_2026.parquet # Continuous multi-expiry futures minute bars
│
└── options/
    └── underlying=NIFTY/
        └── year=2026/
            ├── month=01/
            │   └── part.parquet      # 1-minute contract bars with pre-computed Greeks & IV
            └── ...
```

---

## 3. Financial & Mathematical Semantics

The adapter adheres to strict mathematical conventions:

1. **Parity Forward vs. Spot Index:**
   - Indian index options are priced off the put-call-parity forward:  
     $$F = K + (C - P)$$
     at the strike where $|C - P|$ is minimized.
   - ATM strike selection is resolved against the listed forward $F$, not the spot index, preventing skew and false delta bias.
2. **Greeks Definitions:**
   - **Delta ($\Delta$):** Evaluated as $\partial \text{Price} / \partial F$ (Call delta $\in [0, 1]$, Put delta $\in [-1, 0]$).
   - **Vega ($\nu$):** Expressed per 1 volatility point ($0.01$).
   - **Theta ($\Theta$):** Expressed per calendar day.
   - **IV ($\sigma$):** Stored as decimal volatility (e.g. $0.135 = 13.5\%$).
   - **Unsolved Greeks:** Represented as SQL `NULL` (`None` in Python), **never `NaN`**, avoiding silent poisoning of aggregates.
3. **CE/PE Straddles:**
   - Constructed by strictly inner-joining Call and Put contracts on the exact minute timestamp (`ts`).
   - Single-leg prints are excluded from straddle marks.
4. **Futures Basis:**
   - Evaluated against futures contracts sharing the **same expiry date**, never joined by timestamp alone across different expiries.

---

## 4. Conflict Detection, Data Integrity & Duplicate Policy

AlgoSphere enforces rigorous data integrity constraints across both single-root and multi-root configurations:

### A. Root Partition Conflict Detection
During parent directory discovery (`HistoricalDatasetDiscovery.discover_roots`), AlgoSphere inspects all discovered child roots for partition collisions:
- If two or more child roots claim the same yearly partition for the same underlying asset, AlgoSphere flags a partition conflict and raises `DatasetConflictError`.
- In service availability checks (`/market-data/availability`), the platform reports status `"conflict"` rather than failing or silently choosing an arbitrary directory.
- Child roots are only accepted if each directory contains valid category structures with actual Parquet data files.

### B. Duplicate Timestamp & Data Conflict Policy
- **Spot Points & Derived Candles:**
  Identical duplicate records (matching timestamp and matching spot price) are idempotently deduplicated. However, if conflicting spot prices appear for the exact same minute timestamp, AlgoSphere immediately raises `SpotDataConflictError` to prevent financial corruption.
- **Futures Records:**
  Duplicate checks compare complete contract observations (`open`, `high`, `low`, `close`, `volume`, `oi`, `symbol`, `expiry`, `timestamp`). Identical observations are safely deduplicated, while any discrepancy in prices, volume, or open interest raises `FuturesDataConflictError` across both materialized (`load_futures`) and streaming (`iter_futures`) execution paths. Distinct files sharing similar base names are tracked by resolved filesystem paths to avoid silent omission.

---

## 5. Streaming Iterator Architecture & Memory Safety

To support continuous multi-year analysis across hundreds of millions of rows (e.g. 201+ million rows across 2024–2026) on memory-constrained systems, AlgoSphere distinguishes reader iteration from backtest execution:

1. **PyArrow Row-Group & Partition Streaming (Reader Layer):**
   - `SpotDataReader.iter_points()` and `iter_candles()` stream Parquet row groups sequentially using `pyarrow.parquet.ParquetFile.iter_batches()`.
   - `FuturesDataReader.iter_futures()` processes individual partition files in chronological batches.
   - `OptionsDataReader.iter_contract_bars()` streams monthly partition files one by one.
   - Deduplication in iterators utilizes a bounded sliding window cache (`OrderedDict` maxlen 1000), guaranteeing strictly $O(\text{batch\_size})$ auxiliary memory without unboundedly growing timestamp sets.
   - Higher-timeframe `iter_candles()` streams 1-minute batches and maintains session-anchored bucket state across batches without materializing the dataset in memory.
2. **Backtesting Memory Behavior (Execution Layer):**
   - While Parquet reading and reader iteration are genuinely bounded in memory, `BacktestEngine.run()` and `StrategyEvaluator` evaluate vector technical indicators (e.g., numpy-based SMA, EMA, RSI, VWAP) across the active backtest horizon, which requires the complete evaluated candle series in memory.
   - The platform documents this separation honestly: data readers stream lazily, while backtest evaluation currently operates in-memory.

---

## 6. Timezone Policy & Normalization Semantics

AlgoSphere implements an explicit, unambiguous timezone policy:
- **Naive Datetimes (e.g. FYERS Historical Dataset):** Retain their documented `Asia/Kolkata` (IST) exchange wall-clock interpretation without arbitrary hour or minute offsets.
- **UTC-Aware Datetimes (`timestamp[..., tz=UTC]`):** Converted to `Asia/Kolkata` local exchange time via `.astimezone(ZoneInfo("Asia/Kolkata"))` before session calculations or comparisons (e.g., 09:15 UTC becomes 14:45 IST).
- **Asia/Kolkata-Aware Datetimes:** Retain local exchange time.
- **Session-Anchored Resampling:** Fixed at `09:15:00 IST` cash market open, grouped strictly per calendar date.

---

## 7. Public REST Constraints vs Internal Research / Backtesting Separation

To ensure API availability and protect server resources while granting research models unrestricted data access, AlgoSphere strictly decouples public REST queries from internal quantitative workflows:

| Dimension | Public REST Endpoints (`/api/v1/market-data/*`) | Internal Backtesting & Research (`ParquetDataReader`, `load_candles`) |
| :--- | :--- | :--- |
| **Max Record Limit** | Capped at **5,000 candles/points** (`le=5000`) | **Unrestricted** (`limit=None`) |
| **Date Range Window** | Hard limit of **180 days** per request | **Full multi-year span** (2024–2026 continuous) |
| **Authentication** | Mandatory JWT Bearer Token (`/auth/login`) | Internal service layer / Worker execution |
| **Path Privacy** | Server filesystem paths strictly redacted (`location`) | Direct filesystem I/O |
| **Intended Usage** | Interactive UI charts, option chain viewers, terminal inspection | Chronological strategy simulation, portfolio backtests, batch research |

---

## 8. Spot Data Representation (Case B vs Genuine OHLC)

In quantitative datasets, spot index feeds fail into two distinct categories:
- **Case A (Genuine OHLC):** Exchange provides separate trade-level Open, High, Low, and Close prints for each bar.
- **Case B (Index Level Observations):** The underlying feed provides a point series of the computed cash index level at 1-minute intervals (`ts`, `spot`).

The NIFTY 2026 historical spot feed is **Case B**. AlgoSphere models this transparently:

1. **Authentic Point Series Endpoint:**
   `GET /api/v1/market-data/spot/points`  
   Exposes the pure index observation series (`timestamp`, `spot`, `is_point=True`) without artificial OHLC inflation.

2. **Derived Candle Series Endpoint:**
   `GET /api/v1/market-data/spot`  
   Provides synthetic flat OHLC (`open=high=low=close=spot`) for 1-minute intervals and window-resampled bars for higher timeframes (`open=first`, `high=max`, `low=min`, `close=last`). Every candle is explicitly marked with `is_derived=True` to inform consumers and charting widgets that the bar is synthesized from index points rather than exchange trade ticks.

---

## 9. Environment Configuration & Setup

### Environment Variable

Configure `HISTORICAL_DATA_ROOT` in your `.env` or system environment:

```bash
# In .env or shell:
HISTORICAL_DATA_ROOT=/home/neerajshetye/TY/AWS/Dataset/nifty-1min-2026
```

### Fail-Safe Behavior
- If `HISTORICAL_DATA_ROOT` is unset or points to an invalid directory, AlgoSphere continues to function cleanly.
- Historical data endpoints return HTTP `503 Service Unavailable` with a descriptive message rather than failing silently or substituting synthetic mock data.
- Local development works completely offline without AWS dependencies.

---

## 10. Verification & Provenance

### A. Original Dataset Verifier
The upstream dataset ships with its native verifier script. From within the extracted dataset directory:
```bash
# In <HISTORICAL_DATA_ROOT>:
python verify.py --quick    # Quick data sanity checks
python verify.py            # Complete file-by-file SHA256 checksum validation
```

### B. AlgoSphere Integrated Validation CLI
AlgoSphere provides an integrated CLI tool implementing full parity with the upstream verification rules:
```bash
# Quick validation on local dataset:
.venv/bin/python scripts/validate_historical_dataset.py --root /path/to/NIFTY_2026_DATA

# Full validation including SHA256 checksums:
.venv/bin/python scripts/validate_historical_dataset.py --root /path/to/NIFTY_2026_DATA --checksums
```

### Validation Rules & Thresholds:
- **Manifest Integrity:** Verifies `_manifest.json` structural validity.
- **File Integrity:** Verifies file size and SHA-256 hashes against manifest metadata.
- **Partial vs Corrupt Detection:** Slices missing partitions from the full catalog are classified as `overall_status: partial` (valid slice), never falsely flagged as corrupt. Corrupt files are explicitly flagged with size or hash discrepancies.
- **ATM Delta Sanity:** Verifies $|\Delta_{\text{ATM}}| \in [0.42, 0.58]$ on options with moneyness $0.99 \le K/F \le 1.01$ and $\text{DTE} > 5$.
- **IV Solver Coverage:** Validates that solved IV coverage exceeds the documented $\ge 85.0\%$ threshold.
- **Futures Basis:** Checks $|\text{fut\_basis median}| \le 25.0$ pts only where matching futures data is available. If unavailable, reported as `checks_skipped: not_applicable`.
- **NaN Elimination:** Asserts zero NaNs across all Greek columns (`iv`, `delta`, `gamma`, `vega`, `theta`).
- **DoS Protection:** Quick validation skips SHA-256 calculation and explicitly records it in `checks_skipped`. Full SHA-256 calculation on the REST endpoint is restricted to platform administrators or executed via the CLI.

---

## 11. Authenticated REST API Reference

All endpoints are mounted under `/api/v1/market-data` and require a valid Bearer token (`Authorization: Bearer <TOKEN>`).

### Query Constraints & Bounded Execution:
- **Maximum Limit:** `limit` is bounded between 1 and 5000 records (`le=5000`).
- **Pagination Support:** Endpoints accept `offset: int = 0` for deterministic, gap-free pagination.
- **Date Window Bounding:** Range queries (`start_date` to `end_date`) cannot exceed **180 days** for minute-level queries, preventing runaway memory allocations. Exceeding windows return HTTP `400 Bad Request`.
- **Calendar Date Validation:** Validates existing calendar dates (rejects invalid dates e.g. Feb 31, invalid months, or start after end with HTTP 400).
- **Partition Pushdown:** Single-date queries directly target the specific monthly partition file (`year=YYYY/month=MM/part.parquet`), bypassing unrelated years/months completely.

### Endpoint Catalog:
- `GET /api/v1/market-data/availability`  
  Returns configuration status, discovered underlyings, date spans, and dataset flags.
- `GET /api/v1/market-data/datasets`  
  Returns array of `DatasetSummary` objects for all discovered underlyings.
- `GET /api/v1/market-data/validate?underlying=NIFTY`  
  Executes automated validation suite and returns `DatasetValidationReport`.
- `GET /api/v1/market-data/spot/points?underlying=NIFTY&limit=500&offset=0`  
  Retrieves authentic index point observations (`is_point=True`).
- `GET /api/v1/market-data/spot?underlying=NIFTY&timeframe=5m&limit=500&offset=0`  
  Retrieves chronological OHLCV candles (`is_derived=True`) with session-anchored resampling (09:15:00 IST open).
- `GET /api/v1/market-data/futures?underlying=NIFTY&expiry=2026-01-29&limit=500&offset=0`  
  Retrieves 1-minute futures bars with open interest (`oi`), volume, and contract symbol.
- `GET /api/v1/market-data/options/expiries?underlying=NIFTY&monthly_only=false`  
  Returns list of ISO expiry dates listed in the dataset.
- `GET /api/v1/market-data/options/strikes?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29`  
  Returns available strike prices quoted on that trading day.
- `GET /api/v1/market-data/options/chain?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&at_time=15:10`  
  Returns full option chain at that minute, including parity forward, ATM strike, Greeks, and contract prices.
- `GET /api/v1/market-data/options/contract?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=24000&right=CE&limit=500&offset=0`  
  Returns 1-minute historical bars for a single contract with Greeks (`iv`, `delta`, `gamma`, `vega`, `theta`).
- `GET /api/v1/market-data/options/straddle?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=24000&limit=500&offset=0`  
  Returns timestamp-joined synthetic straddle prices, net delta, average IV, and net theta burn.
- `GET /api/v1/market-data/options/expiry-depth?underlying=NIFTY&date=2026-01-15`  
  Analyzes market depth (strikes, rows, traded bars, median forward) across all expiries on that trading day.

---

## 12. Architectural Boundaries & Replay Truncation

- **Historical Data vs. Replay vs. Live:**
  - Historical data endpoints provide analytical REST queries into stored Parquet archives.
  - The Market Replay engine streams historical spot candles chronologically over WebSockets (`/ws/market`) into user-owned sessions with pause/speed controls.
  - Neither feature connects to live broker trade execution APIs.
- **Replay Truncation Safeguard:**
  - To prevent unbounded server memory exhaustion across concurrent user sessions, replay dataset size is capped at `MAX_REPLAY_CANDLES = 50,000`.
  - Truncation is made completely explicit to API consumers via status and start responses:
    * `is_truncated: bool`
    * `requested_start_date: Optional[str]`
    * `first_replay_timestamp: Optional[str]`
    * `last_replay_timestamp: Optional[str]`
    * `total_available_candles: int`
    * `candles_loaded: int`
    * `max_replay_limit: int` (50,000)
- **Options Backtesting Boundary:**
  - Single-instrument spot strategies can target historical `NIFTY` spot candles via `ParquetDataReader.load_candles("NIFTY")`.
  - Multi-leg options execution simulation (delta hedging, auto-assignment, margin, complex spreads) is partitioned for a dedicated future options-engine milestone. Contract-level historical data and Greeks are fully exposed for quantitative research.

---

## 13. Terms of Use & Licensing Notice

The dataset is governed by `TERMS.md` and provided strictly for educational and non-commercial algorithmic trading research. AlgoSphere does not redistribute, mirror, or expose the underlying Parquet files publicly. All API endpoints require authenticated user sessions. Server filesystem paths are strictly redacted (`location`) to preserve infrastructure privacy.
