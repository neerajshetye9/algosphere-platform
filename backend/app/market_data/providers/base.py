from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class FeedHealthSnapshot:
    provider: str
    status: str
    is_leader: bool = False
    is_stale: bool = False
    last_tick_at: Optional[str] = None
    last_error: Optional[str] = None
    ticks_received: int = 0
    reconnect_count: int = 0
    auth_failure_count: int = 0
    subscribed_keys: List[str] = field(default_factory=list)
    token_type: str = "standard"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class MarketDataFeedProvider(ABC):
    """Provider-agnostic interface for real-time market data ingestion into the shared bus."""

    name: str = "abstract"

    @abstractmethod
    async def run(self) -> None:
        """Main lifecycle loop (leader election, connect, normalize, publish)."""

    @abstractmethod
    async def stop(self) -> None:
        """Gracefully close upstream connections."""

    @abstractmethod
    async def sync_subscriptions(self, desired_keys: List[str]) -> None:
        """Update subscribed instrument keys dynamically."""

    @abstractmethod
    async def reload_credentials(self, access_token: str, token_type: str = "standard") -> None:
        """Apply updated provider credentials cleanly and trigger controlled reconnect."""

    @abstractmethod
    def get_health(self) -> FeedHealthSnapshot:
        """Return safe non-secret operational health & metrics snapshot."""

    @abstractmethod
    def set_on_tick(self, callback: Optional[Callable[[Dict[str, Any]], Any]]) -> None:
        """Register an optional internal callback (e.g. paper-trading order trigger)."""
