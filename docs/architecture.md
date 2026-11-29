# AlgoSphere — Architecture & System Design

## 1. System Overview
**AlgoSphere** is a multi-user algorithmic trading research, backtesting, and paper-trading terminal built for both web browsers and mobile platforms (PWA & native Capacitor wrappers).

The platform guarantees:
- **Zero Real Orders:** Simulated paper trading only with isolated virtual capital.
- **Zero Look-Ahead Bias:** Historical signals execute at the next candle open.
- **Data Isolation:** Complete multi-tenant privacy enforced via JWT / Cognito sub claims.

---

## 2. Architecture Diagram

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
        IND["Technical Indicator Engine (SMA, EMA, RSI, MACD, etc.)"]
        STRAT["Rule-Based Strategy Evaluator"]
        BT["Chronological Backtesting Engine"]
        PAPER["Paper-Trading Engine (Virtual Balances, P&L)"]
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

## 3. Data Flow

### A. Market Replay & Charting
1. User selects symbol (e.g. `NIFTY50`) and timeframe (`5m`).
2. PyArrow streams columnar Parquet data from S3/local datasets applying date filtering and projection pushdown.
3. Lightweight Charts renders candlesticks and volume.
4. When replay is activated, `MarketReplayManager` steps through candles at configurable speed (1x to 50x) broadcasting quotes across `/ws/market`.

### B. Strategy Backtesting
1. User designs entry/exit conditions using structured JSON criteria.
2. `BacktestEngine` loads historical candles.
3. Zero look-ahead rule: Condition evaluated on candle `i` close triggers order execution at candle `i+1` open.
4. Intraday Stop Loss & Target are checked on bar High/Low.
5. Metrics (Win rate, Sharpe ratio, Max Drawdown, Profit Factor) and equity curve are computed and persisted.

### C. Paper Trading
1. User clicks BUY or SELL on the terminal.
2. `PaperTradingEngine` checks available virtual funds (default: ₹10,00,000).
3. Applies slippage (+/- 0.05%) and flat brokerage (₹20 + 0.003% statutory turnover fees).
4. Atomically updates `VirtualPortfolio`, `Position`, and logs `Order` and `Trade`.
