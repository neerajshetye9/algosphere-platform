import os
import json
import tempfile
import shutil
from datetime import datetime, date, timezone
from zoneinfo import ZoneInfo
import pytest
import pyarrow as pa
import pyarrow.parquet as pq
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import Base, get_db
from backend.app.models.entities import User
from backend.app.main import app
from backend.app.core.security import create_access_token

TEST_DB_URL = "sqlite:///:memory:"
test_engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()

@pytest.fixture(autouse=True)
def setup_test_db():
    Base.metadata.create_all(bind=test_engine)
    app.dependency_overrides[get_db] = override_get_db
    db = TestingSessionLocal()
    user = User(id="test_user_id", email="test@example.com", full_name="Test User", hashed_password="pw")
    db.add(user)
    db.commit()
    db.close()
    yield
    app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(bind=test_engine)

client = TestClient(app)
from backend.app.market_data.historical_dataset.service import historical_dataset_service
from backend.app.market_data.historical_dataset.manifest import ManifestManager
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery
from backend.app.market_data.historical_dataset.spot_reader import HistoricalSpotReader
from backend.app.market_data.historical_dataset.futures_reader import HistoricalFuturesReader
from backend.app.market_data.historical_dataset.options_reader import HistoricalOptionsReader
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.market_data.replay import ReplaySession

client = TestClient(app)

@pytest.fixture(scope="module")
def synthetic_dataset():
    """
    Creates an isolated synthetic historical dataset matching the exact schema and directory structure.
    """
    tmp_dir = tempfile.mkdtemp(prefix="test_nifty_dataset_")
    ist = ZoneInfo("Asia/Kolkata")

    # 1. Create manifest
    manifest_data = {
        "name": "NIFTY_TEST",
        "underlyings": {
            "NIFTY": {"months": 3, "rows": 1000, "first_date": "2026-01-01", "last_date": "2026-03-31"}
        },
        "partitions": [
            {"underlying": "NIFTY", "year": 2026, "month": 1, "path": "options/underlying=NIFTY/year=2026/month=01/part.parquet", "rows": 50, "first_date": "2026-01-01", "last_date": "2026-01-31"},
            {"underlying": "NIFTY", "year": 2026, "month": 2, "path": "options/underlying=NIFTY/year=2026/month=02/part.parquet", "rows": 50, "first_date": "2026-02-01", "last_date": "2026-02-28"},
            {"underlying": "NIFTY", "year": 2026, "month": 3, "path": "options/underlying=NIFTY/year=2026/month=03/part.parquet", "rows": 50, "first_date": "2026-03-01", "last_date": "2026-03-31"},
        ],
        "files": []
    }
    with open(os.path.join(tmp_dir, "_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest_data, f)

    # 2. Spot data
    spot_dir = os.path.join(tmp_dir, "spot", "underlying=NIFTY")
    os.makedirs(spot_dir, exist_ok=True)
    spot_ts = [
        datetime(2026, 1, 15, 9, 15, tzinfo=ist),
        datetime(2026, 1, 15, 9, 16, tzinfo=ist),
        datetime(2026, 1, 15, 9, 17, tzinfo=ist),
        datetime(2026, 1, 15, 9, 18, tzinfo=ist),
        datetime(2026, 1, 15, 9, 19, tzinfo=ist),
        datetime(2026, 1, 15, 9, 20, tzinfo=ist),
    ]
    spot_prices = [24000.0, 24010.5, 24005.0, 24020.0, 24015.0, 24030.0]
    spot_tbl = pa.Table.from_arrays(
        [pa.array(spot_ts, type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array(spot_prices, type=pa.float32())],
        names=["ts", "spot"]
    )
    pq.write_table(spot_tbl, os.path.join(spot_dir, "spot_1min.parquet"))

    # 3. Futures data
    fut_dir = os.path.join(tmp_dir, "futures", "underlying=NIFTY")
    os.makedirs(fut_dir, exist_ok=True)
    fut_ts = [
        datetime(2026, 1, 15, 9, 15, tzinfo=ist),
        datetime(2026, 1, 15, 9, 16, tzinfo=ist),
    ]
    fut_tbl = pa.Table.from_arrays(
        [
            pa.array(fut_ts, type=pa.timestamp("us", tz="Asia/Kolkata")),
            pa.array(["NIFTY26JANFUT", "NIFTY26JANFUT"], type=pa.string()),
            pa.array([date(2026, 1, 29), date(2026, 1, 29)], type=pa.date32()),
            pa.array([24050.0, 24060.0], type=pa.float32()),
            pa.array([24055.0, 24065.0], type=pa.float32()),
            pa.array([24045.0, 24058.0], type=pa.float32()),
            pa.array([24052.0, 24062.0], type=pa.float32()),
            pa.array([1000, 1500], type=pa.int32()),
            pa.array([50000, 50200], type=pa.int32()),
        ],
        names=["ts", "symbol", "expiry", "open", "high", "low", "close", "volume", "oi"]
    )
    pq.write_table(fut_tbl, os.path.join(fut_dir, "futures_1min_2026.parquet"))

    # 4. Options data (month=01 present, month=02 present, month=03 missing)
    opt_m1_dir = os.path.join(tmp_dir, "options", "underlying=NIFTY", "year=2026", "month=01")
    os.makedirs(opt_m1_dir, exist_ok=True)

    # We will put multiple contracts at the EXACT SAME TIMESTAMP to test that
    # shared timestamp does not cause rows to be discarded:
    # At 2026-01-15 15:10:00 IST:
    # 24000 CE, 24000 PE, 24100 CE, 24100 PE
    # Also at 2026-01-15 09:15:00 IST:
    # 24000 CE, 24000 PE
    ts_list = [
        datetime(2026, 1, 15, 9, 15, tzinfo=ist),
        datetime(2026, 1, 15, 9, 15, tzinfo=ist),
        datetime(2026, 1, 15, 15, 10, tzinfo=ist),
        datetime(2026, 1, 15, 15, 10, tzinfo=ist),
        datetime(2026, 1, 15, 15, 10, tzinfo=ist),
        datetime(2026, 1, 15, 15, 10, tzinfo=ist),
    ]
    dates = [date(2026, 1, 15)] * 6
    symbols = [
        "NIFTY26JAN24000CE", "NIFTY26JAN24000PE",
        "NIFTY26JAN24000CE", "NIFTY26JAN24000PE",
        "NIFTY26JAN24100CE", "NIFTY26JAN24100PE",
    ]
    expiries = [date(2026, 1, 29)] * 6
    strikes = [24000, 24000, 24000, 24000, 24100, 24100]
    rights = ["CE", "PE", "CE", "PE", "CE", "PE"]
    opens = [150.0, 140.0, 160.0, 130.0, 90.0, 190.0]
    highs = [155.0, 145.0, 165.0, 135.0, 95.0, 195.0]
    lows = [148.0, 138.0, 158.0, 128.0, 88.0, 188.0]
    closes = [152.0, 142.0, 162.0, 132.0, 92.0, 192.0]
    volumes = [500, 400, 1200, 1100, 800, 700]
    ois = [20000, 22000, 25000, 26000, 18000, 19000]
    spots = [24010.0] * 6
    forwards = [24030.0] * 6
    ttes = [0.038] * 6
    dtes = [14] * 6
    ivs = [0.14, 0.14, 0.135, 0.135, None, 0.138]  # Test None (NULL) handling
    deltas = [0.52, -0.48, 0.54, -0.46, 0.40, -0.60]
    gammas = [0.0008, 0.0008, 0.0008, 0.0008, 0.0007, 0.0007]
    vegas = [12.5, 12.5, 13.0, 13.0, 10.0, 11.0]
    thetas = [-7.5, -7.2, -7.8, -7.4, -6.5, -6.8]
    fut_prices = [24032.0] * 6

    opt_tbl = pa.Table.from_arrays(
        [
            pa.array(dates, type=pa.date32()),
            pa.array(ts_list, type=pa.timestamp("us", tz="Asia/Kolkata")),
            pa.array(symbols, type=pa.string()),
            pa.array(expiries, type=pa.date32()),
            pa.array(strikes, type=pa.int32()),
            pa.array(rights, type=pa.string()),
            pa.array(opens, type=pa.float32()),
            pa.array(highs, type=pa.float32()),
            pa.array(lows, type=pa.float32()),
            pa.array(closes, type=pa.float32()),
            pa.array(volumes, type=pa.int32()),
            pa.array(ois, type=pa.int32()),
            pa.array(spots, type=pa.float32()),
            pa.array(forwards, type=pa.float32()),
            pa.array(ttes, type=pa.float32()),
            pa.array(dtes, type=pa.int16()),
            pa.array(ivs, type=pa.float32()),
            pa.array(deltas, type=pa.float32()),
            pa.array(gammas, type=pa.float32()),
            pa.array(vegas, type=pa.float32()),
            pa.array(thetas, type=pa.float32()),
            pa.array(fut_prices, type=pa.float32()),
        ],
        names=[
            "date", "ts", "symbol", "expiry", "strike", "right",
            "open", "high", "low", "close", "volume", "oi",
            "spot", "forward", "tte", "dte", "iv", "delta", "gamma", "vega", "theta", "fut_price"
        ]
    )
    pq.write_table(opt_tbl, os.path.join(opt_m1_dir, "part.parquet"))

    # Month 2 with dummy data
    opt_m2_dir = os.path.join(tmp_dir, "options", "underlying=NIFTY", "year=2026", "month=02")
    os.makedirs(opt_m2_dir, exist_ok=True)
    m2_ts = [datetime(2026, 2, 10, 9, 15, tzinfo=ist)]
    m2_tbl = pa.Table.from_arrays(
        [
            pa.array([date(2026, 2, 10)], type=pa.date32()),
            pa.array(m2_ts, type=pa.timestamp("us", tz="Asia/Kolkata")),
            pa.array(["NIFTY26FEB24000CE"], type=pa.string()),
            pa.array([date(2026, 2, 26)], type=pa.date32()),
            pa.array([24000], type=pa.int32()),
            pa.array(["CE"], type=pa.string()),
            pa.array([120.0], type=pa.float32()),
            pa.array([125.0], type=pa.float32()),
            pa.array([118.0], type=pa.float32()),
            pa.array([122.0], type=pa.float32()),
            pa.array([300], type=pa.int32()),
            pa.array([15000], type=pa.int32()),
            pa.array([24050.0], type=pa.float32()),
            pa.array([24080.0], type=pa.float32()),
            pa.array([0.04], type=pa.float32()),
            pa.array([16], type=pa.int16()),
            pa.array([0.13], type=pa.float32()),
            pa.array([0.51], type=pa.float32()),
            pa.array([0.0008], type=pa.float32()),
            pa.array([11.0], type=pa.float32()),
            pa.array([-7.0], type=pa.float32()),
            pa.array([24082.0], type=pa.float32()),
        ],
        names=[
            "date", "ts", "symbol", "expiry", "strike", "right",
            "open", "high", "low", "close", "volume", "oi",
            "spot", "forward", "tte", "dte", "iv", "delta", "gamma", "vega", "theta", "fut_price"
        ]
    )
    pq.write_table(m2_tbl, os.path.join(opt_m2_dir, "part.parquet"))

    try:
        yield tmp_dir
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_manifest_and_partial_dataset_detection(synthetic_dataset):
    discovery = DatasetDiscovery(synthetic_dataset)
    underlyings = discovery.discover_underlyings()
    assert "NIFTY" in underlyings

    summary = discovery.get_summary("NIFTY")
    assert summary.months_here == 2
    assert summary.months_in_full_set == 3
    assert summary.complete is False  # Partial download detection!
    assert summary.has_spot is True
    assert summary.has_futures is True
    assert summary.has_options is True

    # Missing partition reporting (month 3 is documented in manifest but missing on disk)
    missing = discovery.get_missing_partitions("NIFTY")
    assert (2026, 3) in missing


def test_shared_timestamp_does_not_discard_different_contracts(synthetic_dataset):
    """
    Critical requirement: prove that a timestamp shared by different option contracts
    does NOT cause one contract to be discarded.
    """
    reader = HistoricalOptionsReader(synthetic_dataset, underlying="NIFTY")
    chain = reader.get_option_chain(date(2026, 1, 15), date(2026, 1, 29), at_time="15:10")
    
    # 4 distinct contract rows exist at 15:10:00 (24000 CE, 24000 PE, 24100 CE, 24100 PE)
    assert len(chain.chain) == 4
    strikes_and_rights = {(item.strike, item.right) for item in chain.chain}
    assert (24000.0, "CE") in strikes_and_rights
    assert (24000.0, "PE") in strikes_and_rights
    assert (24100.0, "CE") in strikes_and_rights
    assert (24100.0, "PE") in strikes_and_rights


def test_atm_selection_using_parity_forward(synthetic_dataset):
    """
    Tests that ATM strike selection uses parity forward, not spot.
    Forward is 24030.0. The listed strikes with both legs are 24000 and 24100.
    abs(24000 - 24030) = 30; abs(24100 - 24030) = 70.
    ATM strike must be 24000.
    """
    reader = HistoricalOptionsReader(synthetic_dataset, underlying="NIFTY")
    atm = reader.get_atm_strike(date(2026, 1, 15), date(2026, 1, 29), at_time="15:10", both_legs=True)
    assert atm == 24000


def test_ce_pe_straddle_timestamp_alignment(synthetic_dataset):
    """
    Tests synthetic straddle joined strictly on timestamp.
    """
    reader = HistoricalOptionsReader(synthetic_dataset, underlying="NIFTY")
    straddle = reader.get_straddle(date(2026, 1, 15), date(2026, 1, 29), strike=24000)
    assert len(straddle) == 2  # 09:15 and 15:10

    bar1 = straddle[0]
    # At 09:15: CE close 152, PE close 142 -> straddle = 294.0
    assert bar1.straddle == 294.0
    assert bar1.ce_close == 152.0
    assert bar1.pe_close == 142.0
    # Net delta: 0.52 + (-0.48) = 0.04
    assert round(bar1.net_delta, 4) == 0.04
    # Avg IV: (0.14 + 0.14)/2 = 0.14
    assert round(bar1.avg_iv, 4) == 0.14


def test_greeks_null_not_nan(synthetic_dataset):
    """
    Tests that unsolved Greeks are returned as None (NULL), never NaN.
    """
    reader = HistoricalOptionsReader(synthetic_dataset, underlying="NIFTY")
    bars = reader.get_contract_bars(date(2026, 1, 15), date(2026, 1, 29), strike=24100, right="CE")
    assert len(bars) == 1
    bar = bars[0]
    assert bar.greeks.iv is None  # We set IV to None in synthetic fixture
    assert bar.greeks.delta == 0.40


def test_spot_reader_session_resampling(synthetic_dataset):
    """
    Tests spot reader 1m and 5m resampling anchored to NSE session.
    """
    reader = HistoricalSpotReader(synthetic_dataset, underlying="NIFTY")
    candles_1m = reader.get_candles(start_date="2026-01-15", end_date="2026-01-15", timeframe="1m")
    assert len(candles_1m) == 6
    assert candles_1m[0].open == 24000.0

    candles_5m = reader.get_candles(start_date="2026-01-15", end_date="2026-01-15", timeframe="5m")
    assert len(candles_5m) > 0
    # First 5m bar covers 09:15 - 09:19
    first_5m = candles_5m[0]
    assert first_5m.open == 24000.0
    assert first_5m.high == 24020.0
    assert first_5m.low == 24000.0
    assert first_5m.close == 24015.0


def test_futures_reader_expiry_filtering(synthetic_dataset):
    reader = HistoricalFuturesReader(synthetic_dataset, underlying="NIFTY")
    expiries = reader.get_expiries()
    assert date(2026, 1, 29) in expiries

    bars = reader.load_futures(expiry=date(2026, 1, 29))
    assert len(bars) == 2
    assert bars[0].symbol == "NIFTY26JANFUT"
    assert bars[0].volume == 1000


def test_unconfigured_dataset_api_response():
    """
    When dataset root is not configured, API returns clear unconfigured status / 503.
    """
    historical_dataset_service.set_root_override(None)
    token = create_access_token({"sub": "test_user_id"})
    headers = {"Authorization": f"Bearer {token}"}

    # Availability endpoint reports configured=False
    resp = client.get("/api/v1/market-data/availability", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["configured"] is False
    assert data["status"] == "unconfigured"

    # Data endpoints fail with 503
    resp_spot = client.get("/api/v1/market-data/spot?underlying=NIFTY", headers=headers)
    assert resp_spot.status_code == 503
    assert "not configured" in resp_spot.json()["detail"]


def test_authenticated_api_endpoints_with_dataset(synthetic_dataset):
    """
    Tests authenticated API endpoints against the synthetic dataset.
    """
    historical_dataset_service.set_root_override(synthetic_dataset)
    token = create_access_token({"sub": "test_user_id"})
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Unauthenticated request rejected
    resp_unauth = client.get("/api/v1/market-data/availability")
    assert resp_unauth.status_code == 401

    # 2. Availability
    resp = client.get("/api/v1/market-data/availability", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["configured"] is True

    # 3. Spot candles
    resp_spot = client.get("/api/v1/market-data/spot?underlying=NIFTY&timeframe=1m", headers=headers)
    assert resp_spot.status_code == 200
    assert len(resp_spot.json()) == 6

    # 4. Futures
    resp_fut = client.get("/api/v1/market-data/futures?underlying=NIFTY", headers=headers)
    assert resp_fut.status_code == 200
    assert len(resp_fut.json()) == 2

    # 5. Options expiries
    resp_exp = client.get("/api/v1/market-data/options/expiries?underlying=NIFTY", headers=headers)
    assert resp_exp.status_code == 200
    assert "2026-01-29" in resp_exp.json()

    # 6. Option chain
    resp_chain = client.get(
        "/api/v1/market-data/options/chain?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&at_time=15:10",
        headers=headers
    )
    assert resp_chain.status_code == 200
    assert resp_chain.json()["atm_strike"] == 24000
    assert len(resp_chain.json()["chain"]) == 4

    # 7. Straddle
    resp_straddle = client.get(
        "/api/v1/market-data/options/straddle?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=24000",
        headers=headers
    )
    assert resp_straddle.status_code == 200
    assert len(resp_straddle.json()) == 2
    assert resp_straddle.json()[0]["straddle"] == 294.0

    # 8. Strikes
    resp_strikes = client.get(
        "/api/v1/market-data/options/strikes?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29",
        headers=headers
    )
    assert resp_strikes.status_code == 200
    assert 24000.0 in resp_strikes.json()

    # 9. Single Contract
    resp_contract = client.get(
        "/api/v1/market-data/options/contract?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=24000&right=CE",
        headers=headers
    )
    assert resp_contract.status_code == 200
    assert len(resp_contract.json()) == 2

    # 10. Expiry Depth
    resp_depth = client.get(
        "/api/v1/market-data/options/expiry-depth?underlying=NIFTY&date=2026-01-15",
        headers=headers
    )
    assert resp_depth.status_code == 200
    assert len(resp_depth.json()) >= 1
    assert resp_depth.json()[0]["strikes"] == 2

    # 11. Datasets summary list
    resp_datasets = client.get("/api/v1/market-data/datasets", headers=headers)
    assert resp_datasets.status_code == 200
    assert len(resp_datasets.json()) >= 1
    assert resp_datasets.json()[0]["underlying"] == "NIFTY"

    # 12. Validate endpoint
    resp_val = client.get("/api/v1/market-data/validate?underlying=NIFTY", headers=headers)
    assert resp_val.status_code == 200
    assert resp_val.json()["all_passed"] is True

    # Clean up override
    historical_dataset_service.set_root_override(None)


def test_validator_fails_closed_on_missing_options():
    empty_tmp = tempfile.mkdtemp(prefix="empty_dataset_")
    try:
        from backend.app.market_data.historical_dataset.validation import DatasetValidator
        val = DatasetValidator(empty_tmp)
        report = val.validate_underlying("NIFTY")
        assert report.all_passed is False
        assert report.checks[0].name == "options_files_present"
        assert report.checks[0].passed is False
    finally:
        shutil.rmtree(empty_tmp, ignore_errors=True)


def test_parquet_data_reader_and_replay_integration(synthetic_dataset):
    """
    Verifies that ParquetDataReader and ReplaySession can load NIFTY spot data
    from the historical dataset adapter without breaking existing flows.
    """
    historical_dataset_service.set_root_override(synthetic_dataset)

    # Calling load_candles for NIFTY (which has no sample_data single-file)
    # delegates to the historical dataset spot reader
    candles = ParquetDataReader.load_candles("NIFTY", timeframe="1m")
    assert len(candles) == 6
    assert candles[0].open == 24000.0

    # Replay session
    session = ReplaySession("test_replay_session", owner_id="user_123")
    session.load_dataset("NIFTY", timeframe="1m")
    assert len(session.candles) == 6
    assert session.current_symbol == "NIFTY"

    historical_dataset_service.set_root_override(None)
