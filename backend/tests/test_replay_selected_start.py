from backend.app.market_data import replay as replay_module
from backend.app.market_data.replay import ReplaySession
from backend.app.schemas.schemas import Candle


def _candle(timestamp: str) -> Candle:
    return Candle(timestamp=timestamp, open=100, high=101, low=99, close=100, volume=1)


def test_replay_start_at_selects_exact_bar_and_keeps_forward_window(monkeypatch):
    rows = [
        _candle(f"2026-10-01T09:{minute:02d}:00")
        for minute in range(15, 25)
    ]
    observed = {}

    def iter_candles(**kwargs):
        observed.update(kwargs)
        yield rows

    monkeypatch.setattr(replay_module, "MAX_REPLAY_CANDLES", 3)
    monkeypatch.setattr(replay_module.ParquetDataReader, "iter_candles", iter_candles)

    session = ReplaySession("selected-start", owner_id="user-1")
    session.load_dataset("NIFTY50", timeframe="1m", start_at="2026-10-01T09:18:00+05:30")

    assert observed["start_date"] == "2026-10-01"
    assert [c.timestamp for c in session.candles] == [
        "2026-10-01T09:18:00",
        "2026-10-01T09:19:00",
        "2026-10-01T09:20:00",
    ]
    assert session.requested_start_at == "2026-10-01 09:18:00"
    assert session.is_truncated is True
