import os
import tempfile
from datetime import datetime, timezone
from unittest.mock import patch
import pytest
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.schemas.schemas import Candle
from backend.app.market_data.parquet_reader import (
    ParquetDataReader, MarketDataStorageProvider, LocalStorageProvider, S3StorageProvider
)


@pytest.fixture
def sample_multibatch_parquet(tmp_path):
    """Creates a multi-row-group Parquet file to verify streaming batch processing."""
    timestamps = [
        "2026-10-01 09:15:00",
        "2026-10-01 09:16:00",
        "2026-10-01 09:17:00",
        "2026-10-01 09:18:00",
        "2026-10-02 09:15:00",
        "2026-10-02 09:16:00",
        "2026-10-02 09:17:00",
        "2026-10-02 09:18:00",
    ]
    data = {
        "datetime": timestamps,
        "open": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0],
        "high": [105.0, 106.0, 107.0, 108.0, 109.0, 110.0, 111.0, 112.0],
        "low": [99.0, 100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0],
        "close": [102.0, 103.0, 104.0, 105.0, 106.0, 107.0, 108.0, 109.0],
        "volume": [1000, 1100, 1200, 1300, 1400, 1500, 1600, 1700],
        "open_interest": [0, 0, 0, 0, 0, 0, 0, 0]
    }
    table = pa.Table.from_pydict(data)
    file_path = str(tmp_path / "TEST_STREAM_1m.parquet")
    # Write with row_group_size=2 to ensure 4 distinct row groups / batches
    pq.write_table(table, file_path, row_group_size=2)
    return file_path, table


class DirectFileProvider(MarketDataStorageProvider):
    def __init__(self, file_path: str):
        self.file_path = file_path

    def get_parquet_file(self, symbol: str):
        return pq.ParquetFile(self.file_path), self.file_path

    def iter_batches(self, symbol, columns, batch_size=2, start_date=None, end_date=None):
        from backend.app.market_data.parquet_reader import _prune_row_groups
        pf, _ = self.get_parquet_file(symbol)
        row_groups = _prune_row_groups(pf, start_date, end_date)
        yield from pf.iter_batches(batch_size=batch_size, columns=columns, row_groups=row_groups)

    def read_table(self, symbol, columns, filters=None):
        return pq.read_table(self.file_path, columns=columns)


def test_multibatch_dataset_streaming_processed_correctly(sample_multibatch_parquet):
    """1. Multi-batch dataset is processed correctly in chunks."""
    file_path, _ = sample_multibatch_parquet
    provider = DirectFileProvider(file_path)

    candles = ParquetDataReader.load_candles("TEST_STREAM", storage_provider=provider)
    assert len(candles) == 8
    assert candles[0].timestamp == "2026-10-01 09:15:00"
    assert candles[-1].timestamp == "2026-10-02 09:18:00"
    assert candles[0].close == 102.0
    assert candles[-1].close == 109.0


def test_reader_does_not_call_read_table_on_streaming_path(sample_multibatch_parquet):
    """2. The reader does not call pq.read_table() for the streaming path."""
    file_path, _ = sample_multibatch_parquet
    provider = DirectFileProvider(file_path)

    # Patch pyarrow.parquet.read_table and verify it is NEVER invoked
    with patch("pyarrow.parquet.read_table", side_effect=AssertionError("pq.read_table() must not be called!")):
        candles = ParquetDataReader.load_candles("TEST_STREAM", storage_provider=provider)
        assert len(candles) == 8


def test_date_filtering_excludes_records_outside_requested_range(sample_multibatch_parquet):
    """3. Date filtering excludes records outside the requested range via row group pruning."""
    file_path, _ = sample_multibatch_parquet
    provider = DirectFileProvider(file_path)

    # Filter to only day 2
    candles_d2 = ParquetDataReader.load_candles(
        "TEST_STREAM",
        start_date="2026-10-02",
        end_date="2026-10-02",
        storage_provider=provider
    )
    assert len(candles_d2) == 4
    for c in candles_d2:
        assert c.timestamp.startswith("2026-10-02")


def test_native_timestamp_and_timezone_streaming(tmp_path):
    """4. Native timestamp and timezone datasets work seamlessly without string kernel errors."""
    dt1 = datetime(2026, 10, 1, 9, 15, tzinfo=timezone.utc)
    dt2 = datetime(2026, 10, 1, 9, 16, tzinfo=timezone.utc)
    dt3 = datetime(2026, 10, 1, 9, 17, tzinfo=timezone.utc)
    data = {
        "datetime": pa.array([dt1, dt2, dt3], type=pa.timestamp("us", tz="UTC")),
        "open": [100.0, 101.0, 102.0],
        "high": [105.0, 106.0, 107.0],
        "low": [99.0, 100.0, 101.0],
        "close": [102.0, 103.0, 104.0],
        "volume": [1000, 1100, 1200],
        "open_interest": [0, 0, 0]
    }
    table = pa.Table.from_pydict(data)
    file_path = str(tmp_path / "NATIVE_TS_1m.parquet")
    pq.write_table(table, file_path)

    provider = DirectFileProvider(file_path)
    candles = ParquetDataReader.load_candles("NATIVE_TS", storage_provider=provider)
    assert len(candles) == 3
    # Timezone policy: UTC-aware instant is converted to Asia/Kolkata (09:15 UTC -> 14:45 IST)
    assert candles[0].timestamp == "2026-10-01 14:45:00"
    assert candles[1].timestamp == "2026-10-01 14:46:00"
    assert candles[2].timestamp == "2026-10-01 14:47:00"


def test_naive_timestamp_preserves_ist_wall_clock(tmp_path):
    """Naive timestamps from local datasets retain their documented IST wall-clock representation."""
    dt1 = datetime(2026, 10, 1, 9, 15)
    dt2 = datetime(2026, 10, 1, 9, 16)
    data = {
        "datetime": pa.array([dt1, dt2], type=pa.timestamp("us")),
        "open": [100.0, 101.0],
        "high": [105.0, 106.0],
        "low": [99.0, 100.0],
        "close": [102.0, 103.0],
        "volume": [1000, 1100],
        "open_interest": [0, 0]
    }
    table = pa.Table.from_pydict(data)
    file_path = str(tmp_path / "NAIVE_TS_1m.parquet")
    pq.write_table(table, file_path)

    provider = DirectFileProvider(file_path)
    candles = ParquetDataReader.load_candles("NAIVE_TS", storage_provider=provider)
    assert len(candles) == 2
    assert candles[0].timestamp == "2026-10-01 09:15:00"
    assert candles[1].timestamp == "2026-10-01 09:16:00"


def test_duplicate_and_invalid_ohlcv_records_handled_correctly(tmp_path):
    """5. Duplicate and invalid OHLCV records are handled correctly and discarded."""
    data = {
        "datetime": [
            "2026-10-01 09:15:00",
            "2026-10-01 09:15:00",  # Duplicate timestamp
            "2026-10-01 09:16:00",  # Invalid High < Close
            "2026-10-01 09:17:00",  # Negative Volume
            "2026-10-01 09:18:00",  # Valid
        ],
        "open": [100.0, 100.0, 100.0, 100.0, 105.0],
        "high": [105.0, 105.0, 95.0, 105.0, 108.0],
        "low": [99.0, 99.0, 90.0, 99.0, 104.0],
        "close": [102.0, 102.0, 104.0, 102.0, 107.0],
        "volume": [1000, 1000, 1000, -500, 1500],
        "open_interest": [0, 0, 0, 0, 0]
    }
    table = pa.Table.from_pydict(data)
    file_path = str(tmp_path / "DIRTY_DATA_1m.parquet")
    pq.write_table(table, file_path)

    provider = DirectFileProvider(file_path)
    candles = ParquetDataReader.load_candles("DIRTY_DATA", storage_provider=provider)
    # Only 09:15:00 (first) and 09:18:00 must survive
    assert len(candles) == 2
    assert candles[0].timestamp == "2026-10-01 09:15:00"
    assert candles[1].timestamp == "2026-10-01 09:18:00"


def test_results_remain_chronologically_ordered(tmp_path):
    """6. Results remain chronologically ordered."""
    # Data with out-of-order batches
    data = {
        "datetime": ["2026-10-01 09:17:00", "2026-10-01 09:15:00", "2026-10-01 09:16:00"],
        "open": [102.0, 100.0, 101.0],
        "high": [107.0, 105.0, 106.0],
        "low": [101.0, 99.0, 100.0],
        "close": [104.0, 102.0, 103.0],
        "volume": [1200, 1000, 1100],
        "open_interest": [0, 0, 0]
    }
    table = pa.Table.from_pydict(data)
    file_path = str(tmp_path / "UNORDERED_1m.parquet")
    pq.write_table(table, file_path)

    provider = DirectFileProvider(file_path)
    candles = ParquetDataReader.load_candles("UNORDERED", storage_provider=provider)
    assert len(candles) == 3
    assert candles[0].timestamp == "2026-10-01 09:15:00"
    assert candles[1].timestamp == "2026-10-01 09:16:00"
    assert candles[2].timestamp == "2026-10-01 09:17:00"


def test_local_and_s3_produce_equivalent_candles(sample_multibatch_parquet):
    """7. Local and S3 implementations produce equivalent candles for the same input."""
    file_path, _ = sample_multibatch_parquet
    local_provider = DirectFileProvider(file_path)
    candles_local = ParquetDataReader.load_candles("TEST_STREAM", storage_provider=local_provider)

    # Mock S3 filesystem returning the same parquet file
    class MockS3StreamingProvider(MarketDataStorageProvider):
        def iter_batches(self, symbol, columns, batch_size=2, start_date=None, end_date=None):
            pf = pq.ParquetFile(file_path)
            yield from pf.iter_batches(batch_size=batch_size, columns=columns)

        def read_table(self, symbol, columns, filters=None):
            return pq.read_table(file_path, columns=columns)

    s3_mock_provider = MockS3StreamingProvider()
    candles_s3 = ParquetDataReader.load_candles("TEST_STREAM", storage_provider=s3_mock_provider)

    assert len(candles_local) == len(candles_s3)
    for c_loc, c_s3 in zip(candles_local, candles_s3):
        assert c_loc.timestamp == c_s3.timestamp
        assert c_loc.open == c_s3.open
        assert c_loc.high == c_s3.high
        assert c_loc.low == c_s3.low
        assert c_loc.close == c_s3.close
        assert c_loc.volume == c_s3.volume


def test_parquet_data_reader_iter_candles_streaming(sample_multibatch_parquet):
    """8. ParquetDataReader.iter_candles streams batches without full accumulation."""
    file_path, _ = sample_multibatch_parquet
    provider = DirectFileProvider(file_path)

    batches = list(ParquetDataReader.iter_candles("TEST_STREAM", batch_size=3, storage_provider=provider))
    assert len(batches) == 3  # 8 rows / 3 per batch -> batches of [3, 3, 2]
    assert len(batches[0]) == 3
    assert len(batches[1]) == 3
    assert len(batches[2]) == 2
    assert batches[0][0].timestamp == "2026-10-01 09:15:00"
    assert batches[2][-1].timestamp == "2026-10-02 09:18:00"
