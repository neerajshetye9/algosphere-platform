"""Unified Upstox-first market-data service for quotes, candles, option chains & live feed state."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from backend.app.config import settings
from backend.app.core.logging import logger
from backend.app.market_data.upstox_historical import (
    HistoricalIngestionManager,
    UpstoxHistoricalCache,
    UpstoxHistoricalClient,
)
from backend.app.market_data.upstox_instruments import InstrumentMasterStore, UpstoxInstrument
from backend.app.schemas.schemas import Candle as ApiCandle

IST = ZoneInfo("Asia/Kolkata")

TIMEFRAME_TO_V3: Dict[str, Tuple[str, int]] = {
    "1m": ("minutes", 1),
    "2m": ("minutes", 2),
    "3m": ("minutes", 3),
    "5m": ("minutes", 5),
    "10m": ("minutes", 10),
    "15m": ("minutes", 15),
    "30m": ("minutes", 30),
    "45m": ("minutes", 45),
    "1h": ("hours", 1),
    "2h": ("hours", 2),
    "3h": ("hours", 3),
    "4h": ("hours", 4),
    "1d": ("days", 1),
    "1w": ("weeks", 1),
    "1mo": ("months", 1),
}


class UpstoxMarketService:
    def __init__(self) -> None:
        self._client: Optional[UpstoxHistoricalClient] = None
        self._manager: Optional[HistoricalIngestionManager] = None
        self._token_used: Optional[str] = None
        self._stores: Dict[str, InstrumentMasterStore] = {}
        self._candle_response_cache: Dict[Tuple[str, str, date, date, Optional[int]], Tuple[float, List[ApiCandle], Dict[str, Any]]] = {}
        self.live_quotes: Dict[str, Dict[str, Any]] = {}
        self.feed_worker: Any = None
        self.feed_provider: Any = None
        self.market_bus: Any = None
        self.token_source: str = "env"

    def get_instrument_store(self) -> InstrumentMasterStore:
        path_key = settings.UPSTOX_INSTRUMENT_CACHE_DIR
        if path_key not in self._stores:
            self._stores[path_key] = InstrumentMasterStore(path_key)
        return self._stores[path_key]

    def is_configured(self) -> bool:
        return bool(settings.UPSTOX_ACCESS_TOKEN and settings.UPSTOX_ACCESS_TOKEN.strip())

    def is_user_authorized_for_upstox_distribution(self, user: Any) -> bool:
        if settings.MARKET_DATA_DISTRIBUTION_AUTHORIZED:
            return True
        if user is None:
            return False
        owner_email = (settings.MARKET_DATA_FEED_OWNER_EMAIL or "").strip().lower()
        user_email = str(getattr(user, "email", "") or "").strip().lower()
        if owner_email:
            return user_email == owner_email
        if settings.ENVIRONMENT.lower() in ("production", "prod"):
            return bool(getattr(user, "is_superuser", False))
        # Local/dev single-user workstation allowance
        return True

    async def reload_credentials(
        self,
        access_token: str,
        *,
        token_type: Optional[str] = None,
        expires_at: Optional[str] = None,
        source: str = "runtime_reload",
        publish_bus_signal: bool = True,
    ) -> None:
        clean = (access_token or "").strip()
        if not clean:
            raise ValueError("Upstox access token cannot be empty")
        settings.UPSTOX_ACCESS_TOKEN = clean
        if token_type:
            settings.UPSTOX_TOKEN_TYPE = token_type.strip().lower()
        if expires_at is not None:
            settings.UPSTOX_TOKEN_EXPIRES_AT = expires_at.strip()
        self.token_source = source
        self._candle_response_cache.clear()
        if self._client is not None:
            try:
                await self._client.close()
            except RuntimeError:
                pass
            self._client = None
            self._manager = None
            self._token_used = None
        if self.feed_provider is not None:
            await self.feed_provider.reload_credentials(clean, token_type=settings.UPSTOX_TOKEN_TYPE)
        elif self.feed_worker is not None and hasattr(self.feed_worker, "reload_credentials"):
            await self.feed_worker.reload_credentials(clean, token_type=settings.UPSTOX_TOKEN_TYPE)
        if publish_bus_signal and self.market_bus is not None and hasattr(self.market_bus, "publish_control"):
            await self.market_bus.publish_control({
                "action": "RELOAD_CREDENTIALS",
                "token_type": settings.UPSTOX_TOKEN_TYPE,
                "source": source,
            })

    def get_client(self) -> UpstoxHistoricalClient:
        if not self.is_configured():
            raise RuntimeError("UPSTOX_ACCESS_TOKEN is not configured")
        if self._client is None or self._token_used != settings.UPSTOX_ACCESS_TOKEN:
            self._client = UpstoxHistoricalClient(settings.UPSTOX_ACCESS_TOKEN)
            self._manager = HistoricalIngestionManager(
                self._client.fetch_window,
                UpstoxHistoricalCache(settings.UPSTOX_HISTORICAL_CACHE_DIR),
                fetch_intraday=self._client.fetch_intraday,
            )
            self._token_used = settings.UPSTOX_ACCESS_TOKEN
        return self._client

    def get_manager(self) -> HistoricalIngestionManager:
        self.get_client()
        assert self._manager is not None
        return self._manager

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.close()
            except RuntimeError:
                pass
            self._client = None
            self._manager = None
            self._token_used = None

    def resolve_instrument(self, symbol_or_key: str) -> Tuple[str, Optional[UpstoxInstrument]]:
        store = self.get_instrument_store()
        inst = store.resolve(symbol_or_key)
        if inst:
            return inst.instrument_key, inst
        raw = symbol_or_key.strip()
        return raw, None

    def record_live_tick(self, event: Dict[str, Any]) -> None:
        if event.get("source") not in ("UPSTOX_MARKET_FEED_V3", "SYNTHETIC_SAMPLE_FEED"):
            return
        key = str(event.get("instrument_key") or "").strip()
        sym = str(event.get("symbol") or event.get("trading_symbol") or "").strip().upper()
        if key:
            self.live_quotes[key] = event
        if sym:
            self.live_quotes[sym] = event

    def get_cached_tick(self, symbol_or_key: str) -> Optional[Dict[str, Any]]:
        raw = symbol_or_key.strip()
        if raw in self.live_quotes:
            return self.live_quotes[raw]
        return self.live_quotes.get(raw.upper())

    @staticmethod
    def default_lookback_dates(timeframe: str, limit: int = 500) -> Tuple[date, date]:
        today = datetime.now(IST).date()
        tf = timeframe.lower()
        if tf in ("1d", "1w", "1mo"):
            days = 365 * 3 if tf == "1d" else (365 * 6 if tf == "1w" else 365 * 10)
        elif tf in ("1h", "2h", "3h", "4h"):
            days = 90
        elif tf in ("15m", "30m", "45m"):
            days = 30
        else:
            days = max(7, min(30, (limit // 150) + 5))
        return today - timedelta(days=days), today

    async def get_candles(
        self,
        symbol_or_key: str,
        *,
        timeframe: str = "5m",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: Optional[int] = 500,
    ) -> Tuple[List[ApiCandle], Dict[str, Any]]:
        tf = timeframe.lower()
        if tf not in TIMEFRAME_TO_V3:
            raise ValueError(f"Unsupported timeframe '{timeframe}'. Supported: {list(TIMEFRAME_TO_V3.keys())}")
        unit, interval = TIMEFRAME_TO_V3[tf]

        instrument_key, resolved = self.resolve_instrument(symbol_or_key)
        default_start, default_end = self.default_lookback_dates(tf, limit or 500)
        s_d = date.fromisoformat(start_date[:10]) if start_date else default_start
        e_d = date.fromisoformat(end_date[:10]) if end_date else default_end

        if not self.is_configured():
            # Allow offline unit tests with cached Upstox Parquet files to read without live token
            cache = UpstoxHistoricalCache(settings.UPSTOX_HISTORICAL_CACHE_DIR)
            from backend.app.market_data.upstox_historical import CandleProvenance
            prov = CandleProvenance(instrument_key, unit, interval)
            cached = [c for c in cache.load(prov) if s_d <= c.timestamp.astimezone(IST).date() <= e_d]
            if not cached:
                raise RuntimeError("UPSTOX_ACCESS_TOKEN is not configured")
            api_bars = [
                ApiCandle(
                    timestamp=c.timestamp.isoformat(),
                    open=c.open,
                    high=c.high,
                    low=c.low,
                    close=c.close,
                    volume=float(c.volume),
                    open_interest=c.open_interest,
                    is_derived=False,
                )
                for c in cached
            ]
            if limit and len(api_bars) > limit:
                api_bars = api_bars[-limit:]
            return api_bars, {"source": "UPSTOX_CACHE", "instrument_key": instrument_key, "timeframe": tf}

        cache_key = (instrument_key, tf, s_d, e_d, limit)
        cached_resp = self._candle_response_cache.get(cache_key)
        if cached_resp and (time.monotonic() - cached_resp[0]) < 10.0:
            return cached_resp[1], cached_resp[2]

        manager = self.get_manager()
        raw_candles, prov = await manager.get_candles(
            instrument_key, unit, interval, s_d, e_d, include_intraday=True
        )
        api_bars = [
            ApiCandle(
                timestamp=c.timestamp.isoformat(),
                open=c.open,
                high=c.high,
                low=c.low,
                close=c.close,
                volume=float(c.volume),
                open_interest=c.open_interest,
                is_derived=False,
            )
            for c in raw_candles
        ]
        if limit and len(api_bars) > limit:
            api_bars = api_bars[-limit:]
        prov_out = {
            "source": prov.source,
            "instrument_key": instrument_key,
            "symbol": resolved.trading_symbol if resolved else symbol_or_key,
            "timeframe": tf,
            "quality": prov.quality,
        }
        if len(self._candle_response_cache) > 200:
            self._candle_response_cache.clear()
        self._candle_response_cache[cache_key] = (time.monotonic(), api_bars, prov_out)
        return api_bars, prov_out

    async def get_authoritative_price(
        self, symbol_or_key: str
    ) -> Tuple[float, Optional[float], Optional[float], str]:
        """
        Resolves authoritative market price (+ L1 bid/ask if available) for simulated execution.
        Priority: live WebSocket tick -> Upstox V2 full quote (with depth) -> Upstox V3 LTP -> V3 intraday/daily candle.
        """
        instrument_key, _ = self.resolve_instrument(symbol_or_key)
        tick = self.get_cached_tick(instrument_key) or self.get_cached_tick(symbol_or_key)
        if tick and isinstance(tick.get("last_price"), (int, float)) and tick["last_price"] > 0:
            bids = tick.get("bid") or []
            asks = tick.get("ask") or []
            best_bid = float(bids[0]["price"]) if bids and bids[0].get("price") else None
            best_ask = float(asks[0]["price"]) if asks and asks[0].get("price") else None
            return float(tick["last_price"]), best_bid, best_ask, instrument_key

        if self.is_configured():
            client = self.get_client()
            try:
                quotes = await client.fetch_full_quotes([instrument_key])
                q = quotes.get(instrument_key) or next(iter(quotes.values()), None)
                if q and q.get("last_price"):
                    depth = q.get("depth") or {}
                    buys = depth.get("buy") or []
                    sells = depth.get("sell") or []
                    best_bid = float(buys[0]["price"]) if buys and buys[0].get("price") else None
                    best_ask = float(sells[0]["price"]) if sells and sells[0].get("price") else None
                    return float(q["last_price"]), best_bid, best_ask, instrument_key
            except Exception as exc:
                logger.debug(f"Upstox full quote fallback for {instrument_key}: {exc}")

            try:
                ltps = await client.fetch_ltp([instrument_key])
                q = ltps.get(instrument_key) or next(iter(ltps.values()), None)
                if q and q.get("last_price"):
                    return float(q["last_price"]), None, None, instrument_key
            except Exception as exc:
                logger.debug(f"Upstox LTP fallback for {instrument_key}: {exc}")

            bars, _ = await self.get_candles(instrument_key, timeframe="1d", limit=1)
            if bars:
                return float(bars[-1].close), None, None, instrument_key

        raise RuntimeError(f"Unable to obtain authoritative Upstox market price for '{symbol_or_key}'")


upstox_service = UpstoxMarketService()
