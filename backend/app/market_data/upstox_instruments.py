"""Upstox BOD instrument-master ingestion using canonical instrument keys."""
from __future__ import annotations

import gzip
import json
import os
import tempfile
import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

import httpx


DEFAULT_INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
IST = ZoneInfo("Asia/Kolkata")

SYMBOL_ALIASES: dict[str, str] = {
    "NIFTY": "NSE_INDEX|Nifty 50",
    "NIFTY50": "NSE_INDEX|Nifty 50",
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "NIFTY BANK": "NSE_INDEX|Nifty Bank",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT",
    "SENSEX": "BSE_INDEX|SENSEX",
    "INDIAVIX": "NSE_INDEX|India VIX",
}


def starter_instruments() -> list["UpstoxInstrument"]:
    """Curated canonical Upstox instruments available immediately before BOD master download."""
    return [
        UpstoxInstrument("NSE_INDEX|Nifty 50", "NSE_INDEX", "NSE", "Nifty 50 Index", "NIFTY50", "INDEX", 65, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_INDEX|Nifty Bank", "NSE_INDEX", "NSE", "Nifty Bank Index", "BANKNIFTY", "INDEX", 30, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_INDEX|Nifty Fin Service", "NSE_INDEX", "NSE", "Nifty Fin Service", "FINNIFTY", "INDEX", 65, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("BSE_INDEX|SENSEX", "BSE_INDEX", "BSE", "BSE SENSEX", "SENSEX", "INDEX", 20, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE002A01018", "NSE_EQ", "NSE", "Reliance Industries Ltd", "RELIANCE", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE467B01029", "NSE_EQ", "NSE", "Tata Consultancy Services Ltd", "TCS", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE009A01021", "NSE_EQ", "NSE", "Infosys Ltd", "INFY", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE040A01034", "NSE_EQ", "NSE", "HDFC Bank Ltd", "HDFCBANK", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE090A01021", "NSE_EQ", "NSE", "ICICI Bank Ltd", "ICICIBANK", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE062A01020", "NSE_EQ", "NSE", "State Bank of India", "SBIN", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE397D01024", "NSE_EQ", "NSE", "Bharti Airtel Ltd", "BHARTIARTL", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE154A01025", "NSE_EQ", "NSE", "ITC Ltd", "ITC", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE018A01030", "NSE_EQ", "NSE", "Larsen & Toubro Ltd", "LT", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
        UpstoxInstrument("NSE_EQ|INE155A01022", "NSE_EQ", "NSE", "Tata Motors Ltd", "TATAMOTORS", "EQ", 1, 0.05, source="UPSTOX_CATALOG"),
    ]


@dataclass(frozen=True)
class UpstoxInstrument:
    instrument_key: str
    segment: str
    exchange: str
    name: str
    trading_symbol: str
    instrument_type: str
    lot_size: int
    tick_size: float
    expiry: Optional[date] = None
    strike_price: Optional[float] = None
    underlying_key: Optional[str] = None
    option_type: Optional[str] = None
    is_expired: bool = False
    source: str = "UPSTOX_BOD_JSON"


def parse_instrument_master(rows: Iterable[dict[str, Any]]) -> list[UpstoxInstrument]:
    """Validate and normalize fields from Upstox's documented BOD JSON shape."""
    instruments: dict[str, UpstoxInstrument] = {}
    for row in rows:
        key = row.get("instrument_key")
        if not isinstance(key, str) or not key.strip():
            continue
        expiry_value = row.get("expiry")
        if isinstance(expiry_value, (int, float)):
            expiry = datetime.fromtimestamp(expiry_value / 1000, timezone.utc).astimezone(IST).date()
        else:
            expiry = date.fromisoformat(str(expiry_value)[:10]) if expiry_value else None
        option_type = row.get("instrument_type")
        if option_type not in ("CE", "PE"):
            option_type = row.get("option_type")
        instruments[key] = UpstoxInstrument(
            instrument_key=key,
            segment=str(row.get("segment") or ""),
            exchange=str(row.get("exchange") or ""),
            name=str(row.get("name") or row.get("short_name") or row.get("trading_symbol") or key),
            trading_symbol=str(row.get("trading_symbol") or row.get("tradingsymbol") or ""),
            instrument_type=str(row.get("instrument_type") or ""),
            lot_size=int(row.get("lot_size") or 1),
            tick_size=float(row.get("tick_size") or 0),
            expiry=expiry,
            strike_price=float(row["strike_price"]) if row.get("strike_price") not in (None, "") else None,
            underlying_key=str(row["underlying_key"]) if row.get("underlying_key") else None,
            option_type=str(option_type) if option_type in ("CE", "PE") else None,
            is_expired=bool(expiry and expiry < datetime.now(IST).date()),
        )
    return list(instruments.values())


class InstrumentMasterStore:
    """Atomic local mirror with mtime-indexed RAM lookup across all Upstox segments."""
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.master_file = self.root / "upstox-instruments.json"
        self.metadata_file = self.root / "upstox-instruments.metadata.json"
        self._cached_mtime: Optional[float] = None
        self._cached_items: list[UpstoxInstrument] = []
        self._by_key: dict[str, UpstoxInstrument] = {}
        self._by_symbol: dict[str, UpstoxInstrument] = {}

    def _build_indexes(self, items: list[UpstoxInstrument]) -> None:
        self._cached_items = items
        self._by_key = {item.instrument_key: item for item in items}
        self._by_symbol = {}
        # Prefer NSE_EQ / NSE_INDEX / non-expired entries when indexing by trading symbol
        priority = {"NSE_INDEX": 0, "BSE_INDEX": 1, "NSE_EQ": 2, "BSE_EQ": 3, "NSE_FO": 4, "MCX_FO": 5}
        for item in sorted(items, key=lambda x: (x.is_expired, priority.get(x.segment, 9))):
            sym = item.trading_symbol.strip().upper()
            if sym and sym not in self._by_symbol:
                self._by_symbol[sym] = item

    def load(self) -> list[UpstoxInstrument]:
        if not self.master_file.exists():
            return []
        mtime = self.master_file.stat().st_mtime
        if self._cached_mtime == mtime and self._cached_items:
            return self._cached_items
        parsed = parse_instrument_master(json.loads(self.master_file.read_text()))
        self._cached_mtime = mtime
        self._build_indexes(parsed)
        return self._cached_items

    def load_with_fallback(self) -> list[UpstoxInstrument]:
        items = self.load()
        return items if items else starter_instruments()

    def resolve(self, symbol_or_key: str) -> Optional[UpstoxInstrument]:
        raw = symbol_or_key.strip()
        if not raw:
            return None
        items = self.load_with_fallback()
        if not self._by_key:
            self._build_indexes(items)
        if raw in self._by_key:
            return self._by_key[raw]
        upper = raw.upper()
        alias_key = SYMBOL_ALIASES.get(upper)
        if alias_key and alias_key in self._by_key:
            return self._by_key[alias_key]
        if upper in self._by_symbol:
            return self._by_symbol[upper]
        for starter in starter_instruments():
            if starter.instrument_key == raw or starter.trading_symbol.upper() == upper:
                return starter
        return None

    def search(self, query: str, *, segment: Optional[str] = None, expiry: Optional[date] = None,
               strike: Optional[float] = None, limit: int = 50,
               include_expired: bool = True, use_fallback: bool = False) -> list[UpstoxInstrument]:
        needle = query.strip().casefold()
        source_items = self.load_with_fallback() if use_fallback else self.load()
        seg_priority = {"NSE_INDEX": 0, "BSE_INDEX": 1, "NSE_EQ": 2, "BSE_EQ": 3, "MCX_FO": 4, "NSE_FO": 5, "BSE_FO": 6}
        matches: list[tuple[tuple, UpstoxInstrument]] = []
        far_future = date(9999, 12, 31)

        for item in source_items:
            if not include_expired and item.is_expired:
                continue
            if segment and item.segment != segment:
                continue
            if expiry and item.expiry != expiry:
                continue
            if strike is not None and item.strike_price != strike:
                continue
            sym_cf = item.trading_symbol.casefold()
            name_cf = item.name.casefold()
            key_cf = item.instrument_key.casefold()
            if needle:
                if needle not in sym_cf and needle not in name_cf and needle not in key_cf:
                    continue
                if sym_cf == needle or key_cf == needle:
                    match_rank = 0
                elif sym_cf.startswith(needle) or name_cf.startswith(needle):
                    match_rank = 1
                else:
                    match_rank = 2
            else:
                match_rank = 0

            itype = item.instrument_type.upper()
            type_rank = 0 if itype in ("INDEX", "EQ") else (1 if itype.startswith("FUT") else 2)
            sort_key = (
                match_rank,
                seg_priority.get(item.segment, 9),
                type_rank,
                item.expiry or far_future,
                len(item.trading_symbol),
                item.trading_symbol,
            )
            matches.append((sort_key, item))

        matches.sort(key=lambda pair: pair[0])
        return [item for _, item in matches[:limit]]

    def _write_master_and_index(self, raw_bytes: bytes, url: str, is_gz: bool) -> int:
        payload = gzip.decompress(raw_bytes) if is_gz else raw_bytes
        records = json.loads(payload)
        if not isinstance(records, list):
            raise ValueError("Upstox instrument master must be a JSON array")
        parsed = parse_instrument_master(records)
        if not parsed:
            raise ValueError("Upstox instrument master contained no valid instrument keys")
        self.root.mkdir(parents=True, exist_ok=True)
        _atomic_write(self.master_file, json.dumps(records, separators=(",", ":")))
        _atomic_write(self.metadata_file, json.dumps({
            "source_url": url,
            "source": "UPSTOX_BOD_JSON",
            "refreshed_at": datetime.now(timezone.utc).isoformat(),
            "record_count": len(parsed),
        }, separators=(",", ":")))
        self._cached_mtime = self.master_file.stat().st_mtime
        self._build_indexes(parsed)
        return len(parsed)

    async def refresh(self, url: str = DEFAULT_INSTRUMENTS_URL,
                      client: Optional[httpx.AsyncClient] = None) -> int:
        owned = client is None
        client = client or httpx.AsyncClient(timeout=httpx.Timeout(60.0))
        try:
            response = await client.get(url, headers={"Accept": "application/json"})
            response.raise_for_status()
            is_gz = response.headers.get("content-type", "").lower().find("gzip") >= 0 or url.endswith(".gz")
            return await asyncio.to_thread(self._write_master_and_index, response.content, url, is_gz)
        finally:
            if owned:
                await client.aclose()


def _atomic_write(path: Path, content: str) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent, text=True)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


async def _refresh_from_environment() -> None:
    from backend.app.config import settings
    store = InstrumentMasterStore(settings.UPSTOX_INSTRUMENT_CACHE_DIR)
    count = await store.refresh(settings.UPSTOX_INSTRUMENT_MASTER_URL)
    print(f"Refreshed Upstox BOD instrument master: {count} records")


if __name__ == "__main__":
    asyncio.run(_refresh_from_environment())
