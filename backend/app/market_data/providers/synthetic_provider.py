from __future__ import annotations

import asyncio
import inspect
import random
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from backend.app.market_data.providers.base import FeedHealthSnapshot, MarketDataFeedProvider
from backend.app.market_data.redis_bus import InProcessLeaderLease, RedisLeaderLease

IST = ZoneInfo("Asia/Kolkata")

DEFAULT_SYNTHETIC_QUOTES: Dict[str, Dict[str, Any]] = {
    "NSE_INDEX|Nifty 50": {"symbol": "NIFTY50", "exchange": "NSE", "price": 24350.0},
    "NSE_INDEX|Nifty Bank": {"symbol": "BANKNIFTY", "exchange": "NSE", "price": 52180.0},
    "NSE_EQ|INE002A01018": {"symbol": "RELIANCE", "exchange": "NSE", "price": 1345.0},
    "NSE_EQ|INE467B01029": {"symbol": "TCS", "exchange": "NSE", "price": 3920.0},
    "NSE_EQ|INE009A01021": {"symbol": "INFY", "exchange": "NSE", "price": 1860.0},
    "NSE_EQ|INE040A01034": {"symbol": "HDFCBANK", "exchange": "NSE", "price": 1735.0},
}


class SyntheticSampleFeedProvider(MarketDataFeedProvider):
    """
    Authorized synthetic/sample real-time tick generator for multi-user academic demos
    when third-party broker distribution authorization is not enabled.
    """

    name = "synthetic"

    def __init__(self, bus: Any, instrument_keys: Optional[List[str]] = None, interval_seconds: float = 1.0):
        self.bus = bus
        self.instrument_keys = list(instrument_keys or DEFAULT_SYNTHETIC_QUOTES.keys())
        self.interval_seconds = max(0.2, interval_seconds)
        self.instrument_symbols: Dict[str, str] = {
            k: v["symbol"] for k, v in DEFAULT_SYNTHETIC_QUOTES.items()
        }
        self._prices: Dict[str, float] = {k: v["price"] for k, v in DEFAULT_SYNTHETIC_QUOTES.items()}
        self._stopping = asyncio.Event()
        self._on_tick: Optional[Callable[[Dict[str, Any]], Any]] = None
        self.status = "INITIALIZING"
        self.is_leader = False
        self.ticks_received = 0
        self.last_tick_at: Optional[str] = None

    def set_on_tick(self, callback: Optional[Callable[[Dict[str, Any]], Any]]) -> None:
        self._on_tick = callback

    async def stop(self) -> None:
        self.status = "STOPPED"
        self.is_leader = False
        self._stopping.set()

    async def sync_subscriptions(self, desired_keys: List[str]) -> None:
        if desired_keys:
            self.instrument_keys = list(dict.fromkeys(desired_keys))
            for k in self.instrument_keys:
                self._prices.setdefault(k, 1000.0)

    async def reload_credentials(self, access_token: str, token_type: str = "standard") -> None:
        return

    async def run(self) -> None:
        bus_client = getattr(self.bus, "client", None)
        lease = RedisLeaderLease(bus_client, name="algosphere:feed:leader") if bus_client is not None else InProcessLeaderLease()
        rng = random.Random(42)
        while not self._stopping.is_set():
            try:
                if not await lease.acquire():
                    self.status = "STANDBY"
                    self.is_leader = False
                    await asyncio.sleep(2)
                    continue
                self.is_leader = True
                self.status = "CONNECTED"
                while not self._stopping.is_set():
                    if not await lease.renew():
                        break
                    now_ist = datetime.now(timezone.utc).astimezone(IST).isoformat()
                    for key in list(self.instrument_keys):
                        base = self._prices.get(key, 1000.0)
                        step = rng.uniform(-0.0012, 0.0012)
                        new_price = round(max(1.0, base * (1.0 + step)), 2)
                        self._prices[key] = new_price
                        meta = DEFAULT_SYNTHETIC_QUOTES.get(key, {})
                        sym = self.instrument_symbols.get(key) or meta.get("symbol") or key
                        prev_close = meta.get("price", new_price)
                        event = {
                            "type": "MARKET_TICK",
                            "source": "SYNTHETIC_SAMPLE_FEED",
                            "provider": "synthetic",
                            "instrument_key": key,
                            "segment": key.split("|", 1)[0] if "|" in key else "NSE_EQ",
                            "exchange": meta.get("exchange", "NSE"),
                            "trading_symbol": sym,
                            "symbol": sym,
                            "last_price": new_price,
                            "last_traded_quantity": rng.randint(1, 75),
                            "previous_close": prev_close,
                            "market_timestamp": now_ist,
                            "feed_received_at": now_ist,
                            "data_quality": "SYNTHETIC_DEMO",
                        }
                        self.ticks_received += 1
                        self.last_tick_at = now_ist
                        if self._on_tick:
                            res = self._on_tick(event)
                            if inspect.isawaitable(res):
                                await res
                        await self.bus.publish(event)
                    await asyncio.sleep(self.interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.status = "RECONNECTING"
                await asyncio.sleep(1)
            finally:
                self.is_leader = False
                await lease.release()

    def get_health(self) -> FeedHealthSnapshot:
        return FeedHealthSnapshot(
            provider=self.name,
            status=self.status,
            is_leader=self.is_leader,
            is_stale=False,
            last_tick_at=self.last_tick_at,
            ticks_received=self.ticks_received,
            subscribed_keys=list(self.instrument_keys),
            token_type="synthetic",
        )
