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
