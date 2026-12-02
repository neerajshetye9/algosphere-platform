"""Single-owner Upstox V3 market feed publisher.

The browser never connects to Upstox. A Redis lease allows only one backend
worker to own the broker socket; normalized events are fanned out via Redis.
This module uses the official V3 protobuf definitions but owns its verified-TLS
WebSocket connection instead of the SDK's threaded transport.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx
import websockets
from upstox_client.feeder.proto import MarketDataFeedV3_pb2

from backend.app.core.logging import redact_secrets
from backend.app.market_data.redis_bus import (
    InProcessLeaderLease,
    RedisLeaderLease,
    RedisMarketDataBus,
)

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
AUTHORIZE_URL = "https://api.upstox.com/v3/feed/market-data-feed/authorize"
MAX_CONFIGURED_KEYS = 2_000  # conservative combined-mode cap for standard accounts


def _unix_millis_to_ist(value: Any) -> Optional[str]:
    try:
        stamp = int(value)
        if stamp <= 0:
            return None
        return datetime.fromtimestamp(stamp / 1000, timezone.utc).astimezone(IST).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def normalize_feed_response(raw: bytes, instrument_symbols: Optional[dict[str, str]] = None,
                            received_at: Optional[datetime] = None,
                            instrument_aliases: Optional[dict[str, str]] = None,
                            instrument_exchanges: Optional[dict[str, str]] = None) -> list[dict[str, Any]]:
    """Normalize only protobuf fields actually present in a V3 feed frame."""
    response = MarketDataFeedV3_pb2.FeedResponse.FromString(raw)
    received_at = received_at or datetime.now(timezone.utc)
    symbols = instrument_symbols or {}
    aliases = instrument_aliases or {}
    exchanges = instrument_exchanges or {}
    result: list[dict[str, Any]] = []
    for key, feed in response.feeds.items():
        if feed.HasField("ltpc"):
            ltpc = feed.ltpc
            full_market = None
        elif feed.HasField("fullFeed") and feed.fullFeed.HasField("marketFF"):
            full_market = feed.fullFeed.marketFF
            ltpc = full_market.ltpc
        elif feed.HasField("fullFeed") and feed.fullFeed.HasField("indexFF"):
            full_market = feed.fullFeed.indexFF
            ltpc = full_market.ltpc
        else:
            continue

        event: dict[str, Any] = {
            "type": "MARKET_TICK",
            "source": "UPSTOX_MARKET_FEED_V3",
            "instrument_key": key,
            "segment": key.split("|", 1)[0],
            "trading_symbol": symbols.get(key),
            "symbol": aliases.get(key) or symbols.get(key) or key,
            "last_price": float(ltpc.ltp),
            "last_traded_quantity": int(ltpc.ltq),
            "previous_close": float(ltpc.cp),
            "market_timestamp": _unix_millis_to_ist(ltpc.ltt),
            "feed_received_at": received_at.astimezone(IST).isoformat(),
            "data_quality": "BROKER_REPORTED",
        }
        if exchanges.get(key):
            event["exchange"] = exchanges[key]
        if full_market is not None:
            if hasattr(full_market, "vtt") and full_market.vtt:
                event["volume"] = int(full_market.vtt)
            if hasattr(full_market, "atp") and full_market.atp:
                event["average_traded_price"] = float(full_market.atp)
            if hasattr(full_market, "oi") and full_market.oi:
                event["open_interest"] = float(full_market.oi)
            if hasattr(full_market, "marketOHLC"):
                event["ohlc"] = [{
                    "interval": bar.interval, "open": float(bar.open), "high": float(bar.high),
                    "low": float(bar.low), "close": float(bar.close), "volume": int(bar.vol),
                    "market_timestamp": _unix_millis_to_ist(bar.ts),
                } for bar in full_market.marketOHLC.ohlc]
            if hasattr(full_market, "marketLevel"):
                quotes = full_market.marketLevel.bidAskQuote
                if quotes:
                    event["bid"] = [{"price": float(q.bidP), "quantity": int(q.bidQ)} for q in quotes]
                    event["ask"] = [{"price": float(q.askP), "quantity": int(q.askQ)} for q in quotes]
        result.append(event)
    return result


class UpstoxFeedWorker:
    def __init__(self, access_token: str, instrument_keys: list[str], bus: Any,
                 *, mode: str = "ltpc", reconnect_max_seconds: int = 30,
                 token_type: str = "standard"):
        if not access_token:
            raise ValueError("Upstox access token is required")
        if mode not in {"ltpc", "full", "option_greeks", "full_d30"}:
            raise ValueError("Unsupported Upstox V3 feed mode")
        mode_limit = 50 if mode == "full_d30" else MAX_CONFIGURED_KEYS
        if len(set(instrument_keys)) > mode_limit:
            raise ValueError(f"{mode} subscription exceeds configured safe limit of {mode_limit}")
        self.access_token = access_token
        self.token_type = token_type
        self.instrument_keys = list(dict.fromkeys(instrument_keys))
        self.bus = bus
        self.mode = mode
        self.mode_limit = mode_limit
        self.reconnect_max_seconds = reconnect_max_seconds
        self.instrument_symbols: dict[str, str] = {}
        self.instrument_aliases: dict[str, str] = {}
        self.instrument_exchanges: dict[str, str] = {}
        self.on_tick = None
        self._stopping = asyncio.Event()
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(20.0))
        self._active_socket: Any = None
        self._socket_lock = asyncio.Lock()
        self._reload_requested = False
        self.status: str = "INITIALIZING"
        self.is_leader: bool = False
        self.last_error: Optional[str] = None
        self.last_tick_at: Optional[str] = None
        self._last_tick_mono: Optional[float] = None
        self.ticks_received: int = 0
        self.reconnect_count: int = 0
        self.auth_failure_count: int = 0

    def is_stale(self, stale_after_seconds: int = 30) -> bool:
        if self.status != "CONNECTED" or self._last_tick_mono is None:
            return False
        return (time.monotonic() - self._last_tick_mono) > max(1, stale_after_seconds)

    async def reload_credentials(self, new_access_token: str, token_type: str = "standard") -> None:
        if not new_access_token or not new_access_token.strip():
            raise ValueError("New Upstox access token cannot be empty")
        self.access_token = new_access_token.strip()
        self.token_type = token_type or self.token_type
        self.auth_failure_count = 0
        self.last_error = None
        self._reload_requested = True
        socket = self._active_socket
        if socket is not None:
            try:
                await socket.close(code=1000, reason="credential reload requested")
            except Exception:
                pass

    async def stop(self) -> None:
        self.status = "STOPPED"
        self.is_leader = False
        self._stopping.set()
        socket = self._active_socket
        if socket is not None:
            try:
                await socket.close(code=1000, reason="feed worker stopping")
            except Exception:
                pass
        await self._http.aclose()

    async def sync_subscriptions(self, desired_keys: list[str]) -> None:
        """Dynamically add/remove Upstox V3 feed keys on the active socket within account caps."""
        clean_keys = list(dict.fromkeys(k for k in desired_keys if k and "|" in k))[: self.mode_limit]
        current_set = set(self.instrument_keys)
        desired_set = set(clean_keys)
        to_add = [k for k in clean_keys if k not in current_set]
        to_remove = [k for k in self.instrument_keys if k not in desired_set]
        self.instrument_keys = clean_keys
        if not self._active_socket:
            return
        async with self._socket_lock:
            socket = self._active_socket
            if not socket:
                return
            if to_add:
                req = {"guid": str(uuid.uuid4()), "method": "sub", "data": {"mode": self.mode, "instrumentKeys": to_add}}
                await socket.send(json.dumps(req, separators=(",", ":")).encode("utf-8"))
            if to_remove:
                req = {"guid": str(uuid.uuid4()), "method": "unsub", "data": {"instrumentKeys": to_remove}}
                await socket.send(json.dumps(req, separators=(",", ":")).encode("utf-8"))

    async def run(self) -> None:
        bus_client = getattr(self.bus, "client", None)
        lease = RedisLeaderLease(bus_client) if bus_client is not None else InProcessLeaderLease()
        delay = 1
        while not self._stopping.is_set():
            try:
                if not await lease.acquire():
                    self.status = "STANDBY"
                    self.is_leader = False
                    await asyncio.sleep(2)
                    continue
                self.is_leader = True
                await self._run_as_leader(lease)
                if self._reload_requested:
                    self._reload_requested = False
                    delay = 0.2
                else:
                    delay = 1
            except asyncio.CancelledError:
                raise
            except httpx.HTTPStatusError as exc:
                self.reconnect_count += 1
                code = exc.response.status_code if exc.response is not None else 0
                if code in (401, 403):
                    self.auth_failure_count += 1
                    self.status = "AUTH_ERROR"
                    self.last_error = f"Upstox authorization rejected ({code}); rotate UPSTOX_ACCESS_TOKEN"
                    logger.error(self.last_error)
                else:
                    self.status = "RECONNECTING"
                    self.last_error = redact_secrets(str(exc))
                    logger.warning("Upstox feed HTTP error: %s", self.last_error)
            except Exception as exc:
                self.reconnect_count += 1
                self.status = "RECONNECTING"
                self.last_error = redact_secrets(str(exc))
                logger.warning("Upstox V3 market feed disconnected: %s", self.last_error)
            finally:
                self._active_socket = None
                self.is_leader = False
                await lease.release()
            if not self._stopping.is_set():
                await asyncio.sleep(delay)
                delay = min(self.reconnect_max_seconds, max(1, delay * 2))

    async def _authorize(self) -> str:
        response = await self._http.get(AUTHORIZE_URL, headers={
            "Authorization": f"Bearer {self.access_token}", "Accept": "application/json",
        })
        response.raise_for_status()
        payload = response.json()
        uri = payload.get("data", {}).get("authorized_redirect_uri")
        if not isinstance(uri, str) or not uri.startswith("wss://"):
            raise RuntimeError("Upstox did not return a secure authorized WebSocket URI")
        return uri

    async def _run_as_leader(self, lease: Any) -> None:
        if not await lease.renew():
            raise RuntimeError("Upstox feed lease was lost before connecting")
        uri = await self._authorize()
        async with websockets.connect(uri, ping_interval=20, ping_timeout=20,
                                      open_timeout=20, close_timeout=5, max_queue=2048) as socket:
            self._active_socket = socket
            self.status = "CONNECTED"
            self.last_error = None
            if self.instrument_keys:
                request = {
                    "guid": str(uuid.uuid4()), "method": "sub", "data": {
                        "mode": self.mode, "instrumentKeys": self.instrument_keys,
                    },
                }
                async with self._socket_lock:
                    await socket.send(json.dumps(request, separators=(",", ":")).encode("utf-8"))
            renew_task = asyncio.create_task(self._renew_lease(lease, socket))
            try:
                async for frame in socket:
                    if self._stopping.is_set() or self._reload_requested:
                        break
                    if not isinstance(frame, bytes):
                        logger.warning("Ignoring unexpected non-binary Upstox V3 feed frame")
                        continue
                    for event in normalize_feed_response(
                        frame, self.instrument_symbols, instrument_aliases=self.instrument_aliases,
                        instrument_exchanges=self.instrument_exchanges,
                    ):
                        self.last_tick_at = event.get("feed_received_at")
                        self._last_tick_mono = time.monotonic()
                        self.ticks_received += 1
                        if self.on_tick:
                            callback_result = self.on_tick(event)
                            if inspect.isawaitable(callback_result):
                                await callback_result
                        await self.bus.publish(event)
            finally:
                self._active_socket = None
                renew_task.cancel()
                try:
                    await renew_task
                except asyncio.CancelledError:
                    pass

    async def _renew_lease(self, lease: RedisLeaderLease, socket: Any) -> None:
        while True:
            await asyncio.sleep(max(1, lease.ttl_seconds // 3))
            if not await lease.renew():
                await socket.close(code=1000, reason="feed leadership lease lost")
                return
