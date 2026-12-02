from datetime import date, datetime
import asyncio
from zoneinfo import ZoneInfo

import pytest
import pyarrow.parquet as pq
import httpx

from backend.app.market_data.upstox_historical import (
    Candle, CandleProvenance, HistoricalIngestionManager, UpstoxHistoricalCache,
    parse_candles, request_windows,
    UpstoxHistoricalClient,
)

IST = ZoneInfo("Asia/Kolkata")


def test_v3_windows_obey_documented_request_limits():
    minutes = request_windows(date(2025, 1, 15), date(2025, 3, 2), "minutes", 5)
    assert minutes == [
        (date(2025, 1, 15), date(2025, 2, 14)),
        (date(2025, 2, 15), date(2025, 3, 2)),
    ]
    hour_windows = request_windows(date(2025, 1, 1), date(2025, 7, 1), "hours", 1)
    assert len(hour_windows) == 3
    assert all((end - start).days < 92 for start, end in hour_windows)
    daily = request_windows(date(2000, 1, 1), date(2021, 1, 1), "days", 1)
    assert len(daily) == 3
    assert request_windows(date(2000, 1, 1), date(2025, 1, 1), "weeks", 1) == [
        (date(2000, 1, 1), date(2025, 1, 1))
    ]


def test_documented_availability_and_intervals_are_validated():
    with pytest.raises(ValueError, match="available from 2022"):
        request_windows(date(2021, 12, 31), date(2022, 1, 1), "minutes", 1)
    with pytest.raises(ValueError, match="Unsupported"):
        request_windows(date(2024, 1, 1), date(2024, 1, 2), "months", 2)


def test_parse_timezone_sort_and_deduplicate_upstox_rows():
    candles = parse_candles({"data": {"candles": [
        ["2025-01-01T09:16:00+05:30", 2, 3, 1, 2.5, 100, 12],
        ["2025-01-01T03:46:00Z", 2, 4, 1, 3, 120, 15],
    ]}})
    assert len(candles) == 1
    assert candles[0].timestamp == datetime(2025, 1, 1, 9, 16, tzinfo=IST)
    assert candles[0].close == 3
    assert candles[0].volume == 120
    assert candles[0].open_interest == 15


def test_v3_client_uses_canonical_encoded_key_and_retries_rate_limit():
    requests = []

    async def exercise():
        async def handler(request):
            requests.append(request)
            if len(requests) == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            return httpx.Response(200, json={"status": "success", "data": {"candles": [
                ["2025-01-01T09:15:00+05:30", 1, 2, 1, 2, 10, 3],
            ]}})

        wire = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client = UpstoxHistoricalClient("test-token", client=wire, requests_per_second=1000)
        try:
            rows = await client.fetch_window("NSE_EQ|INE002A01018", "minutes", 1,
                                             date(2025, 1, 1), date(2025, 1, 31))
            assert len(rows) == 1
        finally:
            await wire.aclose()
        assert len(requests) == 2
        assert b"%7C" in requests[1].url.raw_path
        assert requests[1].url.path.endswith("/2025-01-31/2025-01-01")
        assert requests[1].headers["Authorization"] == "Bearer test-token"

    asyncio.run(exercise())


def test_cache_persists_provenance_and_skips_fully_covered_windows(tmp_path):
    calls = []

    async def fetch(key, unit, interval, start, end):
        calls.append((key, unit, interval, start, end))
        return [Candle(datetime(2025, 1, 2, 9, 15, tzinfo=IST), 100, 101, 99, 100.5, 200)]

    cache = UpstoxHistoricalCache(tmp_path / "upstox-only")
    manager = HistoricalIngestionManager(fetch, cache)
    candles, provenance = asyncio.run(manager.get_candles(
        "NSE_EQ|INE002A01018", "minutes", 5, date(2025, 1, 1), date(2025, 1, 31),
    ))
    assert len(candles) == 1
    assert len(calls) == 1
    assert provenance.source == "UPSTOX_HISTORICAL_V3"
    candles2, _ = asyncio.run(manager.get_candles(
        "NSE_EQ|INE002A01018", "minutes", 5, date(2025, 1, 1), date(2025, 1, 31),
    ))
    assert candles2 == candles
    assert len(calls) == 1
    parquet_path = cache._paths(CandleProvenance("NSE_EQ|INE002A01018", "minutes", 5))[0]
    assert pq.read_schema(parquet_path).metadata[b"algosphere.provenance"]
