import asyncio
import pytest
from datetime import datetime, timezone
from upstox_client.feeder.proto import MarketDataFeedV3_pb2

from backend.app.market_data.redis_bus import RedisLeaderLease, RedisMarketDataBus
from backend.app.market_data.upstox_feed import normalize_feed_response


class FakeRedis:
    def __init__(self):
        self.values = {}
        self.published = []
        self.streamed = []

    async def set(self, key, value, nx, ex):
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    async def eval(self, script, numkeys, key, value, ttl=None):
        if self.values.get(key) != value:
            return 0
        if "expire" in script:
            return 1
        del self.values[key]
        return 1

    async def xadd(self, stream, data, maxlen, approximate):
        self.streamed.append((stream, data, maxlen))
        return str(len(self.streamed))

    async def publish(self, channel, payload):
        self.published.append((channel, payload))


def test_redis_bus_persists_bounded_stream_and_publishes():
    client = FakeRedis()
    bus = RedisMarketDataBus("redis://unused", client=client, stream_maxlen=25)
    stream_id = asyncio.run(bus.publish({"source": "UPSTOX_MARKET_FEED_V3", "instrument_key": "NSE_EQ|1"}))
    assert stream_id == "1"
    assert client.streamed[0][2] == 25
    assert client.published[0][0] == "algosphere:market:updates"


def test_feed_leader_lease_only_renews_and_releases_its_own_value():
    client = FakeRedis()
    first = RedisLeaderLease(client)
    second = RedisLeaderLease(client)
    async def exercise():
        assert await first.acquire() is True
        assert await second.acquire() is False
        assert await second.renew() is False
        assert await first.renew() is True
        await second.release()
        assert await first.renew() is True
        await first.release()
    asyncio.run(exercise())
    assert first.name not in client.values


def test_upstox_v3_protobuf_normalization_keeps_only_available_values():
    response = MarketDataFeedV3_pb2.FeedResponse()
    ltpc = response.feeds["NSE_EQ|INE002A01018"].ltpc
    ltpc.ltp = 125.5
    ltpc.ltt = 1795737600000
    ltpc.ltq = 4
    ltpc.cp = 123.0
    events = normalize_feed_response(
        response.SerializeToString(),
        {"NSE_EQ|INE002A01018": "RELIANCE"},
        datetime(2026, 11, 27, tzinfo=timezone.utc),
    )
    assert len(events) == 1
    event = events[0]
    assert event["instrument_key"] == "NSE_EQ|INE002A01018"
    assert event["trading_symbol"] == "RELIANCE"
    assert event["symbol"] == "RELIANCE"
    assert event["last_price"] == 125.5
    assert "open_interest" not in event
    assert event["source"] == "UPSTOX_MARKET_FEED_V3"
