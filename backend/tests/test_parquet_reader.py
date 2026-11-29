import pytest
from backend.app.market_data.parquet_reader import ParquetDataReader

def test_parquet_load_nifty():
    candles = ParquetDataReader.load_candles("NIFTY50", limit=100)
    assert len(candles) == 100
    assert candles[0].timestamp < candles[-1].timestamp
    assert candles[0].open > 0
    assert candles[0].high >= candles[0].low

def test_parquet_resampling():
    candles_1m = ParquetDataReader.load_candles("NIFTY50", timeframe="1m", limit=60)
    candles_5m = ParquetDataReader.load_candles("NIFTY50", timeframe="5m", limit=12)
    assert len(candles_1m) == 60
    assert len(candles_5m) == 12

def test_parquet_date_filter():
    candles = ParquetDataReader.load_candles(
        "NIFTY50",
        start_date="2026-10-01",
        end_date="2026-10-02"
    )
    assert len(candles) > 0
    for c in candles:
        assert c.timestamp.startswith("2026-10-01") or c.timestamp.startswith("2026-10-02")
