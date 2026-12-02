"""Upstox Historical Candle V3 client and isolated, provenance-aware cache.

This cache is intentionally independent from HISTORICAL_DATA_ROOT and the
curated NIFTY archive. The broker API is only a data source; it has no order
execution responsibilities in AlgoSphere.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import random
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
import pyarrow as pa
import pyarrow.parquet as pq


IST = ZoneInfo("Asia/Kolkata")
API_ROOT = "https://api.upstox.com/v3/historical-candle"
INTRADAY_API_ROOT = "https://api.upstox.com/v3/historical-candle/intraday"
UPSTOX_API_V2 = "https://api.upstox.com/v2"
UPSTOX_API_V3 = "https://api.upstox.com/v3"


@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    open_interest: Optional[float] = None


@dataclass(frozen=True)
class CandleProvenance:
    instrument_key: str
    unit: str
    interval: int
    source: str = "UPSTOX_HISTORICAL_V3"
    quality: str = "BROKER_REPORTED"


def validate_interval(unit: str, interval: int) -> None:
    allowed = {
        "minutes": range(1, 301),
        "hours": range(1, 6),
        "days": range(1, 2),
        "weeks": range(1, 2),
        "months": range(1, 2),
    }
    if unit not in allowed or interval not in allowed[unit]:
        raise ValueError(f"Unsupported Upstox V3 candle interval: {unit}/{interval}")


def _add_months(value: date, months: int) -> date:
    month0 = value.month - 1 + months
    year = value.year + month0 // 12
    month = month0 % 12 + 1
    # Keep the next window boundary valid (e.g. Jan 31 -> Feb 28).
    import calendar
    return date(year, month, min(value.day, calendar.monthrange(year, month)[1]))


def request_windows(start: date, end: date, unit: str, interval: int) -> list[tuple[date, date]]:
    """Split inclusive ranges to documented V3 maximum retrieval windows."""
    validate_interval(unit, interval)
    if start > end:
        raise ValueError("start date must be on or before end date")
    earliest = date(2022, 1, 1) if unit in ("minutes", "hours") else date(2000, 1, 1)
    if start < earliest:
        raise ValueError(f"{unit} history is available from {earliest.isoformat()}")
    if unit == "minutes" and interval <= 15:
        months = 1
    elif unit in ("minutes", "hours"):
        months = 3
    elif unit == "days":
        months = 120  # decade-sized maximum request
    else:
        months = 0  # weeks and months have no documented range cap
    if not months:
        return [(start, end)]
    windows: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        next_boundary = _add_months(cursor, months)
        window_end = min(end, next_boundary - timedelta(days=1))
        windows.append((cursor, window_end))
        cursor = window_end + timedelta(days=1)
    return windows


def parse_candles(payload: dict[str, Any]) -> list[Candle]:
    rows = payload.get("data", {}).get("candles")
    if rows is None:
        raise ValueError("Upstox V3 response is missing data.candles")
    candles: dict[datetime, Candle] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) < 6:
            raise ValueError("Upstox V3 returned a malformed candle row")
        stamp = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=IST)
        stamp = stamp.astimezone(IST)
        oi = float(row[6]) if len(row) > 6 and row[6] is not None else None
        candle = Candle(stamp, *(float(v) for v in row[1:5]), int(row[5] or 0), oi)
        if (not all(math.isfinite(value) for value in (candle.open, candle.high, candle.low, candle.close))
                or candle.high < max(candle.open, candle.close)
                or candle.low > min(candle.open, candle.close)
                or candle.high < candle.low):
            raise ValueError("Upstox V3 returned an invalid OHLC candle")
        candles[stamp] = candle  # latest duplicate row wins deterministically
    return [candles[k] for k in sorted(candles)]


FetchWindow = Callable[[str, str, int, date, date], Awaitable[list[Candle]]]


class UpstoxHistoricalClient:
    """Small V3-only HTTP client with bounded concurrency and retry handling."""
    def __init__(self, access_token: str, *, client: Optional[httpx.AsyncClient] = None,
                 requests_per_second: float = 5.0, max_retries: int = 5):
        if not access_token:
            raise ValueError("UPSTOX_ACCESS_TOKEN is required for Upstox history")
        self._token = access_token
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(25.0),
            limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=15.0),
        )
        self._owns_client = client is None
        self._interval = 1.0 / max(0.1, requests_per_second)
        self._last_request = 0.0
        self._lock = asyncio.Lock()
        self._max_retries = max_retries
        self._server_utc_epoch: Optional[float] = None
        self._server_mono: Optional[float] = None

    def _record_server_date(self, response: httpx.Response) -> None:
        date_hdr = response.headers.get("Date") or response.headers.get("date")
        if not date_hdr:
            return
        try:
            dt = parsedate_to_datetime(date_hdr)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            self._server_utc_epoch = dt.astimezone(timezone.utc).timestamp()
            self._server_mono = time.monotonic()
        except Exception:
            pass

    def get_server_utc_epoch(self) -> Optional[float]:
        if self._server_utc_epoch is None or self._server_mono is None:
            return None
        return self._server_utc_epoch + (time.monotonic() - self._server_mono)

    def server_clock_age_seconds(self) -> float:
        if self._server_mono is None:
            return float("inf")
        return time.monotonic() - self._server_mono

    async def probe_server_time(self) -> Optional[float]:
        try:
            response = await self._client.head(
                f"{UPSTOX_API_V2}/market/holidays",
                headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"},
                timeout=3.5,
            )
            self._record_server_date(response)
        except Exception:
            pass
        return self.get_server_utc_epoch()

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request_json(self, url: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        for attempt in range(self._max_retries + 1):
            async with self._lock:
                wait = self._interval - (time.monotonic() - self._last_request)
                if wait > 0:
                    await asyncio.sleep(wait)
                self._last_request = time.monotonic()
            try:
                response = await self._client.get(url, params=params, headers={
                    "Authorization": f"Bearer {self._token}",
                    "Accept": "application/json",
                })
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
                if attempt >= self._max_retries:
                    raise
                await asyncio.sleep(min(10.0, 0.35 * 2 ** attempt) + random.random() * 0.15)
                continue
            self._record_server_date(response)
            if response.status_code == 429 or response.status_code >= 500:
                if attempt >= self._max_retries:
                    response.raise_for_status()
                retry_after = response.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else min(30.0, 0.5 * 2 ** attempt)
                await asyncio.sleep(delay + random.random() * 0.2)
                continue
            response.raise_for_status()
            payload = response.json()
            if payload.get("status") not in (None, "success"):
                raise RuntimeError(f"Upstox API returned status {payload.get('status')}")
            return payload
        raise RuntimeError("Upstox API retry budget exhausted")

    async def fetch_window(self, instrument_key: str, unit: str, interval: int,
                           start: date, end: date) -> list[Candle]:
        validate_interval(unit, interval)
        if not instrument_key or "\n" in instrument_key:
            raise ValueError("A canonical instrument_key is required")
        url = (f"{API_ROOT}/{quote(instrument_key, safe='')}/{unit}/{interval}/"
               f"{end.isoformat()}/{start.isoformat()}")
        payload = await self._request_json(url)
        return parse_candles(payload)

    async def fetch_intraday(self, instrument_key: str, unit: str, interval: int) -> list[Candle]:
        """Fetch today's current trading session candles via Upstox V3 intraday endpoint."""
        validate_interval(unit, interval)
        if not instrument_key or "\n" in instrument_key:
            raise ValueError("A canonical instrument_key is required")
        url = f"{INTRADAY_API_ROOT}/{quote(instrument_key, safe='')}/{unit}/{interval}"
        payload = await self._request_json(url)
        return parse_candles(payload)

    async def fetch_ltp(self, instrument_keys: list[str]) -> dict[str, dict[str, Any]]:
        """Batch fetch V3 LTP/cp/ltq/volume for up to 500 canonical instrument keys."""
        if not instrument_keys:
            return {}
        results: dict[str, dict[str, Any]] = {}
        for idx in range(0, len(instrument_keys), 500):
            chunk = instrument_keys[idx:idx + 500]
            payload = await self._request_json(
                f"{UPSTOX_API_V3}/market-quote/ltp",
                params={"instrument_key": ",".join(chunk)},
            )
            data = payload.get("data") or {}
            if isinstance(data, dict):
                results.update(data)
        return results

    async def fetch_full_quotes(self, instrument_keys: list[str]) -> dict[str, dict[str, Any]]:
        """Fetch full V2 market quotes including OHLC, OI, and depth."""
        if not instrument_keys:
            return {}
        results: dict[str, dict[str, Any]] = {}
        for idx in range(0, len(instrument_keys), 500):
            chunk = instrument_keys[idx:idx + 500]
            payload = await self._request_json(
                f"{UPSTOX_API_V2}/market-quote/quotes",
                params={"instrument_key": ",".join(chunk)},
            )
            data = payload.get("data") or {}
            if isinstance(data, dict):
                results.update(data)
        return results

    async def fetch_option_contracts(
        self, instrument_key: str, expiry_date: Optional[str] = None
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"instrument_key": instrument_key}
        if expiry_date:
            params["expiry_date"] = expiry_date
        payload = await self._request_json(f"{UPSTOX_API_V2}/option/contract", params=params)
        data = payload.get("data")
        return data if isinstance(data, list) else []

    async def fetch_option_chain(self, instrument_key: str, expiry_date: str) -> list[dict[str, Any]]:
        payload = await self._request_json(
            f"{UPSTOX_API_V2}/option/chain",
            params={"instrument_key": instrument_key, "expiry_date": expiry_date},
        )
        data = payload.get("data")
        return data if isinstance(data, list) else []

    async def fetch_option_greeks(self, instrument_keys: list[str]) -> dict[str, dict[str, Any]]:
        if not instrument_keys:
            return {}
        results: dict[str, dict[str, Any]] = {}
        for idx in range(0, len(instrument_keys), 50):
            chunk = instrument_keys[idx:idx + 50]
            payload = await self._request_json(
                f"{UPSTOX_API_V3}/market-quote/option-greek",
                params={"instrument_key": ",".join(chunk)},
            )
            data = payload.get("data") or {}
            if isinstance(data, dict):
                results.update(data)
        return results


class UpstoxHistoricalCache:
    """Atomic Parquet cache kept out of curated historical dataset roots."""
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()

    def _paths(self, provenance: CandleProvenance) -> tuple[Path, Path]:
        key = hashlib.sha256(provenance.instrument_key.encode()).hexdigest()
        folder = self.root / key[:2] / key
        name = f"{provenance.unit}_{provenance.interval}"
        return folder / f"{name}.parquet", folder / f"{name}.coverage.json"

    def load(self, provenance: CandleProvenance) -> list[Candle]:
        data_path, _ = self._paths(provenance)
        if not data_path.exists():
            return []
        table = pq.read_table(data_path)
        return [Candle(
            timestamp=row["timestamp"].astimezone(IST),
            open=float(row["open"]), high=float(row["high"]),
            low=float(row["low"]), close=float(row["close"]),
            volume=int(row["volume"]),
            open_interest=float(row["open_interest"]) if row["open_interest"] is not None else None,
        ) for row in table.to_pylist()]

    def covered(self, provenance: CandleProvenance, start: date, end: date) -> bool:
        _, coverage_path = self._paths(provenance)
        if not coverage_path.exists():
            return False
        coverage = json.loads(coverage_path.read_text())
        return any(date.fromisoformat(a) <= start and date.fromisoformat(b) >= end
                   for a, b in coverage.get("ranges", []))

    def store(self, provenance: CandleProvenance, candles: Iterable[Candle],
              covered_range: tuple[date, date]) -> None:
        self.store_many(provenance, candles, [covered_range])

    def store_many(self, provenance: CandleProvenance, candles: Iterable[Candle],
                   covered_ranges: list[tuple[date, date]]) -> None:
        data_path, coverage_path = self._paths(provenance)
        data_path.parent.mkdir(parents=True, exist_ok=True)
        combined = {c.timestamp.astimezone(IST): c for c in self.load(provenance)}
        for candle in candles:
            combined[candle.timestamp.astimezone(IST)] = candle
        ordered = [combined[t] for t in sorted(combined)]
        schema = pa.schema([
            ("timestamp", pa.timestamp("us", tz="Asia/Kolkata")),
            ("open", pa.float64()), ("high", pa.float64()), ("low", pa.float64()),
            ("close", pa.float64()), ("volume", pa.int64()), ("open_interest", pa.float64()),
            ("instrument_key", pa.string()), ("source", pa.string()), ("unit", pa.string()),
            ("interval", pa.int32()), ("quality", pa.string()),
        ])
        table = pa.Table.from_pylist([{
            "timestamp": c.timestamp, "open": c.open, "high": c.high, "low": c.low,
            "close": c.close, "volume": c.volume, "open_interest": c.open_interest,
            "instrument_key": provenance.instrument_key, "source": provenance.source,
            "unit": provenance.unit, "interval": provenance.interval, "quality": provenance.quality,
        } for c in ordered], schema=schema)
        meta = dict(table.schema.metadata or {})
        meta[b"algosphere.provenance"] = json.dumps(asdict(provenance), sort_keys=True).encode()
        table = table.replace_schema_metadata(meta)
        _atomic_parquet_write(table, data_path)
        existing = json.loads(coverage_path.read_text()).get("ranges", []) if coverage_path.exists() else []
        existing.extend([[start.isoformat(), end.isoformat()] for start, end in covered_ranges])
        merged = _merge_ranges(existing)
        _atomic_text_write(json.dumps({"ranges": merged}, separators=(",", ":")), coverage_path)


def _merge_ranges(ranges: list[list[str]]) -> list[list[str]]:
    items = sorted((date.fromisoformat(a), date.fromisoformat(b)) for a, b in ranges)
    merged: list[list[date]] = []
    for start, end in items:
        if merged and start <= merged[-1][1] + timedelta(days=1):
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [[a.isoformat(), b.isoformat()] for a, b in merged]


def _atomic_parquet_write(table: pa.Table, path: Path) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    os.close(fd)
    try:
        pq.write_table(table, tmp, compression="zstd")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _atomic_text_write(content: str, path: Path) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent, text=True)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


FetchIntraday = Callable[[str, str, int], Awaitable[list[Candle]]]


class HistoricalIngestionManager:
    """Cache-first date pagination plus live today-intraday V3 merge."""
    def __init__(
        self,
        fetch_window: FetchWindow,
        cache: UpstoxHistoricalCache,
        fetch_intraday: Optional[FetchIntraday] = None,
    ):
        self.fetch_window = fetch_window
        self.cache = cache
        self.fetch_intraday = fetch_intraday
        self._locks: dict[tuple[str, str, int], asyncio.Lock] = {}

    async def get_candles(
        self,
        instrument_key: str,
        unit: str,
        interval: int,
        start: date,
        end: date,
        *,
        include_intraday: bool = True,
    ) -> tuple[list[Candle], CandleProvenance]:
        provenance = CandleProvenance(instrument_key, unit, interval)
        today_ist = datetime.now(IST).date()
        hist_end = min(end, today_ist - timedelta(days=1)) if (include_intraday and self.fetch_intraday and end >= today_ist) else end

        if start <= hist_end:
            lock_key = (instrument_key, unit, interval)
            lock = self._locks.setdefault(lock_key, asyncio.Lock())
            async with lock:
                missing_ranges = []
                new_candles = []
                for window in request_windows(start, hist_end, unit, interval):
                    if self.cache.covered(provenance, *window):
                        continue
                    new_candles.extend(await self.fetch_window(instrument_key, unit, interval, *window))
                    missing_ranges.append(window)
                if missing_ranges:
                    self.cache.store_many(provenance, new_candles, missing_ranges)

        combined: dict[datetime, Candle] = {
            c.timestamp.astimezone(IST): c
            for c in self.cache.load(provenance)
            if start <= c.timestamp.astimezone(IST).date() <= end
        }

        if include_intraday and self.fetch_intraday and end >= today_ist:
            try:
                intraday_bars = await self.fetch_intraday(instrument_key, unit, interval)
                for bar in intraday_bars:
                    stamp = bar.timestamp.astimezone(IST)
                    if start <= stamp.date() <= end:
                        combined[stamp] = bar
            except Exception:
                # Intraday may be empty on weekends/holidays or before market open; preserve historical bars.
                pass

        result = [combined[t] for t in sorted(combined)]
        return result, provenance
