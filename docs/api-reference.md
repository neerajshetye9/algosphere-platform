# AlgoSphere — API Reference

All REST endpoints are versioned under `/api/v1`.

## Authentication & Users
- `POST /api/v1/auth/register` — Register a new trader account
- `POST /api/v1/auth/login` — Authenticate and receive JWT access token
- `GET /api/v1/auth/me` — Retrieve current user profile and preferences
- `PUT /api/v1/auth/preferences` — Update default chart timeframe and theme

## Market Data & Replay
- `GET /api/v1/market/instruments` — Retrieve tradeable instruments (NSE, NASDAQ)
- `GET /api/v1/market/quotes` — Retrieve latest quotes with price change & percentage
- `GET /api/v1/market/candles?symbol=NIFTY50&timeframe=5m` — Fetch OHLCV candles from Parquet (Local or S3)
- `POST /api/v1/market/replay/control` — Control market replay (`start`, `pause`, `resume`, `stop`, `set_speed`, `status`) strictly authenticated per user session
- `GET /api/v1/market/replay/status` — Get status, current index, and progress for the authenticated user's replay session

## Historical Dataset & Options Research (Authenticated)
All endpoints require `Authorization: Bearer <TOKEN>` and enforce bounded execution (max window 180 days, limit ≤ 5,000 records, offset pagination).
- `GET /api/v1/market-data/availability` — Check historical dataset availability, discovered underlyings, root paths, and multi-year status
- `GET /api/v1/market-data/datasets` — Summary of all discovered dataset roots, trading spans, row counts, and partition counts
- `GET /api/v1/market-data/validate?underlying=NIFTY&check_checksums=false` — Financial integrity and sanity audit (ATM delta, IV coverage, zero NaNs, futures basis; SHA-256 restricted to admin/CLI)
- `GET /api/v1/market-data/spot/points?underlying=NIFTY&limit=500&offset=0` — Authentic index observation point series (`is_point=True`)
- `GET /api/v1/market-data/spot?underlying=NIFTY&timeframe=5m&limit=500&offset=0` — Session-anchored derived OHLCV candles (`is_derived=True`, 09:15 IST open)
- `GET /api/v1/market-data/futures?underlying=NIFTY&expiry=YYYY-MM-DD&limit=500&offset=0` — 1-minute futures bars with contract volume & open interest
- `GET /api/v1/market-data/options/expiries?underlying=NIFTY&monthly_only=false` — All listed weekly and monthly option expiration dates
- `GET /api/v1/market-data/options/strikes?underlying=NIFTY&date=YYYY-MM-DD&expiry=YYYY-MM-DD` — Strike prices traded on the specified trading date
- `GET /api/v1/market-data/options/chain?underlying=NIFTY&date=YYYY-MM-DD&expiry=YYYY-MM-DD&at_time=HH:MM` — Snapshot option chain at exact minute with parity forward, ATM strike, Greeks, and contract marks
- `GET /api/v1/market-data/options/contract?underlying=NIFTY&date=YYYY-MM-DD&expiry=YYYY-MM-DD&strike=24000&right=CE&limit=500&offset=0` — 1-minute single contract bars with Black-Scholes Greeks (`iv`, `delta`, `gamma`, `vega`, `theta`)
- `GET /api/v1/market-data/options/straddle?underlying=NIFTY&date=YYYY-MM-DD&expiry=YYYY-MM-DD&strike=24000&limit=500&offset=0` — Exact-minute inner-joined CE/PE synthetic straddle bars, net delta, and theta burn
- `GET /api/v1/market-data/options/expiry-depth?underlying=NIFTY&date=YYYY-MM-DD` — Market depth across all expiries on a given trading date

## Watchlists
- `GET /api/v1/watchlists` — List user's custom watchlists
- `POST /api/v1/watchlists` — Create a new watchlist
- `DELETE /api/v1/watchlists/{id}` — Delete a watchlist
- `POST /api/v1/watchlists/{id}/items` — Add a symbol to watchlist
- `DELETE /api/v1/watchlists/{id}/items/{symbol}` — Remove a symbol from watchlist

## Visual Strategies
- `GET /api/v1/strategies` — List user's saved algorithmic strategies
- `POST /api/v1/strategies` — Create a new strategy rule set
- `GET /api/v1/strategies/{id}` — Get strategy configuration
- `PUT /api/v1/strategies/{id}` — Update an existing strategy
- `DELETE /api/v1/strategies/{id}` — Delete a strategy

## Backtesting Engine
- `POST /api/v1/backtests/run` — Run chronological historical backtest against Parquet data
- `GET /api/v1/backtests` — List previous backtest job summaries
- `GET /api/v1/backtests/{job_id}` — Get detailed metrics, equity curve & trade logs

## Paper Trading Orders & Portfolio
- `POST /api/v1/orders` — Place a simulated paper-trading order (Market, Limit, StopLoss) with reservation validation
- `DELETE /api/v1/orders/{order_id}` — Cancel a pending simulated order and release reservations
- `POST /api/v1/orders/process-ticks` — Event-driven trigger to evaluate and fill pending orders against new price updates
- `GET /api/v1/orders` — View order book
- `GET /api/v1/trades` — View filled trades history
- `GET /api/v1/portfolio` — Real-time virtual balance, equity, and positions
- `POST /api/v1/portfolio/reset` — Reset virtual balance back to ₹10,00,000

## Real-Time WebSocket Channel
- `ws://<host>:8000/ws/market`
  - Client subscription payload: `{"action": "subscribe", "symbols": ["NIFTY50", "RELIANCE"]}`
  - Server broadcasts: `{"type": "QUOTE_UPDATE", "data": { ...quote }}`
