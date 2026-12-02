# AlgoSphere product reference and implementation plan

## Repository inspection

- Branch: `feat/nifty-historical-dataset-integration` (tracks `origin/feat/nifty-historical-dataset-integration`); working tree was clean at inspection.
- Frontend: Next.js 14 / React 18 / TypeScript. Routes include dashboard, strategies, backtest, portfolio, analytics, and login.
- Charting: `frontend/components/TradingChart.tsx` mounts the `openalgo-charts` 2.7.5 widget. Its custom feed reads the existing authenticated candle API, backed by Parquet history, and converts exchange wall times for Asia/Kolkata display. The widget supplies timeframes, chart types, an indicator picker, 90 drawing tools, crosshair/zoom/scroll and persisted drawings.
- Backend: FastAPI with SQLAlchemy models, REST APIs, authenticated WebSocket, Parquet historical dataset readers, replay manager, indicator engine, strategy evaluator, backtest engine, and paper trading engine.
- Strategy persistence: API and database model already support entry/exit condition groups with AND/OR logic, indicator parameters, stop/target, and position size. The UI has starter templates and a form, but needs a more expressive editor and edit flow.
- Backtesting: existing engine executes next-bar-open fills, costs, stop/target checks, trade records and equity curve. Metrics include return, win rate, drawdown, profit factor and Sharpe. Keep this engine and improve presentation/validation.
- Replay: manager loads chronologically ordered Parquet candles and emits authenticated session-scoped `REPLAY_QUOTE_UPDATE` messages. The dashboard currently consumes only `QUOTE_UPDATE`, so replay is not reflected in its chart. Replay controls do not expose the session timestamp/progress or stepping.
- Paper trading and analytics APIs/models exist; no live broker execution should be added.
- Tests exist for historical data, replay, indicators, backtesting, paper trading, auth/isolation and security. No frontend test runner is currently configured.

## Feature comparison matrix

| Area | Existing implementation | Reference pattern | Gap | Proposed implementation | Main files |
|---|---|---|---|---|---|
| Candles and volume | OpenAlgo Charts widget fed from candle API and Parquet | OpenAlgo Charts provides a broad widget; Lightweight Charts is a lean core; KLineChart bundles studies and drawings | Latest date range may fall beyond the configured historical dataset | Use one engine and seed the latest genuine bars when the requested current-date window is outside Parquet coverage | `frontend/components/TradingChart.tsx`, dashboard and WebSocket |
| Indicators | Backend definitions remain the strategy/backtest source; widget registers 113 built-in indicators | OpenAlgo Charts provides indicator picker/settings and pane lifecycle; TA-Lib and `ta` are calculation references | Formula parity between chart display and backend decisions is not yet verified for every indicator | Keep backend as execution source of truth; verify matching definitions before claiming parity | `backend/app/indicators/*`, `frontend/components/TradingChart.tsx` |
| Drawing and markers | Widget provides 90 drawing tools, persisted drawings, crosshair and navigation; replay bars stream into chart | OpenAlgo Charts includes anchor-based drawing persistence | Simulated/backtest trades and SL/target are not yet mapped to chart markers | Add host-sourced simulated trade markers after mapping existing APIs; keep drawings instrument-scoped | `frontend/components/TradingChart.tsx`, dashboard/backtest pages |
| Strategy builder | Existing saved strategies, AND/OR condition groups, operators and indicator parameters | OpenAlgo Flow uses React Flow/xyflow nodes; Algo Visualizer is a visual strategy example; Blockly generates structured programs from blocks | Existing form is compact and limited; update/duplicate and validation UX need strengthening | Preserve JSON schema/API; improve row-based groups and save/edit/duplicate/validation before considering node editor | `frontend/app/strategies/page.tsx`, `frontend/lib/api.ts`, `backend/app/api/routes/strategies.py`, schemas |
| Backtests | Existing event loop, next-bar-open fills, cost model, trade list, equity series and risk metrics | VectorBT favors vectorized parameter research; Backtesting.py offers single-instrument bar iteration/optimization; Backtrader uses analyzers and event-driven feeds; Lean/Zipline are full frameworks | Results UI and comparison/parameter workflows need improvement; replacement adds risk and is unnecessary | Retain engine; display equity/trades/markers and improve diagnostics. Only add optimization after runtime/data limits are measured | `backend/app/backtesting/*`, `frontend/app/backtest/page.tsx` |
| Replay | Parquet-backed manager, speed/pause/resume/stop, scoped WebSocket messages; now supports exact selected-bar start timestamps | Trading chart products emphasize selecting a bar, then advancing the chart to the end of available history | Older selections were ignored and playback always began at the manager's default window; speed UI was capped at 10x | Capture a chart bar click, send its IST timestamp to the existing replay manager, retain forward bars from that point and allow up to the engine's 50x cap | `backend/app/market_data/replay.py`, replay schema/route, replay controls and chart component |
| Paper trading | Virtual portfolio, orders, positions, fills, P&L and tick processing; replay orders now use the session's last emitted candle and replay bars trigger pending orders | OpenAlgo provides broker normalization and order state workflows; StockYard is a full-stack product reference | Replay orders previously used the dataset's final price; pending replay orders and position mark-to-market were disconnected | Replay-only authenticated order route, OHLC-aware pending limit/stop evaluation, replay mark-to-market and in-app order status refresh; no real order route | replay order API, `backend/app/paper_trading/engine.py`, `backend/app/main.py`, order modal and dashboard |
| Price alerts | No persisted price alert feature | Trading chart alerts notify when a threshold is crossed | Need replay-aware alerts and user feedback | Browser-local, one-shot above/below replay alerts with local persistence, in-app toast, and browser notification permission | `frontend/components/ReplayAlertsPanel.tsx`, dashboard |
| Portfolio analytics | Summary/analytics APIs and portfolio/analytics routes | eJournal highlights equity, daily calendar, trade log and per-trade chart review; StockYard presents integrated portfolio workflows | Need a richer time-series breakdown and strategy-level views | Build from persisted trades and API metrics; daily/monthly P&L, durations and best/worst trade views | `backend/app/api/routes/analytics.py`, `frontend/app/analytics/page.tsx`, `frontend/app/portfolio/page.tsx` |
| Broker data | WebSocket market endpoint and normalized quote schema; no selected provider adapter | Official Upstox Python SDK documents historical candles and WebSocket streaming; OpenAlgo demonstrates adapter normalization/reconnect patterns | No authenticated provider lifecycle or feed status implementation | Keep this as a separate adapter phase after reliable replay; use credentials only in environment/config and route feed into quotes/paper simulation | `backend/app/market_data/` (new adapter boundary), config and websocket |

## Reference assessment and integration choices

- **Charts:** Selected OpenAlgo Charts 2.7.5 (Apache-2.0); installed package registers 113 indicators and 90 drawing tools. It replaces the prior single chart engine; no competing engine is integrated. The documented custom feed connects it to existing AlgoSphere APIs. OpenAlgo application source is AGPL-3.0, so no AGPL application source is copied. The widget's optional trade/order tier is not enabled.
- **Strategy building:** OpenAlgo Flow/xyflow offers node-graph editing; Blockly offers block programming. Both are suitable future UI options, but neither is needed for the current JSON condition model. Retain the existing API/model and improve the form first. xyflow is MIT; Blockly is Apache-2.0.
- **Backtesting:** VectorBT, Backtesting.py, Backtrader, Lean and Zipline demonstrate vectorized/event-driven execution and analyzers. Existing AlgoSphere has a purpose-built engine with explicit fill semantics and tests. Do not add a second engine before differential validation. Backtesting.py is AGPL-3.0; vectorbt's repository has additional licensing terms; confirm exact licenses before any dependency decision. Other projects have their own license terms and should be assessed from their checked-in license files before reuse.
- **Indicators:** TA-Lib Python, `ta`, pandas-ta-classic and Tulip Indicators are catalogs/reference implementations, not required dependencies. AlgoSphere already has all indicators relevant to the strategy API; maintain one tested definition source to prevent chart/backtest discrepancies.
- **Portfolio:** eJournal's equity curve, calendar P&L, sortable trade log and entry/exit review are strong product references. Implement using the existing analytics and trade APIs.
- **Broker data:** Upstox's official SDK is a candidate data adapter only. Current task scope should not require credentials; no SDK integration or live trading is enabled by this plan. Normalize broker prices into existing market quote/candle interfaces and paper simulation only.
- **Complete trading apps:** OpenAlgo, StockYard, trading-system and ai-trading-platform are broad product references. Reuse their workflow ideas, not their source trees. OpenAlgo is AGPL-3.0; verify all other source licenses at the repositories before copying any implementation.

## Phased plan

1. **Chart/replay (current slice):** use OpenAlgo Charts with the existing authenticated historical candle feed and replay stream; retain the Parquet reader and replay manager.
2. **Strategy builder:** add condition rows/groups, indicator parameter editing, save/edit/duplicate and client/server validation without breaking current strategy payloads.
3. **Backtesting:** improve run configuration, equity/trade visualizations and markers; verify all metrics against existing tests and configured Parquet history.
4. **Paper trading:** ensure replay or a future normalized data adapter can drive virtual orders, positions and P&L; never route real orders.
5. **Product polish:** improve portfolio analytics, dashboard states, watchlists, errors and responsive presentation.

## Files expected for the first implementation slice

- `frontend/components/TradingChart.tsx` — OpenAlgo widget, actual Parquet candle feed, indicator/drawing UI and replay series updates.
- `frontend/lib/websocket.ts` — authenticated session subscription support if not already supplied by caller.
- `frontend/app/dashboard/page.tsx` and `frontend/components/ReplayControls.tsx` — consume session replay events and show replay status.
- `frontend/lib/api.ts` — replay status/start parameters as required.
- `docs/product_reference_and_plan.md` — this inspection and comparison record.

`openalgo-charts` 2.7.5 is the only added chart dependency; npm metadata declares Apache-2.0 and no runtime dependencies. License and attribution details are in `docs/third_party_notices.md`; no OpenAlgo application source is copied.

## Implemented in this inspection pass

- Replaced the custom Lightweight Charts view with one `openalgo-charts` widget, exposing 113 indicators, 90 drawing tools, toolbar/timeframe/chart-type controls, crosshair, zoom/scroll and widget persistence.
- Connected its feed to authenticated AlgoSphere candle APIs and genuine Parquet history. If the current-date window is beyond the dataset, the feed seeds the latest real bars; it does not fabricate data.
- Retained authenticated replay subscriptions and backend controls. Replay bars update the chart and the current timestamp is shown in IST. No chart order callback or live-order path is enabled.
- Added chart-click replay start selection: the selected bar's timestamp is sent to the existing replay manager, which begins at that candle and advances through its bounded forward history. Replay speed controls now expose the engine's 1x to 50x range.
- Connected replay candle OHLC to owner-scoped paper order evaluation and position mark-to-market. Replay market orders use the last emitted replay close; pending limits/stops can trigger against replay candle ranges. The dashboard refreshes virtual positions, orders and trades during replay.
- Added one-shot replay price alerts with local browser persistence, in-app notification and optional desktop/browser notifications.

## Verification and remaining work

- `npm run build` — passed after the replay order and alert UI changes.
- `.venv/bin/python -m pytest backend/tests/test_replay_paper_integration.py backend/tests/test_paper_trading_advanced.py backend/tests/test_concurrency_and_locking.py backend/tests/test_replay_selected_start.py backend/tests/test_parquet_and_replay.py -q` — 12 passed, 1 skipped.
- Verified selected replay start against configured NIFTY50 Parquet bars; replay began at the chosen 5-minute candle and loaded the remaining 73 bars from that session.
- System-Python pytest collection failed because that interpreter lacks `email-validator`; the repository `.venv` has the needed dependencies and the selected tests passed there.
- There is no frontend E2E runner, so chart pointer interactions and replay rendering still need a browser walkthrough. In the inspected dataset NIFTY history ends 2026-10-23; the chart uses the latest available rows when the default window falls after that date.
- The indicator catalog is for analysis; backend formulas remain the strategy/backtest source of truth, and full formula parity is not asserted. Backtest/paper fill markers and stop/target overlays are not yet mapped to chart series. No broker credential or live order support was introduced.

## Upstox market-data and shared-feed follow-up (2026-12-02)

### Repository and deployment findings

- Current branch remains `feat/nifty-historical-dataset-integration`, at the pre-existing `d9765aa` commit. This work was not committed, pushed, merged, or deployed.
- The tree already had uncommitted chart/replay/paper-trading changes from the earlier implementation. They were preserved while this follow-up was applied.
- Existing historical Parquet and multi-year dataset services remain the archive source of truth. The new Upstox cache uses its own directory, hashed canonical instrument keys, Parquet files, coverage sidecars, and schema provenance. No historical dataset, manifest, or provenance record was rewritten.
- Deployment currently has `infrastructure/aws/cloudformation_lab.yaml`; there is no AWS CDK app, RDS migration workflow, Secrets Manager integration, or production Redis deployment definition in this branch.

### Upstox feature matrix

| Area | Existing implementation | Added now | Remaining gap |
|---|---|---|---|
| Historical candles | Curated Parquet readers, NIFTY archive, authenticated history APIs | V3 canonical-key client; documented unit/interval validation and date pagination; paced requests; 429/5xx/network retries; IST timestamps; deduplication; isolated atomic Parquet cache; authenticated candles and unified local-first endpoint | Historical gap repair is coverage-window based; market-session gap diagnosis and scheduled bulk ingestion are not implemented |
| Instruments | Small seeded `Instrument` table keyed by app display symbol | Upstox BOD JSON/GZIP refresh; canonical-key parser; NSE/BSE/MCX segments returned in the source; expiry/strike/lot/tick/underlying/type; searchable local mirror; failed refresh leaves previous master intact | Master refresh is a manual command; it is not imported into the SQL instrument table or scheduled. Account entitlements remain provider-controlled |
| Live feed | Authenticated browser WebSocket manager, no upstream provider connection | Optional V3 feed worker; official authorization URL; Protobuf decoding from the official Python SDK package; verified-TLS WebSocket transport; reconnect/backoff; Redis lease elects one publisher; bounded Redis Stream plus Pub/Sub fanout; explicit capped key allowlist | Dynamic reference-counted subscriptions from user demand, token refresh, status UI, reconnect catch-up, and feed-derived candle persistence/aggregation remain |
| Paper execution | Existing internal paper engine and replay integration | Lease-holder passes normalized V3 LTP events to the existing paper engine using its app-symbol mapping; no Upstox order API is called | Full quote-aware execution, bid/ask spread and size-aware partial-fill model are not complete. No live connection was tested without credentials |
| User isolation | Existing authentication and owner-filtered REST/WebSocket replay handling | New historical APIs require authenticated users; live feed is shared as public market data while user portfolios remain in the existing per-user engine | Cross-user tests for every new live-feed and funds workflow still need expansion |
| AWS | Existing CloudFormation lab template and optional AWS adapters | Local Compose Redis service and persistent cache path configuration | CDK stacks for EC2/RDS/S3/Cognito/IAM/CloudWatch, production secrets, and migration/deploy automation remain unimplemented |

### Architecture added

```mermaid
flowchart LR
    USER[Authenticated user] --> API[FastAPI historical API]
    API --> LOCAL[Existing Parquet archives]
    API --> CACHE[Separate Upstox history Parquet cache]
    CACHE --> V3HTTP[Upstox Historical Candle V3]

    V3WS[Upstox Market Feed V3] --> OWNER[Lease-holder feed worker]
    OWNER --> BUS[Redis Stream and Pub/Sub]
    BUS --> APIWORKERS[FastAPI WebSocket workers]
    APIWORKERS --> USER
    OWNER --> PAPER[Existing internal paper engine]
```

The official V3 historical docs specify 1–300 minute, 1–5 hour, and daily/weekly/monthly intervals, with history floors and different maximum range windows. The client implements those limits; the historical API also documents 50 requests/sec, 500/min, and 2,000/30 minutes, while this client paces itself at one request/sec by default. See [Historical Candle V3](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/).

The official live feed is Protobuf over WebSocket. Standard accounts have two connection slots and mode-dependent subscription limits. This implementation uses a single lease-held publisher and an allowlist, not a separate Upstox socket per browser; see [Market Data Feed V3](https://upstox.com/developer/api-documentation/v3/get-market-data-feed/) and [feed authorization](https://upstox.com/developer/api-documentation/get-market-data-feed-authorize-v3/).

The BOD master source is JSON/GZIP and recommends `instrument_key` because exchange tokens can be reused; see [Upstox Instruments](https://upstox.com/developer/api-documentation/instruments/). Expired derivative APIs are documented as an Upstox Plus feature and were not wired without entitlement confirmation; see [Expired Instruments](https://upstox.com/developer/api-documentation/announcements/expired-instruments-api/).

### Files introduced or extended for this follow-up

- `backend/app/market_data/upstox_historical.py` — V3 range limits, HTTP retries/pacing, parsing, cache, provenance.
- `backend/app/market_data/upstox_instruments.py` — BOD master refresh and search store.
- `backend/app/market_data/upstox_feed.py` — authorized V3 feed, protobuf normalization, lease-held publish loop.
- `backend/app/market_data/redis_bus.py` — bounded tick stream, cross-worker Pub/Sub and owner lease.
- `backend/app/api/routes/upstox_data.py` — authenticated instrument, Upstox history, and unified history endpoints.
- `backend/app/config.py`, `backend/app/main.py`, `backend/app/websocket/manager.py` — opt-in config, feed lifecycle/fanout, paper tick hook.
- `docker-compose.yml`, `backend/requirements.txt`, `.env.example` — Redis and server-side configuration.
- `frontend/lib/websocket.ts`, `frontend/app/dashboard/page.tsx` — selected-symbol subscriptions and live quote display.
- `backend/tests/test_upstox_historical.py`, `backend/tests/test_upstox_instruments.py`, `backend/tests/test_redis_market_bus.py` — pagination, retry, timezone, cache, master, protobuf, bus and lease tests.
- `docs/upstox-market-data.md` — operator setup and remaining limitations.

### Dependency/licence choice

- Added `redis>=5,<7` for Redis Streams/Pub/Sub and the lease primitive.
- Added `upstox-python-sdk==2.23.0` (MIT) only to use its generated V3 protobuf definition. The app uses its own TLS-verified async WebSocket transport and does not invoke SDK order or portfolio APIs. Notice is recorded in `docs/third_party_notices.md`.
- Redis is optional outside Docker Compose. Live feed mode remains disabled by default and requires an explicit server-side access token, Redis URL, and canonical instrument-key allowlist.

### Verification

- `PYTHONPATH=. .venv/bin/pytest -q backend/tests` — 138 passed, 1 skipped.
- Focused Upstox and Redis tests — 10 passed.
- `npm run build` — passed after fixing a TypeScript downlevel-iteration incompatibility in the market subscription set.
- FastAPI import check — passed, 17 routes registered.
- `docker-compose.yml` parsed successfully as YAML; `git diff --check` passed.
- A live Upstox authorization/WebSocket session was not tested because no credential was supplied. Redis behavior was tested with a fake client, not a running Redis service.

### Known limitations and recommended next work

1. Confirm the account’s market-data terms for the intended multi-user capstone demo. Upstox currently notes business API onboarding is paused pending third-party platform clarification; do not expose the feed publicly without approval under the account/data license. See [Upstox API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/).
2. Add token refresh/rotation through a secret provider and a feed connection/status panel.
3. Replace the operator key allowlist with a reference-counted subscription registry bounded by actual account mode/plan limits.
4. Add Redis Stream replay/catch-up and a distributed historical-request limiter before running multiple ingestion workers.
5. Build session-aware normalized live candle aggregation and persist it separately with source timestamps and quality flags.
6. Add AWS CDK and RDS-backed production deployment only after confirming current budget, user-pool, and market-data entitlements. Current default app database is SQLite; the new file cache persists on the Compose backend volume, not an AWS S3 bucket.
7. Complete UI execution workflows, option-chain/multi-leg simulator, product-specific effective-date charges, chart SL/TP lines, and the full financial/audit tests from the project request. These were not added in this data-infrastructure slice.
