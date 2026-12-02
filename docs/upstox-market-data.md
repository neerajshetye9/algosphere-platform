# Upstox market-data foundation

AlgoSphere remains paper-trading-only. Upstox is a market-data source; simulated order submission, fills, positions, and account state stay inside the existing AlgoSphere paper engine.

## Implemented in this change

- V3 historical HTTP client with canonical `instrument_key`, interval validation, date-window pagination, retry/backoff for 429 and transient 5xx/network failures, serialized request pacing, IST conversion, and duplicate timestamp collapse.
- A separate atomic Parquet cache under `UPSTOX_HISTORICAL_CACHE_DIR`. Cache partitions use a hash of the canonical key, store the original key/unit/interval/source/quality in schema metadata and columns, and keep coverage sidecars. This cache does not write to `HISTORICAL_DATA_ROOT` or regenerate manifests.
- BOD instrument-master JSON/GZIP ingestion, canonical-key indexing and local search. Refresh it with `PYTHONPATH=. python -m backend.app.market_data.upstox_instruments`; the current source URL is configurable. Failed refreshes retain the previous master.
- Authenticated endpoints: `GET /api/v1/upstox/instruments`, `GET /api/v1/upstox/candles`, and `GET /api/v1/upstox/unified/candles`. The unified route prefers a local Parquet result when a display symbol is supplied, then falls back to the Upstox cache/API. Response provenance identifies which source supplied the candles.
- Optional Redis market-data fanout: API processes subscribe to the Redis channel and broadcast only normalized `UPSTOX_MARKET_FEED_V3` events to browser sockets subscribed by display symbol or canonical key. The bus keeps a bounded Redis Stream copy.
- An opt-in live V3 feed worker obtains Upstox's authorized one-use WebSocket URL over verified HTTPS, uses verified-TLS WebSockets and the official V3 Protobuf schema, reconnects with backoff, normalizes only present feed fields, and owns the upstream socket only while it holds a renewable Redis lease. The explicit environment allowlist limits subscriptions; no per-browser Upstox connections are created.
- Live ticks from the lease holder are also delivered to the existing paper engine for pending-order evaluation. This remains internal simulation; no Upstox order or portfolio API is called.
- Docker Compose includes a small Redis service; local non-Compose operation remains usable with `REDIS_URL` unset.

## Historical request policy

The client follows Upstox V3’s documented availability and maximum request windows:

| Unit | Supported interval | Availability floor | Pagination window |
| --- | --- | --- | --- |
| minutes | 1–300 | Jan 2022 | 1 calendar month for 1–15; at most 3 calendar months for >15 |
| hours | 1–5 | Jan 2022 | at most 3 calendar months |
| days | 1 | Jan 2000 | 10 calendar years |
| weeks | 1 | Jan 2000 | one request for the requested range |
| months | 1 | Jan 2000 | one request for the requested range |

The API’s published historical limit is 50 requests/second, 500/minute, and 2,000/30 minutes. This client deliberately paces at one request/second by default. Its pacing is process-local; a fleet-wide distributed rate limiter is still needed before running concurrent multi-instance ingestion jobs.

`GET /api/v1/upstox/candles` example:

```text
/api/v1/upstox/candles?instrument_key=NSE_EQ%7CINE002A01018&unit=minutes&interval=5&start_date=2025-01-01&end_date=2025-01-31
```

## Shared live-feed topology

```mermaid
flowchart LR
    UP[Upstox Market Feed V3<br/>one account-level connection]
    OWNER[Future feed owner<br/>canonical subscriptions + normalization]
    REDIS[Redis Stream + Pub/Sub<br/>bounded fanout]
    API1[FastAPI worker 1]
    API2[FastAPI worker 2]
    USERS[Authenticated browser sockets]
    PAPER[AlgoSphere paper engine]

    UP --> OWNER --> REDIS
    REDIS --> API1
    REDIS --> API2
    API1 --> USERS
    API2 --> USERS
    API1 --> PAPER
    API2 --> PAPER
```

Current limitations: subscription selection is an operator-configured allowlist, not yet reference-counted from user watchlists/chart selection; the feed status is not yet shown in the terminal; daily access-token refresh is not automated; tick-derived candles are not persisted or aggregated; and feed startup requires Redis. A configured token must be rotated before it expires. A live connection has not been exercised in this environment because no credential was supplied.

The V3 feed uses Protobuf and supports LTPC, Full, Option Greeks, and—in eligible accounts—Full D30. The documented standard limits are two connections per Upstox account; the number of subscribed instruments depends on mode and combined limits. AlgoSphere must aggregate browser demand and subscribe only to the bounded active set, not every instrument in the master.

## Instrument and entitlement limits

The master refresh consumes Upstox’s documented complete BOD JSON source. Available segments in that file include NSE/BSE equity/index, NSE/BSE derivatives, currency derivatives, and MCX-related categories; actual live/history access still depends on the account entitlement. `instrument_key` is retained as the stable identity; exchange tokens and display symbols are not used as IDs.

Expired derivative endpoints are not used here. Upstox documents those endpoints as an Upstox Plus feature, so expired derivatives remain unsupported unless the account has that entitlement and the dedicated API is integrated.

Upstox’s usage-policy page currently says new Business API onboarding is paused while third-party platform rules are clarified. Confirm that the intended multi-user capstone demo is allowed for the account and data license before exposing market data to users beyond the account holder. Never expose the access token to the browser.

## Configuration

```dotenv
UPSTOX_ACCESS_TOKEN=                 # secure runtime secret; never commit it
UPSTOX_LIVE_FEED_ENABLED=false
UPSTOX_MARKET_DATA_INSTRUMENT_KEYS=  # comma-separated canonical instrument_key allowlist
UPSTOX_MARKET_DATA_MODE=ltpc
UPSTOX_MARKET_DATA_SYMBOL_MAP=     # optional instrument_key=existing_app_symbol pairs
UPSTOX_HISTORICAL_CACHE_DIR=./backend_data/upstox_historical
UPSTOX_INSTRUMENT_CACHE_DIR=./backend_data/instruments
UPSTOX_INSTRUMENT_MASTER_URL=https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz
REDIS_URL=                           # Compose sets redis://redis:6379/0
```

For local development, start the usual FastAPI/Next.js app. Upstox historical routes return 503 until an access token is configured. Refresh the instrument master with `PYTHONPATH=. python -m backend.app.market_data.upstox_instruments`. To opt into live quotes, set the feed flag, provide a small canonical-key allowlist, and run with Redis enabled. If an Upstox trading symbol differs from an existing AlgoSphere symbol, add a corresponding `instrument_key=app_symbol` mapping. The API key/token is server-side only. Do not submit any trade or portfolio endpoint to Upstox.

## Official references

- [Historical Candle Data V3](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/)
- [Market Data Feed V3](https://upstox.com/developer/api-documentation/v3/get-market-data-feed/)
- [Market Data Feed Authorized URL V3](https://upstox.com/developer/api-documentation/get-market-data-feed-authorize-v3/)
- [Instrument files and canonical keys](https://upstox.com/developer/api-documentation/instruments/)
- [Upstox rate limits](https://upstox.com/developer/api-documentation/rate-limiting/)
- [Expired Instruments API announcement](https://upstox.com/developer/api-documentation/announcements/expired-instruments-api/)
- [Upstox API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/)
