import gzip
import asyncio
import json
from datetime import date

import httpx
import pytest

from backend.app.market_data.upstox_instruments import InstrumentMasterStore, parse_instrument_master


def test_instrument_master_uses_canonical_keys_and_millisecond_expiry(tmp_path):
    rows = [{
        "segment": "NSE_FO", "name": "RELIANCE", "exchange": "NSE",
        "expiry": 1795737599000, "instrument_type": "CE", "trading_symbol": "RELIANCE 1400 CE",
        "instrument_key": "NSE_FO|123", "lot_size": 250, "tick_size": 5,
        "strike_price": 1400, "underlying_key": "NSE_EQ|INE002A01018",
    }]
    inst = parse_instrument_master(rows)[0]
    assert inst.instrument_key == "NSE_FO|123"
    assert inst.option_type == "CE"
    assert inst.expiry == date(2026, 11, 27)
    store = InstrumentMasterStore(tmp_path)
    store.master_file.write_text(json.dumps(rows))
    assert store.search("reliance", segment="NSE_FO", strike=1400)[0].instrument_key == "NSE_FO|123"


def test_failed_refresh_keeps_previous_instrument_master(tmp_path):
    store = InstrumentMasterStore(tmp_path)
    old = [{"instrument_key": "NSE_EQ|KEEP", "segment": "NSE_EQ", "trading_symbol": "KEEP"}]
    store.master_file.parent.mkdir(parents=True, exist_ok=True)
    store.master_file.write_text(json.dumps(old))

    async def handler(request):
        return httpx.Response(200, content=gzip.compress(b"[]"))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    async def refresh_and_close():
        try:
            with pytest.raises(ValueError, match="no valid instrument"):
                await store.refresh("https://example.test/master.json.gz", client)
        finally:
            await client.aclose()
    asyncio.run(refresh_and_close())
    assert store.load()[0].instrument_key == "NSE_EQ|KEEP"
