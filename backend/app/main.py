import asyncio
from typing import Optional
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query, status
from fastapi.middleware.cors import CORSMiddleware
from backend.app.config import settings
from backend.app.database import engine, Base, SessionLocal, ensure_schema_updates
from backend.app.core.logging import logger
from backend.app.core.security import decode_access_token, verify_cognito_token
from backend.app.websocket.manager import ws_manager
from backend.app.market_data.replay import replay_manager
from backend.app.api.routes.market import seed_instruments_if_empty

# Include all route modules
from backend.app.api.routes.auth import router as auth_router
from backend.app.api.routes.market import router as market_router
from backend.app.api.routes.watchlists import router as watchlists_router
from backend.app.api.routes.strategies import router as strategies_router
from backend.app.api.routes.backtests import router as backtests_router
from backend.app.api.routes.orders import router as orders_router
from backend.app.api.routes.portfolio import router as portfolio_router
from backend.app.api.routes.analytics import router as analytics_router
from backend.app.api.routes.historical import router as historical_router
from backend.app.api.routes.upstox_data import router as upstox_data_router, close_upstox_historical_client
from backend.app.paper_trading.engine import PaperTradingEngine
from backend.app.integrations.aws_credentials import (
    hydrate_runtime_credentials_from_aws,
    load_upstox_token_from_ssm,
)
from backend.app.market_data.providers import SyntheticSampleFeedProvider, UpstoxFeedProvider
from backend.app.market_data.redis_bus import InProcessMarketDataBus, RedisMarketDataBus
from backend.app.market_data.upstox_feed import UpstoxFeedWorker
from backend.app.market_data.upstox_instruments import InstrumentMasterStore
from backend.app.market_data.upstox_service import upstox_service


def _resolve_feed_keys(base_keys: list[str], extra_symbols: list[str], store: InstrumentMasterStore) -> tuple[list[str], dict[str, str], dict[str, str], dict[str, str]]:
    keys = list(base_keys)
    symbols: dict[str, str] = {}
    aliases: dict[str, str] = {}
    exchanges: dict[str, str] = {}
    for sym in extra_symbols:
        k, inst = upstox_service.resolve_instrument(sym)
        if k and "|" in k:
            keys.append(k)
            if inst and inst.trading_symbol:
                symbols[k] = inst.trading_symbol
            if inst and inst.exchange:
                exchanges[k] = inst.exchange
    unique_keys = list(dict.fromkeys(keys))
    key_set = set(unique_keys)
    try:
        for row in store.load_with_fallback():
            if row.instrument_key in key_set:
                if row.trading_symbol:
                    symbols.setdefault(row.instrument_key, row.trading_symbol)
                if row.exchange:
                    exchanges.setdefault(row.instrument_key, row.exchange)
    except Exception:
        logger.exception("Unable to map Upstox feed keys to trading symbols")
    for pair in settings.UPSTOX_MARKET_DATA_SYMBOL_MAP.split(","):
        if "=" in pair:
            ik, app_sym = pair.split("=", 1)
            if ik.strip() and app_sym.strip():
                aliases[ik.strip()] = app_sym.strip().upper()
    return unique_keys, symbols, aliases, exchanges


async def _sync_live_feed_subscriptions() -> None:
    provider = upstox_service.feed_provider
    worker = upstox_service.feed_worker
    local_syms = ws_manager.get_active_symbols()
    bus = upstox_service.market_bus
    if bus is not None and hasattr(bus, "set_subscriptions") and local_syms:
        try:
            existing = await bus.get_subscriptions()
            merged = list(dict.fromkeys(list(existing) + list(local_syms)))
            await bus.set_subscriptions(merged)
            await bus.publish_control({"action": "SYNC_SUBSCRIPTIONS"})
        except Exception:
            logger.debug("Redis subscription propagation skipped", exc_info=True)

    target = provider or worker
    if not target:
        return
    configured_keys = [k.strip() for k in settings.UPSTOX_MARKET_DATA_INSTRUMENT_KEYS.split(",") if k.strip()]
    shared_syms: list[str] = list(local_syms)
    if bus is not None and hasattr(bus, "get_subscriptions"):
        try:
            shared_syms = list(dict.fromkeys(list(local_syms) + list(await bus.get_subscriptions())))
        except Exception:
            pass
    if not configured_keys and not shared_syms:
        configured_keys = [
            "NSE_INDEX|Nifty 50",
            "NSE_INDEX|Nifty Bank",
            "NSE_EQ|INE002A01018",
            "NSE_EQ|INE467B01029",
            "NSE_EQ|INE009A01021",
            "NSE_EQ|INE040A01034",
        ]
    store = upstox_service.get_instrument_store()
    keys, symbols, aliases, exchanges = _resolve_feed_keys(configured_keys, shared_syms, store)
    if worker is not None:
        worker.instrument_symbols.update(symbols)
        worker.instrument_aliases.update(aliases)
        worker.instrument_exchanges.update(exchanges)
    await target.sync_subscriptions(keys)


@asynccontextmanager
async def lifespan(app: FastAPI):
    hydrate_runtime_credentials_from_aws()

    if settings.should_auto_create_tables():
        logger.info("Initializing AlgoSphere database tables (auto schema mode)...")
        Base.metadata.create_all(bind=engine)
        ensure_schema_updates(engine)
    else:
        logger.info("Production migration mode active: skipping Base.metadata.create_all(); expecting Alembic head.")

    db = SessionLocal()
    try:
        seed_instruments_if_empty(db)
    finally:
        db.close()

    try:
        await asyncio.to_thread(upstox_service.get_instrument_store().load_with_fallback)
        logger.info("Upstox instrument master preloaded into memory cache")
    except Exception:
        logger.exception("Instrument master preload failed")

    # Wire replay manager to broadcast quotes directly through ws_manager
    async def on_replay_quote(quote):
        replay_session = replay_manager.sessions.get(quote.session_id or "")
        if replay_session:
            def apply_paper_tick():
                db = SessionLocal()
                try:
                    PaperTradingEngine.process_market_tick(
                        db,
                        symbol=quote.symbol,
                        current_market_price=quote.last_price,
                        user_id=replay_session.owner_id,
                        source="HISTORICAL_REPLAY",
                        timestamp=quote.timestamp,
                        bar_open=quote.open,
                        bar_high=quote.high,
                        bar_low=quote.low,
                    )
                finally:
                    db.close()

            try:
                await asyncio.to_thread(apply_paper_tick)
            except Exception as exc:
                logger.error(f"Replay paper tick failed for {quote.session_id}: {exc}")
        await ws_manager.broadcast_quote(quote)

    replay_manager.subscribe(on_replay_quote)
    market_bus = None
    market_bus_task = None
    control_bus_task = None
    feed_worker = None
    feed_provider = None
    feed_worker_task = None

    provider_mode = (settings.MARKET_DATA_PROVIDER or "upstox").strip().lower()
    use_upstox_feed = bool(provider_mode == "upstox" and settings.UPSTOX_LIVE_FEED_ENABLED and settings.UPSTOX_ACCESS_TOKEN)
    use_synthetic_feed = bool(provider_mode == "synthetic" and settings.UPSTOX_LIVE_FEED_ENABLED)
    if settings.REDIS_URL or use_upstox_feed or use_synthetic_feed:
        try:
            market_bus = (
                RedisMarketDataBus(settings.REDIS_URL)
                if settings.REDIS_URL
                else InProcessMarketDataBus()
            )
            upstox_service.market_bus = market_bus

            async def consume_live_market_bus():
                delay = 1
                while True:
                    try:
                        async for event in market_bus.listen():
                            upstox_service.record_live_tick(event)
                            await ws_manager.broadcast_market_event(event)
                        delay = 1
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("Market-data bus listener disconnected; retrying")
                        await asyncio.sleep(delay)
                        delay = min(delay * 2, 30)

            async def consume_control_bus():
                delay = 1
                while True:
                    try:
                        async for cmd in market_bus.listen_control():
                            act = cmd.get("action")
                            if act == "SYNC_SUBSCRIPTIONS":
                                await _sync_live_feed_subscriptions()
                            elif act == "RELOAD_CREDENTIALS" and settings.AWS_LOAD_RUNTIME_SECRETS:
                                ssm_tok = load_upstox_token_from_ssm()
                                if ssm_tok and ssm_tok.get("access_token"):
                                    await upstox_service.reload_credentials(
                                        ssm_tok["access_token"],
                                        token_type=ssm_tok.get("token_type", "standard"),
                                        expires_at=ssm_tok.get("expires_at", ""),
                                        source="bus_control",
                                        publish_bus_signal=False,
                                    )
                        delay = 1
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.debug("Control bus listener retrying", exc_info=True)
                        await asyncio.sleep(delay)
                        delay = min(delay * 2, 15)

            market_bus_task = asyncio.create_task(consume_live_market_bus())
            control_bus_task = asyncio.create_task(consume_control_bus())
            logger.info(
                "Market-data fanout enabled via %s (provider=%s, distribution_authorized=%s)",
                "Redis" if settings.REDIS_URL else "in-process bus",
                provider_mode,
                settings.MARKET_DATA_DISTRIBUTION_AUTHORIZED,
            )

            configured_keys = [
                key.strip() for key in settings.UPSTOX_MARKET_DATA_INSTRUMENT_KEYS.split(",") if key.strip()
            ]
            if not configured_keys:
                configured_keys = [
                    "NSE_INDEX|Nifty 50",
                    "NSE_INDEX|Nifty Bank",
                    "NSE_EQ|INE002A01018",
                    "NSE_EQ|INE467B01029",
                    "NSE_EQ|INE009A01021",
                    "NSE_EQ|INE040A01034",
                ]

            async def process_live_paper_tick(event):
                upstox_service.record_live_tick(event)
                symbol = event.get("symbol")
                inst_key = event.get("instrument_key")
                price = event.get("last_price")
                if not symbol or not isinstance(price, (int, float)) or price <= 0:
                    return
                bids = event.get("bid") or []
                asks = event.get("ask") or []
                best_bid = float(bids[0]["price"]) if bids and bids[0].get("price") else None
                best_ask = float(asks[0]["price"]) if asks and asks[0].get("price") else None

                def apply_tick():
                    db = SessionLocal()
                    try:
                        PaperTradingEngine.process_market_tick(
                            db,
                            symbol=str(symbol),
                            current_market_price=float(price),
                            source="UPSTOX_MARKET_FEED_V3_PAPER_SIM",
                            timestamp=event.get("market_timestamp"),
                            instrument_key=str(inst_key) if inst_key else None,
                            bid_price=best_bid,
                            ask_price=best_ask,
                        )
                    finally:
                        db.close()

                await asyncio.to_thread(apply_tick)

            if use_synthetic_feed:
                feed_provider = SyntheticSampleFeedProvider(market_bus, instrument_keys=configured_keys)
                feed_provider.set_on_tick(process_live_paper_tick)
                upstox_service.feed_provider = feed_provider
                upstox_service.feed_worker = feed_provider
                feed_worker_task = asyncio.create_task(feed_provider.run())
                logger.info("Single-owner Synthetic Sample Feed provider enabled for multi-user academic demo")
            elif settings.UPSTOX_LIVE_FEED_ENABLED:
                if not settings.UPSTOX_ACCESS_TOKEN:
                    logger.error("Upstox live feed is enabled without UPSTOX_ACCESS_TOKEN")
                else:
                    store = upstox_service.get_instrument_store()
                    keys, symbols, aliases, exchanges = _resolve_feed_keys(configured_keys, [], store)
                    feed_worker = UpstoxFeedWorker(
                        settings.UPSTOX_ACCESS_TOKEN,
                        keys,
                        market_bus,
                        mode=settings.UPSTOX_MARKET_DATA_MODE,
                        token_type=settings.UPSTOX_TOKEN_TYPE,
                    )
                    feed_worker.instrument_symbols = symbols
                    feed_worker.instrument_aliases = aliases
                    feed_worker.instrument_exchanges = exchanges
                    feed_provider = UpstoxFeedProvider(feed_worker)
                    feed_provider.set_on_tick(process_live_paper_tick)
                    upstox_service.feed_worker = feed_worker
                    upstox_service.feed_provider = feed_provider
                    feed_worker_task = asyncio.create_task(feed_provider.run())
                    logger.info(
                        "Single-owner Upstox V3 feed worker enabled (distribution_authorized=%s); upstream order APIs are never used",
                        settings.MARKET_DATA_DISTRIBUTION_AUTHORIZED,
                    )
        except Exception:
            logger.exception("Live market-data fanout could not start")
    logger.info("AlgoSphere backend service started successfully.")
    yield
    # Shutdown
    upstox_service.feed_worker = None
    upstox_service.feed_provider = None
    upstox_service.market_bus = None
    await replay_manager.stop_all()
    if market_bus_task:
        market_bus_task.cancel()
        try:
            await market_bus_task
        except asyncio.CancelledError:
            pass
    if control_bus_task:
        control_bus_task.cancel()
        try:
            await control_bus_task
        except asyncio.CancelledError:
            pass
    if feed_provider:
        await feed_provider.stop()
    elif feed_worker:
        await feed_worker.stop()
    if feed_worker_task:
        feed_worker_task.cancel()
        try:
            await feed_worker_task
        except asyncio.CancelledError:
            pass
    if market_bus:
        await market_bus.close()
    await close_upstox_historical_client()
    logger.info("AlgoSphere backend service stopped.")


app = FastAPI(
    title="AlgoSphere API",
    description="Full-Stack Algorithmic Trading Research & Paper-Trading Platform",
    version="1.0.0",
    lifespan=lifespan
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS if settings.CORS_ORIGINS else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# API Routers under /api/v1
app.include_router(auth_router, prefix="/api/v1")
app.include_router(market_router, prefix="/api/v1")
app.include_router(watchlists_router, prefix="/api/v1")
app.include_router(strategies_router, prefix="/api/v1")
app.include_router(backtests_router, prefix="/api/v1")
app.include_router(orders_router, prefix="/api/v1")
app.include_router(portfolio_router, prefix="/api/v1")
app.include_router(analytics_router, prefix="/api/v1")
app.include_router(historical_router, prefix="/api/v1")
app.include_router(upstox_data_router, prefix="/api/v1")


@app.get("/health")
@app.get("/api/v1/health")
def health_check():
    return {
        "status": "healthy",
        "service": "AlgoSphere Trading Platform",
        "environment": settings.ENVIRONMENT,
        "mode": "PAPER_TRADING_ONLY",
        "real_broker_connected": False
    }


@app.websocket("/ws/market")
async def websocket_market_endpoint(
    websocket: WebSocket,
    token: Optional[str] = Query(None)
):
    # Authenticate WebSocket connection via verified access token
    auth_token = token
    if not auth_token:
        auth_header = websocket.headers.get("authorization")
        if auth_header and auth_header.startswith("Bearer "):
            auth_token = auth_header.split(" ")[1]
        elif "token" in websocket.query_params:
            auth_token = websocket.query_params["token"]
        elif "access_token" in websocket.query_params:
            auth_token = websocket.query_params["access_token"]

    if not auth_token:
        logger.warning("Rejecting unauthenticated WebSocket connection: token missing")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        if settings.USE_COGNITO:
            payload = verify_cognito_token(auth_token)
            user_id = payload.get("sub") or payload.get("cognito:username")
            user_email = payload.get("email")
        else:
            payload = decode_access_token(auth_token)
            user_id = payload.get("sub")
            user_email = payload.get("email")

        if not user_id:
            logger.warning("Rejecting WebSocket connection: invalid sub claim")
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
    except Exception as e:
        logger.warning(f"Rejecting WebSocket connection: authentication failed ({e})")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await ws_manager.connect(websocket, user_id=str(user_id), user_email=str(user_email) if user_email else None)
    try:
        while True:
            data = await websocket.receive_json()
            action = data.get("action")
            if action == "subscribe":
                symbols = data.get("symbols", [])
                ws_manager.subscribe(websocket, symbols)
                await _sync_live_feed_subscriptions()
            elif action == "unsubscribe":
                symbols = data.get("symbols", [])
                ws_manager.unsubscribe(websocket, symbols)
                await _sync_live_feed_subscriptions()
            elif action == "subscribe_replay":
                session_id = data.get("session_id")
                if session_id:
                    success, msg = ws_manager.subscribe_replay(websocket, str(session_id))
                    if not success:
                        await websocket.send_json({
                            "type": "ERROR",
                            "error": "UNAUTHORIZED_REPLAY_SUBSCRIPTION",
                            "message": msg
                        })
                    else:
                        await websocket.send_json({
                            "type": "SUBSCRIBED_REPLAY",
                            "session_id": str(session_id),
                            "message": msg
                        })
            elif action == "unsubscribe_replay":
                session_id = data.get("session_id")
                if session_id:
                    ws_manager.unsubscribe_replay(websocket, str(session_id))
                    await websocket.send_json({
                        "type": "UNSUBSCRIBED_REPLAY",
                        "session_id": str(session_id)
                    })
            elif action == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception as e:
        logger.warning(f"WebSocket client exception: {e}")
        ws_manager.disconnect(websocket)
