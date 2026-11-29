import pytest
import asyncio
from backend.app.schemas.schemas import Candle, MarketQuote
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.market_data.replay import MarketReplayManager, ReplaySession

def test_parquet_data_validation():
    # Test _resample and data filtering logic
    candles = [
        # Normal candle
        Candle(timestamp="2026-10-01 09:15:00", open=100.0, high=105.0, low=95.0, close=102.0, volume=1000),
        # Corrupted candle: high < low (should not crash resampler)
        Candle(timestamp="2026-10-01 09:16:00", open=102.0, high=90.0, low=110.0, close=95.0, volume=1000),
    ]
    res = ParquetDataReader._resample(candles, "5m")
    assert len(res) == 1
    assert res[0].open == 100.0


def test_session_aware_resampling_daily():
    # 4 candles over 2 different days
    candles = [
        Candle(timestamp="2026-10-01 09:15:00", open=100.0, high=105.0, low=99.0, close=102.0, volume=1000),
        Candle(timestamp="2026-10-01 15:29:00", open=102.0, high=104.0, low=101.0, close=103.0, volume=1500),
        Candle(timestamp="2026-10-02 09:15:00", open=108.0, high=110.0, low=107.0, close=109.0, volume=2000),
        Candle(timestamp="2026-10-02 15:29:00", open=109.0, high=112.0, low=108.0, close=111.0, volume=2500),
    ]
    res = ParquetDataReader._resample(candles, "1d")
    # Must produce exactly 2 daily candles, not 1 chunked candle!
    assert len(res) == 2
    assert res[0].open == 100.0
    assert res[0].close == 103.0
    assert res[1].open == 108.0
    assert res[1].close == 111.0


@pytest.mark.asyncio
async def test_multi_user_replay_sessions_isolation():
    manager = MarketReplayManager()

    # Session 1 for User A
    sess_a = manager.get_or_create_session("sess_user_a", user_id="user_a")
    # Session 2 for User B
    sess_b = manager.get_or_create_session("sess_user_b", user_id="user_b")

    assert sess_a.session_id != sess_b.session_id
    assert sess_a.user_id != sess_b.user_id

    # Setting speed on session A does not affect session B
    sess_a.set_speed(5.0)
    assert sess_a.speed == 5.0
    assert sess_b.speed == 1.0

    # Pausing session A does not pause session B
    sess_a.is_paused = True
    assert sess_a.is_paused is True
    assert sess_b.is_paused is False

    await manager.stop_all()
