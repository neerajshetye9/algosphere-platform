# AlgoSphere — Historical Market Dataset Integration Guide

## 1. Overview & Objective

AlgoSphere provides high-performance, contract-aware integration for multi-asset historical market datasets, specifically supporting the **NIFTY 50 (2026)** 1-minute historical dataset alongside spot and multi-expiry futures.

The integration is architected without altering raw Parquet files, without compromising authentication or tenant boundaries, and without breaking existing single-file Parquet reading, backtesting, or paper-trading replay.

---

## 2. Dataset Architecture & Directory Layout

The historical dataset uses Polars lazy scanning with Hive directory partitioning. It is kept separate from the repository source code and configured via an environment variable.

```text
<HISTORICAL_DATA_ROOT>/
│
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
│       ├── futures_1min_2020.parquet
│       └── ...
│       └── futures_1min_2026.parquet # Continuous multi-expiry futures minute bars
│
└── options/
    └── underlying=NIFTY/
        └── year=2026/
            ├── month=01/
            │   └── part.parquet      # 1-minute contract bars with pre-computed Greeks & IV
            ├── month=02/
            │   └── part.parquet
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

## 4. Environment Configuration & Setup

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

## 5. Verification & Provenance Script

AlgoSphere includes an automated validation CLI script:

```bash
# Quick validation on local dataset:
.venv/bin/python scripts/validate_historical_dataset.py --root /path/to/NIFTY_2026_DATA

# Full validation including SHA256 checksums:
.venv/bin/python scripts/validate_historical_dataset.py --root /path/to/NIFTY_2026_DATA --checksums
```

### Verification Checks:
1. **Partition Discovery:** Validates present monthly partitions against manifest catalog. Partial downloads (e.g. 10 months of 2026 out of 84 in full history) are recognized as valid slices.
2. **ATM Delta Sanity:** Verifies $|\Delta_{\text{ATM}}| \approx 0.50$ (validating Greeks were derived from forward).
3. **Futures Basis Sanity:** Verifies $\text{fut\_basis} \approx 0$ on matching expiries.
4. **NaN Elimination:** Confirms zero `NaN` occurrences across all numeric columns.
5. **Checksums (Optional):** Validates byte size and SHA-256 digests against `_manifest.json`.

---

## 6. Authenticated REST API Reference

All endpoints are mounted under `/api/v1/market-data` and require a valid Bearer token (`Authorization: Bearer <TOKEN>`).

### A. Availability & Summaries
- `GET /api/v1/market-data/availability`  
  Returns configuration status, discovered underlyings, date spans, and dataset flags.
- `GET /api/v1/market-data/datasets`  
  Returns array of `DatasetSummary` objects for all discovered underlyings.
- `GET /api/v1/market-data/validate?underlying=NIFTY`  
  Executes automated validation suite and returns `DatasetValidationReport`.

### B. Spot Market Data
- `GET /api/v1/market-data/spot?underlying=NIFTY&timeframe=5m&start_date=2026-01-01&end_date=2026-01-31&limit=500`  
  Retrieves chronological OHLCV candles with session-anchored resampling (09:15:00 IST open). Returns standard `Candle` schema.

### C. Futures Market Data
- `GET /api/v1/market-data/futures?underlying=NIFTY&expiry=2026-01-29&limit=500`  
  Retrieves 1-minute futures bars with open interest (`oi`), volume, and contract symbol.

### D. Options Market Data
- `GET /api/v1/market-data/options/expiries?underlying=NIFTY&monthly_only=false`  
  Returns list of ISO expiry dates listed in the dataset.
- `GET /api/v1/market-data/options/strikes?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29`  
  Returns available strike prices quoted on that trading day.
- `GET /api/v1/market-data/options/chain?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&at_time=15:10`  
  Returns full option chain at that minute, including parity forward, ATM strike, Greeks, and contract prices.
- `GET /api/v1/market-data/options/contract?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=24000&right=CE`  
  Returns 1-minute historical bars for a single contract with Greeks (`iv`, `delta`, `gamma`, `vega`, `theta`).
- `GET /api/v1/market-data/options/straddle?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=24000`  
  Returns timestamp-joined synthetic straddle prices, net delta, average IV, and net theta burn.
- `GET /api/v1/market-data/options/expiry-depth?underlying=NIFTY&date=2026-01-15`  
  Analyzes market depth (strikes, rows, traded bars, median forward) across all expiries on that trading day.

---

## 7. Replay & Backtesting Integration

- **Replay Adapter:** `ReplaySession` automatically resolves `NIFTY` spot candles from the historical dataset when `symbol="NIFTY"` is loaded. Replay sessions maintain strict user ownership, WebSocket quote isolation, and speed control.
- **Backtesting Integration:** Single-instrument strategies can target `NIFTY` spot data via `ParquetDataReader.load_candles("NIFTY", timeframe="1m")`.
- **Options Backtesting Boundary:** Multi-leg options execution remains separated for a future options backtesting milestone. Contract-level historical data and Greeks are fully exposed for quantitative research.

---

## 8. Implementation Status & Limitations

### Fully Implemented and Tested:
- [x] Manifest parsing, partial download recognition, and missing partition detection.
- [x] Contract-aware multi-contract row preservation on identical timestamps.
- [x] Parity-forward ATM strike selection.
- [x] Timestamp-aligned CE/PE straddles with net Greeks.
- [x] Unsolved Greeks NULL semantics (no NaNs).
- [x] Spot reader with NSE session-anchored resampling (09:15 IST).
- [x] Multi-expiry futures reader.
- [x] Authenticated `/api/v1/market-data/*` API endpoints.
- [x] Fallback integration into `ParquetDataReader` and `ReplaySession`.
- [x] Automated CLI validator (`scripts/validate_historical_dataset.py`).
- [x] 11 dedicated automated test suites (`backend/tests/test_historical_dataset.py`).

### Validated on Real Dataset:
- Validated against `/home/neerajshetye/TY/AWS/Dataset/nifty-1min-2026`:
  - 10 months (2026-01-01 to 2026-10-23).
  - 65,173,890 options rows across 49 expiries.
  - ATM $|\Delta| = 0.4961$ (OK), $\text{fut\_basis}$ median $= +4.35$ pts (OK), zero NaNs (OK).

### Future Work:
- Multi-leg options execution simulation engine (slippage, margin, assignment).
- Multi-asset expansion when BANKNIFTY or SENSEX archives are provided.

---

## 9. Terms of Use & Licensing Notice

The dataset is governed by `TERMS.md` and provided strictly for educational and non-commercial algorithmic trading research. AlgoSphere does not redistribute, mirror, or expose the underlying Parquet files publicly. All API endpoints require authenticated user sessions.
