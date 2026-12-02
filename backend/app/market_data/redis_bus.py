"""Redis fanout and leader lease for a shared upstream feed worker.

Redis is optional for local single-process use. When configured, only the
lease holder owns the upstream broker connection; API workers consume ticks
from Redis and fan them out to their already-authenticated browser sockets.
"""
from __future__ import annotations

import asyncio
from collections import deque
import json
import uuid
from typing import Any, AsyncIterator, Iterable, List, Optional, Set

CHANNEL = "algosphere:market:updates"
STREAM = "algosphere:market:stream"
CONTROL_CHANNEL = "algosphere:market:control"
SUBSCRIPTIONS_KEY = "algosphere:market:subscriptions"


class InProcessMarketDataBus:
    """In-memory pub/sub bus mirroring RedisMarketDataBus for single-process local runs without Redis."""

    def __init__(self, stream_maxlen: int = 20_000):
        self.stream_maxlen = stream_maxlen
        self._recent: deque[dict[str, Any]] = deque(maxlen=stream_maxlen)
        self._subscribers: Set[asyncio.Queue[Optional[dict[str, Any]]]] = set()
        self._control_subscribers: Set[asyncio.Queue[Optional[dict[str, Any]]]] = set()
        self._shared_subscriptions: Set[str] = set()
        self.client = None

    async def publish(self, event: dict[str, Any]) -> str:
        msg_id = str(uuid.uuid4())
        self._recent.append(event)
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass
        return msg_id

    async def publish_control(self, command: dict[str, Any]) -> None:
        for queue in list(self._control_subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(command)
            except asyncio.QueueFull:
                pass

    async def listen_control(self) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[Optional[dict[str, Any]]] = asyncio.Queue(maxsize=256)
        self._control_subscribers.add(queue)
        try:
            while True:
                cmd = await queue.get()
                if cmd is None:
                    break
                yield cmd
        finally:
            self._control_subscribers.discard(queue)

    async def set_subscriptions(self, keys: Iterable[str]) -> None:
        self._shared_subscriptions = {k.strip() for k in keys if k and k.strip()}

    async def get_subscriptions(self) -> List[str]:
        return sorted(self._shared_subscriptions)

    async def listen(self) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[Optional[dict[str, Any]]] = asyncio.Queue(maxsize=2048)
        self._subscribers.add(queue)
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield event
        finally:
            self._subscribers.discard(queue)

    async def publish_control(self, command: dict[str, Any]) -> None:
        """Broadcast non-secret control signals (e.g. SYNC_SUBSCRIPTIONS, RELOAD_CREDENTIALS)."""
        payload = json.dumps(command, separators=(",", ":"), allow_nan=False)
        await self.client.publish(CONTROL_CHANNEL, payload)

    async def listen_control(self) -> AsyncIterator[dict[str, Any]]:
        pubsub = self.client.pubsub()
        await pubsub.subscribe(CONTROL_CHANNEL)
        try:
            async for item in pubsub.listen():
                if item.get("type") != "message":
                    continue
                try:
                    cmd = json.loads(item["data"])
                except (TypeError, ValueError, KeyError):
                    continue
                if isinstance(cmd, dict):
                    yield cmd
        finally:
            await pubsub.unsubscribe(CONTROL_CHANNEL)
            await pubsub.aclose()

    async def set_subscriptions(self, keys: Iterable[str]) -> None:
        clean = [k.strip() for k in keys if k and k.strip()]
        pipe = self.client.pipeline()
        pipe.delete(SUBSCRIPTIONS_KEY)
        if clean:
            pipe.sadd(SUBSCRIPTIONS_KEY, *clean)
        await pipe.execute()

    async def get_subscriptions(self) -> List[str]:
        members = await self.client.smembers(SUBSCRIPTIONS_KEY)
        return sorted(str(m) for m in (members or []))

    async def close(self) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:
                pass
        for queue in list(self._control_subscribers):
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:
                pass
        self._subscribers.clear()
        self._control_subscribers.clear()


class InProcessLeaderLease:
    """Single-process lease stub matching RedisLeaderLease."""

    def __init__(self, ttl_seconds: int = 30) -> None:
        self.ttl_seconds = ttl_seconds
        self.acquired = False

    async def acquire(self) -> bool:
        self.acquired = True
        return True

    async def renew(self) -> bool:
        return self.acquired

    async def release(self) -> None:
        self.acquired = False


class RedisMarketDataBus:
    def __init__(self, url: str, *, client: Any = None, stream_maxlen: int = 20_000):
        if not url and client is None:
            raise ValueError("A Redis URL or async Redis client is required")
        if client is None:
            try:
                from redis.asyncio import Redis
            except ImportError as exc:
                raise RuntimeError("Install redis to enable shared market-data fanout") from exc
            client = Redis.from_url(url, decode_responses=True, health_check_interval=30)
        self.client = client
        self.stream_maxlen = stream_maxlen

    async def publish(self, event: dict[str, Any]) -> str:
        """Persist bounded recent ticks for recovery, then notify live workers."""
        payload = json.dumps(event, separators=(",", ":"), allow_nan=False)
        stream_id = await self.client.xadd(
            STREAM, {"payload": payload}, maxlen=self.stream_maxlen, approximate=True
        )
        await self.client.publish(CHANNEL, payload)
        return stream_id

    async def listen(self) -> AsyncIterator[dict[str, Any]]:
        pubsub = self.client.pubsub()
        await pubsub.subscribe(CHANNEL)
        try:
            async for item in pubsub.listen():
                if item.get("type") != "message":
                    continue
                try:
                    event = json.loads(item["data"])
                except (TypeError, ValueError, KeyError):
                    continue
                if isinstance(event, dict):
                    yield event
        finally:
            await pubsub.unsubscribe(CHANNEL)
            await pubsub.aclose()

    async def publish_control(self, command: dict[str, Any]) -> None:
        """Broadcast non-secret control signals (e.g. SYNC_SUBSCRIPTIONS, RELOAD_CREDENTIALS)."""
        payload = json.dumps(command, separators=(",", ":"), allow_nan=False)
        await self.client.publish(CONTROL_CHANNEL, payload)

    async def listen_control(self) -> AsyncIterator[dict[str, Any]]:
        pubsub = self.client.pubsub()
        await pubsub.subscribe(CONTROL_CHANNEL)
        try:
            async for item in pubsub.listen():
                if item.get("type") != "message":
                    continue
                try:
                    cmd = json.loads(item["data"])
                except (TypeError, ValueError, KeyError):
                    continue
                if isinstance(cmd, dict):
                    yield cmd
        finally:
            await pubsub.unsubscribe(CONTROL_CHANNEL)
            await pubsub.aclose()

    async def set_subscriptions(self, keys: Iterable[str]) -> None:
        clean = [k.strip() for k in keys if k and k.strip()]
        pipe = self.client.pipeline()
        pipe.delete(SUBSCRIPTIONS_KEY)
        if clean:
            pipe.sadd(SUBSCRIPTIONS_KEY, *clean)
        await pipe.execute()

    async def get_subscriptions(self) -> List[str]:
        members = await self.client.smembers(SUBSCRIPTIONS_KEY)
        return sorted(str(m) for m in (members or []))

    async def close(self) -> None:
        await self.client.aclose()


class RedisLeaderLease:
    """Atomic expiring lease; compare-and-renew prevents stealing ownership."""
    _RENEW_SCRIPT = """
    if redis.call('get', KEYS[1]) == ARGV[1] then
      return redis.call('expire', KEYS[1], ARGV[2])
    end
    return 0
    """
    _RELEASE_SCRIPT = """
    if redis.call('get', KEYS[1]) == ARGV[1] then
      return redis.call('del', KEYS[1])
    end
    return 0
    """

    def __init__(self, client: Any, name: str = "algosphere:upstox-feed:leader", ttl_seconds: int = 20):
        self.client = client
        self.name = name
        self.ttl_seconds = ttl_seconds
        self.value = str(uuid.uuid4())
        self.acquired = False

    async def acquire(self) -> bool:
        self.acquired = bool(await self.client.set(self.name, self.value, nx=True, ex=self.ttl_seconds))
        return self.acquired

    async def renew(self) -> bool:
        self.acquired = bool(await self.client.eval(self._RENEW_SCRIPT, 1, self.name, self.value, self.ttl_seconds))
        return self.acquired

    async def release(self) -> None:
        if self.acquired:
            await self.client.eval(self._RELEASE_SCRIPT, 1, self.name, self.value)
            self.acquired = False
