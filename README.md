# AlgoSphere (algosphere-platform)
### Full-Stack Algorithmic Trading Research, Backtesting & Paper-Trading Platform (Web & Mobile)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688.svg)](https://fastapi.tiangolo.com)
[![Next.js: 14](https://img.shields.io/badge/Next.js-14.2-black.svg)](https://nextjs.org/)
[![TradingView](https://img.shields.io/badge/TradingView-Lightweight_Charts-blue.svg)](https://tradingview.github.io/lightweight-charts/)
[![Paper Trading](https://img.shields.io/badge/Execution-Paper_Trading_Only-brightgreen.svg)]()

---

## 📌 Executive Summary

**AlgoSphere** is an institutional-grade, multi-user quantitative algorithmic trading research and paper-trading terminal. Designed with a dark-first terminal aesthetic, it enables users to analyze historical market data, compute technical indicators, build visual strategy condition trees, perform historical backtesting with zero look-ahead bias, and execute simulated paper trades using virtual capital.

> **IMPORTANT DISCLAIMER:** AlgoSphere is strictly a research and simulation platform. The platform does not place real financial orders and never connects to live broker trade execution APIs.

---

## 🌟 Key Capabilities

1. **Dual Platform Experience (Web + Mobile App):**
   - **Responsive Web Terminal:** Multi-column layout optimized for wide desktop screens.
   - **Mobile-First App (PWA & Capacitor):** Native-like mobile experience with thumb-friendly bottom navigation, touch gestures, and packaging configs for iOS & Android.

2. **Historical Parquet Data Processing:**
   - Columnar market data processing with **PyArrow**.
   - Chronological sorting, missing-data handling, date-range filtering, and dynamic resampling (1m, 5m, 15m, 30m, 1h, 1d).

3. **TradingView Lightweight Charts:**
   - Multi-timeframe candlestick terminal with dynamic volume histogram and crosshair inspection.

4. **Pure Technical Indicator Engine:**
   - Reusable, deterministic calculations shared across charting, backtesting, and live evaluation:
   - **SMA, EMA, RSI (Wilder's), MACD, VWAP, Bollinger Bands, ATR**.

5. **Visual Rule-Based Strategy Builder:**
   - Construct complex multi-indicator strategies with AND/OR logic, crossovers, stop-loss %, target profit %, and position sizing.
   - Stored as validated, secure structured JSON (no arbitrary code execution).

6. **Zero Look-Ahead Bias Backtesting Engine:**
   - Signals generated at candle $i$ close execute at candle $i+1$ open.
   - Realistic cost model incorporating configurable slippage (0.05%) and flat brokerage charges (₹20 + statutory turnover fees).
   - Generates equity curves, drawdown curves, win rate, total trades, profit factor, and Sharpe ratios.

7. **Simulated Paper Trading & Virtual Portfolios:**
   - Isolated ₹10,00,000 virtual capital per user.
   - Real-time mark-to-market position valuation, realized P&L, unrealized P&L, and complete audit trail.

8. **Market Replay Engine:**
   - Chronological tick-by-tick and candle-by-candle replay at configurable speeds (1x to 50x) broadcasting over WebSockets (`/ws/market`).

9. **Multi-Year Historical Market & Options Dataset Integration (NIFTY 2024–2026):**
   - **Multi-Year Discovery:** Seamless auto-discovery of multi-year parent directories (`dataset/NIFTY_1MIN_YYYY/`) or single-year roots, unifying independent yearly roots into one logical dataset with partition collision detection (`DatasetConflictError`).
   - **Bounded Memory Streaming:** PyArrow row-group batch streaming (`iter_points`, `iter_candles`, `iter_futures`, `iter_contract_bars`) for memory-safe iteration across 200M+ rows with constant memory footprint.
   - **Decoupled Architecture:** Strict separation between public REST constraints (180-day window, 5,000 candle cap, authenticated) and internal quantitative research/backtesting (unrestricted multi-year continuous span).
   - **Contract-Aware Options & Greeks:** 1-minute historical options preserving contract identity, pre-computed Black-Scholes Greeks ($\Delta, \nu, \Theta, \Gamma$) and decimal Implied Volatility ($\sigma$), with SQL NULL semantics (zero NaNs).
   - **Parity Forward & Straddles:** Parity-forward ATM strike selection and minute-aligned CE/PE synthetic straddles.
   - **Spot Representation:** Authentic index point series (`GET /spot/points`) alongside session-anchored derived OHLC (`GET /spot`, `is_derived=True`, 09:15 IST open) with strict duplicate conflict checks (`SpotDataConflictError`).
   - **Automated Validation CLI:** Provenance and financial sanity verification (`scripts/validate_historical_dataset.py`) supporting quick checks and full SHA-256 checksum audit with child root isolation and server path sanitization.

10. **AWS Cloud-Native Foundation:**
   - Integration-ready for Amazon Aurora MySQL, DynamoDB portfolio state, S3 Parquet datasets, SQS ingestion queues, and Cognito identity tokens with automated local resilience.

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    subgraph Clients["Clients (Web & Mobile)"]
        WEB["Next.js WebApp (Desktop)"]
        MOB["Mobile App (PWA / Capacitor iOS & Android)"]
    end

    subgraph Edge["API & Real-time Ingress"]
        FASTAPI["FastAPI 0.165 Backend (EC2 / Docker)"]
        WS["WebSocket Channel (/ws/market)"]
    end

    subgraph Storage["Storage & AWS Foundation"]
        S3["Amazon S3 / Local Parquet (PyArrow)"]
        AURORA["Amazon Aurora MySQL / SQLite (ACID Records)"]
        DYNAMO["Amazon DynamoDB (Portfolio State)"]
        SQS["Amazon SQS (Market Ticks Queue)"]
        COGNITO["Amazon Cognito (User Auth)"]
    end

    subgraph Engines["Core Computational Engines"]
        IND["Technical Indicator Engine"]
        STRAT["Rule-Based Strategy Evaluator"]
        BT["Chronological Backtesting Engine"]
        PAPER["Paper-Trading Engine"]
        REPLAY["Market Replay Manager"]
    end

    WEB --> FASTAPI
    MOB --> FASTAPI
    WEB <--> WS
    MOB <--> WS

    FASTAPI --> IND
    FASTAPI --> STRAT
    FASTAPI --> BT
    FASTAPI --> PAPER
    FASTAPI --> REPLAY

    BT --> S3
    REPLAY --> S3
    PAPER --> AURORA
    PAPER -.-> DYNAMO
    REPLAY --> WS
    FASTAPI -.-> COGNITO
```

---

## 📁 Monorepo Layout

```
algosphere-platform/
│
├── frontend/                     # Next.js 14 App Router, Tailwind CSS, Lightweight Charts
│   ├── app/                      # Terminal, Strategies, Backtest, Portfolio, Analytics, Login
│   ├── components/               # Navbar, MobileBottomNav, TradingChart, OrderModal, ReplayControls
│   ├── lib/                      # Centralized API & WebSocket clients
│   ├── public/                   # PWA Manifest & App Icons
│   ├── capacitor.config.ts       # Native Mobile (iOS & Android) packaging
│   ├── Dockerfile
│   └── package.json
│
├── backend/                      # Python FastAPI Backend
│   ├── app/
│   │   ├── api/routes/           # Auth, Market, Watchlists, Strategies, Backtests, Orders, Portfolio, Analytics
│   │   ├── core/                 # Security (JWT, Cognito), Exceptions, Logging
│   │   ├── models/               # SQLAlchemy ORM Models (Users, Portfolios, Orders, Strategies, Backtests)
│   │   ├── schemas/              # Pydantic v2 validation schemas
│   │   ├── market_data/          # PyArrow Parquet reader & Market Replay Engine
│   │   ├── indicators/           # SMA, EMA, RSI, MACD, VWAP, Bollinger Bands, ATR
│   │   ├── strategy_engine/      # Conditions evaluator (Crossovers, AND/OR logic)
│   │   ├── backtesting/          # Zero look-ahead backtester & metrics calculator
│   │   ├── paper_trading/        # Simulated order matching & balance manager
│   │   ├── integrations/         # AWS S3, DynamoDB, SQS, Cognito adapters
│   │   ├── websocket/            # Real-time WebSocket connection manager
│   │   └── main.py               # Application entrypoint
│   ├── tests/                    # Pytest test suite (14 automated tests passing)
│   ├── requirements.txt
│   └── Dockerfile
│
├── data-pipelines/               # Historical Market Data Pipelines
│   ├── sample_data/              # Realistic Snappy Parquet 1m datasets (NIFTY50, RELIANCE, TCS, AAPL, etc.)
│   └── generate_sample_parquet.py
│
├── infrastructure/               # Cloud Infrastructure
│   └── aws/                      # CloudFormation template for AWS Lab Maker
│
├── docs/                         # Architecture, Database, API, and Mobile documentation
│   ├── architecture.md
│   ├── database-design.md
│   ├── api-reference.md
│   ├── mobile-guide.md
│   └── deployment.md
│
├── docker-compose.yml            # Multi-container orchestration
├── .env.example
├── .gitignore
├── LICENSE
└── README.md
```

---

## 🚀 Quick Start Guide

### Option 1: Docker Compose (Recommended)

```bash
# Clone the repository
git clone git@github.com:neerajshetye9/algosphere-platform.git
cd algosphere-platform

# Start full-stack containers
docker-compose up --build -d

# Open Terminal:
# Frontend Web App: http://localhost:3000
# Backend API Docs: http://localhost:8000/docs
```

### Option 2: Local Development Setup

#### 1. Backend Setup
```bash
# Create & activate Python virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r backend/requirements.txt

# (Optional) Point to Historical Market Dataset (e.g. NIFTY 2026)
export HISTORICAL_DATA_ROOT="/path/to/NIFTY_2026_DATA"

# Run dataset validation & provenance checks
python scripts/validate_historical_dataset.py

# Start backend server
uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --reload
```

#### 2. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```

---

## 🧪 Automated Testing

AlgoSphere comes with an automated test suite covering indicators, historical Parquet reading, strategy evaluation, backtesting metrics, simulated order matching, and multi-user data isolation:

```bash
source .venv/bin/activate
PYTHONPATH=. pytest backend/tests/ -v
```

**Results:**
```
backend/tests/test_auth_and_isolation.py::test_user_registration_and_isolation PASSED
backend/tests/test_indicators.py::test_sma PASSED
backend/tests/test_indicators.py::test_ema PASSED
backend/tests/test_indicators.py::test_rsi PASSED
backend/tests/test_indicators.py::test_macd PASSED
backend/tests/test_indicators.py::test_vwap PASSED
backend/tests/test_indicators.py::test_bollinger_bands PASSED
backend/tests/test_indicators.py::test_atr PASSED
backend/tests/test_paper_trading.py::test_paper_trading_buy_and_sell PASSED
backend/tests/test_paper_trading.py::test_insufficient_funds_rejection PASSED
backend/tests/test_parquet_reader.py::test_parquet_load_nifty PASSED
backend/tests/test_parquet_reader.py::test_parquet_resampling PASSED
backend/tests/test_parquet_reader.py::test_parquet_date_filter PASSED
backend/tests/test_strategy_and_backtest.py::test_backtest_execution PASSED

======================== 14 passed in 4.43s ========================
```

---

## 📱 Mobile App (PWA & Native Capacitor)

AlgoSphere is fully responsive and supports smartphone installation:
- **PWA:** Open on iPhone Safari or Android Chrome and select **"Add to Home Screen"**.
- **Native Android / iOS:** See [docs/mobile-guide.md](docs/mobile-guide.md) for Capacitor build instructions.

---

## 🛡️ Security & Multi-Tenant Data Isolation

- Authenticated user IDs are strictly derived from validated JWT / Cognito token claims (`sub`).
- Backend authorization policies strictly ensure users cannot access or view another user's portfolios, strategies, orders, or watchlists.
- All simulated financial transactions use atomic database commits with audit logging.

---

## 📄 License
This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
