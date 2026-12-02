from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from backend.app.config import settings
from backend.app.market_data.providers.base import FeedHealthSnapshot, MarketDataFeedProvider
from backend.app.market_data.upstox_feed import UpstoxFeedWorker


class UpstoxFeedProvider(MarketDataFeedProvider):
    """Provider adapter wrapping single-owner UpstoxFeedWorker & official V3 Protobuf decoding."""

    name = "upstox"

    def __init__(self, worker: UpstoxFeedWorker):
        self.worker = worker

    @property
    def status(self) -> str:
        return self.worker.status

    @property
    def last_tick_at(self) -> Optional[str]:
        return self.worker.last_tick_at

    @property
    def last_error(self) -> Optional[str]:
        return self.worker.last_error

    @property
    def instrument_keys(self) -> List[str]:
        return self.worker.instrument_keys

    def set_on_tick(self, callback: Optional[Callable[[Dict[str, Any]], Any]]) -> None:
        self.worker.on_tick = callback

    async def run(self) -> None:
        await self.worker.run()

    async def stop(self) -> None:
        await self.worker.stop()

    async def sync_subscriptions(self, desired_keys: List[str]) -> None:
        await self.worker.sync_subscriptions(desired_keys)

    async def reload_credentials(self, access_token: str, token_type: str = "standard") -> None:
        await self.worker.reload_credentials(access_token, token_type=token_type)

    def get_health(self) -> FeedHealthSnapshot:
        return FeedHealthSnapshot(
            provider=self.name,
            status=self.worker.status,
            is_leader=self.worker.is_leader,
            is_stale=self.worker.is_stale(settings.UPSTOX_FEED_STALE_SECONDS),
            last_tick_at=self.worker.last_tick_at,
            last_error=self.worker.last_error,
            ticks_received=self.worker.ticks_received,
            reconnect_count=self.worker.reconnect_count,
            auth_failure_count=self.worker.auth_failure_count,
            subscribed_keys=list(self.worker.instrument_keys),
            token_type=self.worker.token_type,
        )
