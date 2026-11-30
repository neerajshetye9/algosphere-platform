import os
import json
import tempfile
import shutil
import hashlib
from datetime import datetime, date, timezone, timedelta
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
from backend.app.market_data.historical_dataset.service import historical_dataset_service
from backend.app.market_data.historical_dataset.manifest import ManifestManager
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery
from backend.app.market_data.historical_dataset.validation import DatasetValidator
from backend.app.market_data.historical_dataset.spot_reader import HistoricalSpotReader, SpotDataConflictError
from backend.app.market_data.historical_dataset.futures_reader import HistoricalFuturesReader, FuturesDataConflictError
from backend.app.market_data.historical_dataset.options_reader import HistoricalOptionsReader
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.market_data.replay import ReplaySession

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

    # 4. Options data (month=01 present, month=02 present, month=03 missing from disk)
    opt_m1_dir = os.path.join(tmp_dir, "options", "underlying=NIFTY", "year=2026", "month=01")
    os.makedirs(opt_m1_dir, exist_ok=True)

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

    # Month 2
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
    assert summary.complete is False
    assert summary.has_spot is True
    assert summary.has_futures is True
    assert summary.has_options is True

    # Missing partition reporting
    missing = discovery.get_missing_partitions("NIFTY")
    assert (2026, 3) in missing


def test_validation_parity_and_partial_status(synthetic_dataset):
    """
    Tests that a partial download is recognized as overall_status == 'partial',
    missing partitions are reported as missing rather than corrupt,
    and IV coverage, ATM delta, and fut_basis checks pass.
    """
    validator = DatasetValidator(synthetic_dataset)
    report = validator.validate_underlying("NIFTY")
    assert report.all_passed is True
    assert report.overall_status == "partial"
    assert len(report.missing_files) >= 1
    assert len(report.corrupt_files) == 0
    assert report.iv_solved_pct is not None
    assert report.iv_solved_pct >= 85.0


def test_shared_timestamp_does_not_discard_different_contracts(synthetic_dataset):
    """
    Critical requirement: prove that a timestamp shared by different option contracts
    does NOT cause one contract to be discarded.
    """
    reader = HistoricalOptionsReader(synthetic_dataset, underlying="NIFTY")
    chain = reader.get_option_chain(date(2026, 1, 15), date(2026, 1, 29), at_time="15:10")
    
    assert len(chain.chain) == 4
    strikes_and_rights = {(item.strike, item.right) for item in chain.chain}
    assert (24000.0, "CE") in strikes_and_rights
    assert (24000.0, "PE") in strikes_and_rights
    assert (24100.0, "CE") in strikes_and_rights
    assert (24100.0, "PE") in strikes_and_rights


def test_atm_selection_using_parity_forward(synthetic_dataset):
    reader = HistoricalOptionsReader(synthetic_dataset, underlying="NIFTY")
    atm = reader.get_atm_strike(date(2026, 1, 15), date(2026, 1, 29), at_time="15:10", both_legs=True)
    assert atm == 24000


def test_ce_pe_straddle_timestamp_alignment(synthetic_dataset):
    reader = HistoricalOptionsReader(synthetic_dataset, underlying="NIFTY")
    straddle = reader.get_straddle(date(2026, 1, 15), date(2026, 1, 29), strike=24000)
    assert len(straddle) == 2

    bar1 = straddle[0]
    assert bar1.straddle == 294.0
    assert bar1.ce_close == 152.0
    assert bar1.pe_close == 142.0
    assert round(bar1.net_delta, 4) == 0.04
    assert round(bar1.avg_iv, 4) == 0.14


def test_greeks_null_not_nan(synthetic_dataset):
    reader = HistoricalOptionsReader(synthetic_dataset, underlying="NIFTY")
    bars = reader.get_contract_bars(date(2026, 1, 15), date(2026, 1, 29), strike=24100, right="CE")
    assert len(bars) == 1
    bar = bars[0]
    assert bar.greeks.iv is None
    assert bar.greeks.delta == 0.40


def test_spot_points_versus_derived_candles(synthetic_dataset):
    """
    Tests Case B spot data representation:
    - get_points exposes authentic spot index points with is_point=True.
    - get_candles returns candles explicitly tagged with is_derived=True.
    """
    reader = HistoricalSpotReader(synthetic_dataset, underlying="NIFTY")
    points = reader.get_points(start_date="2026-01-15", end_date="2026-01-15", limit=6)
    assert len(points) == 6
    assert points[0].is_point is True
    assert points[0].spot == 24000.0

    candles = reader.get_candles(start_date="2026-01-15", end_date="2026-01-15", timeframe="1m")
    assert len(candles) == 6
    assert candles[0].is_derived is True
    assert candles[0].open == candles[0].close == 24000.0


def test_date_window_validation(synthetic_dataset):
    """
    Tests that requesting a date window exceeding 180 days returns HTTP 400 Bad Request.
    """
    historical_dataset_service.set_root_override(synthetic_dataset)
    token = create_access_token({"sub": "test_user_id"})
    headers = {"Authorization": f"Bearer {token}"}

    # Window > 180 days
    resp = client.get("/api/v1/market-data/spot?start_date=2026-01-01&end_date=2026-08-30", headers=headers)
    assert resp.status_code == 400
    assert "exceeds the maximum allowed window" in resp.json()["detail"]

    # start_date > end_date
    resp_inv = client.get("/api/v1/market-data/spot?start_date=2026-02-01&end_date=2026-01-01", headers=headers)
    assert resp_inv.status_code == 400
    assert "cannot be after" in resp_inv.json()["detail"]

    historical_dataset_service.set_root_override(None)


def test_pagination_and_deterministic_ordering(synthetic_dataset):
    """
    Verifies that pagination (limit and offset) partitions results deterministically
    without skipping or duplicating records.
    """
    reader = HistoricalSpotReader(synthetic_dataset, underlying="NIFTY")
    p1 = reader.get_points(start_date="2026-01-15", end_date="2026-01-15", limit=2, offset=0)
    p2 = reader.get_points(start_date="2026-01-15", end_date="2026-01-15", limit=2, offset=2)
    p3 = reader.get_points(start_date="2026-01-15", end_date="2026-01-15", limit=2, offset=4)

    assert len(p1) == 2
    assert len(p2) == 2
    assert len(p3) == 2

    # Check timestamps are strictly disjoint and ordered
    ts_p1 = [p.timestamp for p in p1]
    ts_p2 = [p.timestamp for p in p2]
    ts_p3 = [p.timestamp for p in p3]

    assert set(ts_p1).isdisjoint(set(ts_p2))
    assert set(ts_p2).isdisjoint(set(ts_p3))
    assert ts_p1[-1] < ts_p2[0]
    assert ts_p2[-1] < ts_p3[0]


def test_validation_nan_greeks_rejected():
    """
    Proves that a dataset containing NaN in Greeks fails the validation check.
    """
    tmp = tempfile.mkdtemp(prefix="nan_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        opt_dir = os.path.join(tmp, "options", "underlying=NIFTY", "year=2026", "month=01")
        os.makedirs(opt_dir, exist_ok=True)
        tbl = pa.Table.from_arrays(
            [
                pa.array([date(2026, 1, 15)], type=pa.date32()),
                pa.array([datetime(2026, 1, 15, 9, 15, tzinfo=ist)], type=pa.timestamp("us", tz="Asia/Kolkata")),
                pa.array(["NIFTY26JAN24000CE"], type=pa.string()),
                pa.array([date(2026, 1, 29)], type=pa.date32()),
                pa.array([24000], type=pa.int32()),
                pa.array(["CE"], type=pa.string()),
                pa.array([100.0], type=pa.float32()),
                pa.array([105.0], type=pa.float32()),
                pa.array([95.0], type=pa.float32()),
                pa.array([102.0], type=pa.float32()),
                pa.array([100], type=pa.int32()),
                pa.array([1000], type=pa.int32()),
                pa.array([24000.0], type=pa.float32()),
                pa.array([24020.0], type=pa.float32()),
                pa.array([0.03], type=pa.float32()),
                pa.array([14], type=pa.int16()),
                pa.array([float("nan")], type=pa.float32()),  # Intentional NaN!
                pa.array([0.50], type=pa.float32()),
                pa.array([0.001], type=pa.float32()),
                pa.array([10.0], type=pa.float32()),
                pa.array([-7.0], type=pa.float32()),
                pa.array([24022.0], type=pa.float32()),
            ],
            names=[
                "date", "ts", "symbol", "expiry", "strike", "right",
                "open", "high", "low", "close", "volume", "oi",
                "spot", "forward", "tte", "dte", "iv", "delta", "gamma", "vega", "theta", "fut_price"
            ]
        )
        pq.write_table(tbl, os.path.join(opt_dir, "part.parquet"))

        val = DatasetValidator(tmp)
        report = val.validate_underlying("NIFTY")
        nan_check = [c for c in report.checks if c.name == "no_nans_in_greeks"][0]
        assert nan_check.passed is False
        assert report.overall_status == "invalid"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_validation_missing_futures_marked_skipped():
    """
    Proves that when futures price observations are missing, futures_basis_sanity
    is reported in checks_skipped rather than failing silently or causing false error.
    """
    tmp = tempfile.mkdtemp(prefix="no_fut_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        opt_dir = os.path.join(tmp, "options", "underlying=NIFTY", "year=2026", "month=01")
        os.makedirs(opt_dir, exist_ok=True)
        tbl = pa.Table.from_arrays(
            [
                pa.array([date(2026, 1, 15)], type=pa.date32()),
                pa.array([datetime(2026, 1, 15, 9, 15, tzinfo=ist)], type=pa.timestamp("us", tz="Asia/Kolkata")),
                pa.array(["NIFTY26JAN24000CE"], type=pa.string()),
                pa.array([date(2026, 1, 29)], type=pa.date32()),
                pa.array([24000], type=pa.int32()),
                pa.array(["CE"], type=pa.string()),
                pa.array([100.0], type=pa.float32()),
                pa.array([105.0], type=pa.float32()),
                pa.array([95.0], type=pa.float32()),
                pa.array([102.0], type=pa.float32()),
                pa.array([100], type=pa.int32()),
                pa.array([1000], type=pa.int32()),
                pa.array([24000.0], type=pa.float32()),
                pa.array([24020.0], type=pa.float32()),
                pa.array([0.03], type=pa.float32()),
                pa.array([14], type=pa.int16()),
                pa.array([0.14], type=pa.float32()),
                pa.array([0.50], type=pa.float32()),
                pa.array([0.001], type=pa.float32()),
                pa.array([10.0], type=pa.float32()),
                pa.array([-7.0], type=pa.float32()),
                pa.array([None], type=pa.float32()),  # No futures price
            ],
            names=[
                "date", "ts", "symbol", "expiry", "strike", "right",
                "open", "high", "low", "close", "volume", "oi",
                "spot", "forward", "tte", "dte", "iv", "delta", "gamma", "vega", "theta", "fut_price"
            ]
        )
        pq.write_table(tbl, os.path.join(opt_dir, "part.parquet"))

        val = DatasetValidator(tmp)
        report = val.validate_underlying("NIFTY")
        skipped_names = [s.name for s in report.checks_skipped]
        assert "futures_basis_sanity" in skipped_names
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_authenticated_api_endpoints_with_dataset(synthetic_dataset):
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

    # 3. Spot points (authentic Case B)
    resp_pts = client.get("/api/v1/market-data/spot/points?underlying=NIFTY&limit=6", headers=headers)
    assert resp_pts.status_code == 200
    assert len(resp_pts.json()) == 6
    assert resp_pts.json()[0]["is_point"] is True

    # 4. Spot candles (with derived tag)
    resp_spot = client.get("/api/v1/market-data/spot?underlying=NIFTY&timeframe=1m", headers=headers)
    assert resp_spot.status_code == 200
    assert len(resp_spot.json()) == 6
    assert resp_spot.json()[0]["is_derived"] is True

    # 5. Futures
    resp_fut = client.get("/api/v1/market-data/futures?underlying=NIFTY", headers=headers)
    assert resp_fut.status_code == 200
    assert len(resp_fut.json()) == 2

    # 6. Options expiries
    resp_exp = client.get("/api/v1/market-data/options/expiries?underlying=NIFTY", headers=headers)
    assert resp_exp.status_code == 200
    assert "2026-01-29" in resp_exp.json()

    # 7. Option chain
    resp_chain = client.get(
        "/api/v1/market-data/options/chain?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&at_time=15:10",
        headers=headers
    )
    assert resp_chain.status_code == 200
    assert resp_chain.json()["atm_strike"] == 24000
    assert len(resp_chain.json()["chain"]) == 4

    # 8. Straddle
    resp_straddle = client.get(
        "/api/v1/market-data/options/straddle?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=24000",
        headers=headers
    )
    assert resp_straddle.status_code == 200
    assert len(resp_straddle.json()) == 2
    assert resp_straddle.json()[0]["straddle"] == 294.0

    # 9. Strikes
    resp_strikes = client.get(
        "/api/v1/market-data/options/strikes?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29",
        headers=headers
    )
    assert resp_strikes.status_code == 200
    assert 24000.0 in resp_strikes.json()

    # 10. Single Contract
    resp_contract = client.get(
        "/api/v1/market-data/options/contract?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=24000&right=CE",
        headers=headers
    )
    assert resp_contract.status_code == 200
    assert len(resp_contract.json()) == 2

    # 11. Expiry Depth
    resp_depth = client.get(
        "/api/v1/market-data/options/expiry-depth?underlying=NIFTY&date=2026-01-15",
        headers=headers
    )
    assert resp_depth.status_code == 200
    assert len(resp_depth.json()) >= 1
    assert resp_depth.json()[0]["strikes"] == 2

    # 12. Datasets summary list
    resp_datasets = client.get("/api/v1/market-data/datasets", headers=headers)
    assert resp_datasets.status_code == 200
    assert len(resp_datasets.json()) >= 1
    assert resp_datasets.json()[0]["underlying"] == "NIFTY"

    # 13. Validate endpoint
    resp_val = client.get("/api/v1/market-data/validate?underlying=NIFTY", headers=headers)
    assert resp_val.status_code == 200
    assert resp_val.json()["all_passed"] is True
    assert resp_val.json()["overall_status"] == "partial"

    historical_dataset_service.set_root_override(None)


def test_validation_missing_manifest():
    tmp = tempfile.mkdtemp(prefix="no_manifest_")
    try:
        val = DatasetValidator(tmp)
        report = val.validate_underlying("NIFTY")
        assert report.all_passed is False
        assert report.overall_status == "invalid"
        struct_check = [c for c in report.checks if c.name == "manifest_structure"][0]
        assert struct_check.passed is False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_validation_incorrect_checksum_and_size():
    tmp = tempfile.mkdtemp(prefix="corrupt_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        opt_dir = os.path.join(tmp, "options", "underlying=NIFTY", "year=2026", "month=01")
        os.makedirs(opt_dir, exist_ok=True)
        part_path = os.path.join(opt_dir, "part.parquet")

        tbl = pa.Table.from_arrays(
            [
                pa.array([date(2026, 1, 15)], type=pa.date32()),
                pa.array([datetime(2026, 1, 15, 9, 15, tzinfo=ist)], type=pa.timestamp("us", tz="Asia/Kolkata")),
                pa.array(["NIFTY26JAN24000CE"], type=pa.string()),
                pa.array([date(2026, 1, 29)], type=pa.date32()),
                pa.array([24000], type=pa.int32()),
                pa.array(["CE"], type=pa.string()),
                pa.array([100.0], type=pa.float32()),
                pa.array([105.0], type=pa.float32()),
                pa.array([95.0], type=pa.float32()),
                pa.array([102.0], type=pa.float32()),
                pa.array([100], type=pa.int32()),
                pa.array([1000], type=pa.int32()),
                pa.array([24000.0], type=pa.float32()),
                pa.array([24020.0], type=pa.float32()),
                pa.array([0.03], type=pa.float32()),
                pa.array([14], type=pa.int16()),
                pa.array([0.14], type=pa.float32()),
                pa.array([0.50], type=pa.float32()),
                pa.array([0.001], type=pa.float32()),
                pa.array([10.0], type=pa.float32()),
                pa.array([-7.0], type=pa.float32()),
                pa.array([24022.0], type=pa.float32()),
            ],
            names=[
                "date", "ts", "symbol", "expiry", "strike", "right",
                "open", "high", "low", "close", "volume", "oi",
                "spot", "forward", "tte", "dte", "iv", "delta", "gamma", "vega", "theta", "fut_price"
            ]
        )
        pq.write_table(tbl, part_path)

        # Create manifest with mismatched checksum and size
        manifest_data = {
            "name": "NIFTY_CORRUPT",
            "underlyings": {"NIFTY": {"months": 1, "rows": 1, "first_date": "2026-01-15", "last_date": "2026-01-15"}},
            "partitions": [{"underlying": "NIFTY", "year": 2026, "month": 1, "path": "options/underlying=NIFTY/year=2026/month=01/part.parquet", "bytes": 999999}],
            "files": [{"path": "options/underlying=NIFTY/year=2026/month=01/part.parquet", "bytes": 999999, "sha256": "0000000000000000000000000000000000000000000000000000000000000000"}]
        }
        with open(os.path.join(tmp, "_manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest_data, f)

        val = DatasetValidator(tmp)
        report = val.validate_underlying("NIFTY", check_checksums=True)
        assert report.all_passed is False
        assert report.overall_status == "invalid"
        assert len(report.corrupt_files) == 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_validation_low_iv_coverage_rejected():
    tmp = tempfile.mkdtemp(prefix="low_iv_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        opt_dir = os.path.join(tmp, "options", "underlying=NIFTY", "year=2026", "month=01")
        os.makedirs(opt_dir, exist_ok=True)
        # 10 rows with only 1 solved IV (10% coverage, far below 85% threshold)
        n = 10
        dates = [date(2026, 1, 15)] * n
        ts_list = [datetime(2026, 1, 15, 9, 15 + i, tzinfo=ist) for i in range(n)]
        ivs = [0.14] + [None] * (n - 1)
        tbl = pa.Table.from_arrays(
            [
                pa.array(dates, type=pa.date32()),
                pa.array(ts_list, type=pa.timestamp("us", tz="Asia/Kolkata")),
                pa.array(["NIFTY26JAN24000CE"] * n, type=pa.string()),
                pa.array([date(2026, 1, 29)] * n, type=pa.date32()),
                pa.array([24000] * n, type=pa.int32()),
                pa.array(["CE"] * n, type=pa.string()),
                pa.array([100.0] * n, type=pa.float32()),
                pa.array([105.0] * n, type=pa.float32()),
                pa.array([95.0] * n, type=pa.float32()),
                pa.array([102.0] * n, type=pa.float32()),
                pa.array([100] * n, type=pa.int32()),
                pa.array([1000] * n, type=pa.int32()),
                pa.array([24000.0] * n, type=pa.float32()),
                pa.array([24020.0] * n, type=pa.float32()),
                pa.array([0.03] * n, type=pa.float32()),
                pa.array([14] * n, type=pa.int16()),
                pa.array(ivs, type=pa.float32()),
                pa.array([0.50] * n, type=pa.float32()),
                pa.array([0.001] * n, type=pa.float32()),
                pa.array([10.0] * n, type=pa.float32()),
                pa.array([-7.0] * n, type=pa.float32()),
                pa.array([24022.0] * n, type=pa.float32()),
            ],
            names=[
                "date", "ts", "symbol", "expiry", "strike", "right",
                "open", "high", "low", "close", "volume", "oi",
                "spot", "forward", "tte", "dte", "iv", "delta", "gamma", "vega", "theta", "fut_price"
            ]
        )
        pq.write_table(tbl, os.path.join(opt_dir, "part.parquet"))

        val = DatasetValidator(tmp)
        report = val.validate_underlying("NIFTY")
        iv_check = [c for c in report.checks if c.name == "iv_solver_coverage"][0]
        assert iv_check.passed is False
        assert report.overall_status == "invalid"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_parquet_data_reader_and_replay_integration(synthetic_dataset):
    historical_dataset_service.set_root_override(synthetic_dataset)

    candles = ParquetDataReader.load_candles("NIFTY", timeframe="1m")
    assert len(candles) == 6
    assert candles[0].open == 24000.0

    session = ReplaySession("test_replay_session", owner_id="user_123")
    session.load_dataset("NIFTY", timeframe="1m")
    assert len(session.candles) == 6
    assert session.current_symbol == "NIFTY"

    historical_dataset_service.set_root_override(None)


@pytest.fixture(scope="module")
def multi_year_synthetic_dataset():
    """
    Creates a multi-year parent directory containing 3 child dataset roots:
    - NIFTY_1MIN_2024 (2024-12 data)
    - NIFTY_1MIN_2025 (2025-01 and 2025-12 data)
    - NIFTY_1MIN_2026 (2026-01 data)
    """
    parent = tempfile.mkdtemp(prefix="multi_year_dataset_")
    ist = ZoneInfo("Asia/Kolkata")

    def _create_child_root(dirname, year, months_dates):
        child_dir = os.path.join(parent, dirname)
        os.makedirs(child_dir, exist_ok=True)

        # 1. Manifest
        partitions_info = []
        for m, d_list in months_dates:
            partitions_info.append({
                "underlying": "NIFTY",
                "year": year,
                "month": m,
                "path": f"options/underlying=NIFTY/year={year}/month={m:02d}/part.parquet",
                "rows": len(d_list) * 2,
                "first_date": d_list[0].isoformat(),
                "last_date": d_list[-1].isoformat()
            })

        all_dates = [d for _, d_list in months_dates for d in d_list]
        m_data = {
            "name": f"NIFTY_{year}",
            "underlyings": {
                "NIFTY": {
                    "months": len(months_dates),
                    "rows": len(all_dates) * 2,
                    "first_date": all_dates[0].isoformat(),
                    "last_date": all_dates[-1].isoformat()
                }
            },
            "partitions": partitions_info,
            "files": []
        }
        with open(os.path.join(child_dir, "_manifest.json"), "w", encoding="utf-8") as f:
            json.dump(m_data, f)

        # 2. Spot
        spot_dir = os.path.join(child_dir, "spot", "underlying=NIFTY")
        os.makedirs(spot_dir, exist_ok=True)
        spot_ts = [datetime(d.year, d.month, d.day, 9, 15, tzinfo=ist) for d in all_dates]
        spot_prices = [20000.0 + (year - 2020) * 1000.0 + idx * 10.0 for idx, _ in enumerate(all_dates)]
        spot_tbl = pa.Table.from_arrays(
            [pa.array(spot_ts, type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array(spot_prices, type=pa.float32())],
            names=["ts", "spot"]
        )
        pq.write_table(spot_tbl, os.path.join(spot_dir, "spot_1min.parquet"))

        # 3. Futures
        fut_dir = os.path.join(child_dir, "futures", "underlying=NIFTY")
        os.makedirs(fut_dir, exist_ok=True)
        fut_ts = spot_ts
        fut_exp = [date(year, 12, 31)] * len(fut_ts)
        fut_tbl = pa.Table.from_arrays(
            [
                pa.array(fut_ts, type=pa.timestamp("us", tz="Asia/Kolkata")),
                pa.array([f"NIFTY{year % 100}FUT"] * len(fut_ts), type=pa.string()),
                pa.array(fut_exp, type=pa.date32()),
                pa.array(spot_prices, type=pa.float32()),
                pa.array([p + 5.0 for p in spot_prices], type=pa.float32()),
                pa.array([p - 5.0 for p in spot_prices], type=pa.float32()),
                pa.array([p + 2.0 for p in spot_prices], type=pa.float32()),
                pa.array([1000] * len(fut_ts), type=pa.int32()),
                pa.array([5000] * len(fut_ts), type=pa.int32()),
            ],
            names=["ts", "symbol", "expiry", "open", "high", "low", "close", "volume", "oi"]
        )
        pq.write_table(fut_tbl, os.path.join(fut_dir, f"futures_1min_{year}.parquet"))

        # 4. Options
        for m, d_list in months_dates:
            opt_month_dir = os.path.join(child_dir, "options", "underlying=NIFTY", f"year={year}", f"month={m:02d}")
            os.makedirs(opt_month_dir, exist_ok=True)

            dates_col, ts_col, sym_col, exp_col, strikes_col, rights_col = [], [], [], [], [], []
            open_col, high_col, low_col, close_col, vol_col, oi_col = [], [], [], [], [], []
            spot_col, fwd_col, tte_col, dte_col, iv_col, delta_col = [], [], [], [], [], []
            gamma_col, vega_col, theta_col, fut_col = [], [], [], []

            for d in d_list:
                dt_ts = datetime(d.year, d.month, d.day, 15, 10, tzinfo=ist)
                for right in ["CE", "PE"]:
                    strike = 24000
                    exp = date(year, m, 28)
                    dates_col.append(d)
                    ts_col.append(dt_ts)
                    sym_col.append(f"NIFTY{year % 100}{right}")
                    exp_col.append(exp)
                    strikes_col.append(strike)
                    rights_col.append(right)
                    open_col.append(150.0)
                    high_col.append(155.0)
                    low_col.append(145.0)
                    close_col.append(150.0)
                    vol_col.append(100)
                    oi_col.append(1000)
                    spot_col.append(24000.0)
                    fwd_col.append(24002.0)
                    tte_col.append(0.05)
                    dte_col.append(10)
                    iv_col.append(0.15)
                    delta_col.append(0.50 if right == "CE" else -0.50)
                    gamma_col.append(0.001)
                    vega_col.append(10.0)
                    theta_col.append(-8.0)
                    fut_col.append(24002.0)

            tbl = pa.Table.from_arrays(
                [
                    pa.array(dates_col, type=pa.date32()),
                    pa.array(ts_col, type=pa.timestamp("us", tz="Asia/Kolkata")),
                    pa.array(sym_col, type=pa.string()),
                    pa.array(exp_col, type=pa.date32()),
                    pa.array(strikes_col, type=pa.int32()),
                    pa.array(rights_col, type=pa.string()),
                    pa.array(open_col, type=pa.float32()),
                    pa.array(high_col, type=pa.float32()),
                    pa.array(low_col, type=pa.float32()),
                    pa.array(close_col, type=pa.float32()),
                    pa.array(vol_col, type=pa.int32()),
                    pa.array(oi_col, type=pa.int32()),
                    pa.array(spot_col, type=pa.float32()),
                    pa.array(fwd_col, type=pa.float32()),
                    pa.array(tte_col, type=pa.float32()),
                    pa.array(dte_col, type=pa.int16()),
                    pa.array(iv_col, type=pa.float32()),
                    pa.array(delta_col, type=pa.float32()),
                    pa.array(gamma_col, type=pa.float32()),
                    pa.array(vega_col, type=pa.float32()),
                    pa.array(theta_col, type=pa.float32()),
                    pa.array(fut_col, type=pa.float32()),
                ],
                names=[
                    "date", "ts", "symbol", "expiry", "strike", "right",
                    "open", "high", "low", "close", "volume", "oi",
                    "spot", "forward", "tte", "dte", "iv", "delta", "gamma", "vega", "theta", "fut_price"
                ]
            )
            pq.write_table(tbl, os.path.join(opt_month_dir, "part.parquet"))

    _create_child_root("NIFTY_1MIN_2024", 2024, [(12, [date(2024, 12, 30), date(2024, 12, 31)])])
    _create_child_root("NIFTY_1MIN_2025", 2025, [
        (1, [date(2025, 1, 1), date(2025, 1, 2)]),
        (12, [date(2025, 12, 30), date(2025, 12, 31)])
    ])
    _create_child_root("NIFTY_1MIN_2026", 2026, [(1, [date(2026, 1, 1), date(2026, 1, 2)])])

    yield parent
    shutil.rmtree(parent, ignore_errors=True)


def test_multi_year_discovery_and_summary(multi_year_synthetic_dataset):
    disc = DatasetDiscovery(multi_year_synthetic_dataset)
    assert disc.is_multi_root is True
    assert len(disc.discovered_roots) == 3

    underlyings = disc.discover_underlyings()
    assert underlyings == ["NIFTY"]

    summary = disc.get_summary("NIFTY")
    assert summary.discovered_roots_count == 3
    assert len(summary.child_roots) == 3
    assert summary.months_here == 4  # 2024-12, 2025-01, 2025-12, 2026-01
    assert summary.has_spot is True
    assert summary.has_futures is True
    assert summary.has_options is True
    assert summary.first_date == "2024-12-30"
    assert summary.last_date == "2026-01-02"


def test_multi_year_single_year_routing(multi_year_synthetic_dataset):
    disc = DatasetDiscovery(multi_year_synthetic_dataset)
    r24 = disc.get_root_for_year("NIFTY", 2024)
    r25 = disc.get_root_for_year("NIFTY", 2025)
    r26 = disc.get_root_for_year("NIFTY", 2026)

    assert r24 is not None and "2024" in r24.name
    assert r25 is not None and "2025" in r25.name
    assert r26 is not None and "2026" in r26.name


def test_multi_year_cross_year_spot_and_futures(multi_year_synthetic_dataset):
    historical_dataset_service.set_root_override(multi_year_synthetic_dataset)

    # Spot query spanning 2024-12-30 to 2025-01-02
    points = historical_dataset_service.get_spot_points(
        underlying="NIFTY",
        start_date="2024-12-30",
        end_date="2025-01-02"
    )
    assert len(points) == 4  # 2 in 2024, 2 in 2025
    timestamps = [p.timestamp[:10] for p in points]
    assert timestamps == ["2024-12-30", "2024-12-31", "2025-01-01", "2025-01-02"]

    # Futures bars across all years
    expiries = historical_dataset_service.get_futures_reader("NIFTY").get_expiries()
    assert len(expiries) == 3  # 2024-12-31, 2025-12-31, 2026-12-31

    # Futures bars across 2024-12-30 to 2025-01-02 (within MAX_DATE_WINDOW_DAYS)
    bars = historical_dataset_service.get_futures_bars(
        underlying="NIFTY",
        start_date="2024-12-30",
        end_date="2025-01-02"
    )
    assert len(bars) == 4  # 2 from 2024, 2 from 2025

    # Reader directly without date window constraint
    all_bars = historical_dataset_service.get_futures_reader("NIFTY").load_futures(
        start_date="2024-12-30",
        end_date="2026-01-02",
        limit=None
    )
    assert len(all_bars) == 8  # 2 + 4 + 2

    historical_dataset_service.set_root_override(None)


def test_multi_year_cross_year_contract_bars(multi_year_synthetic_dataset):
    historical_dataset_service.set_root_override(multi_year_synthetic_dataset)

    # Cross-year query across 2024-12-30 to 2025-01-02 for strike 24000 CE
    bars = historical_dataset_service.get_option_contract_range(
        underlying="NIFTY",
        expiry="2024-12-28",
        strike=24000.0,
        right="CE",
        start_date="2024-12-30",
        end_date="2024-12-31"
    )
    assert len(bars) == 2
    assert bars[0].date == "2024-12-30"
    assert bars[1].date == "2024-12-31"

    # Single date query in 2026
    bars_26 = historical_dataset_service.get_option_contract(
        underlying="NIFTY",
        query_date="2026-01-01",
        expiry="2026-01-28",
        strike=24000.0,
        right="CE"
    )
    assert len(bars_26) == 1
    assert bars_26[0].date == "2026-01-01"

    historical_dataset_service.set_root_override(None)


def test_multi_year_streaming_iterators(multi_year_synthetic_dataset):
    historical_dataset_service.set_root_override(multi_year_synthetic_dataset)

    # Spot streaming iterator (8 total points across the 3 roots)
    batches = list(historical_dataset_service.iter_spot_points(
        underlying="NIFTY",
        start_date="2024-12-30",
        end_date="2026-01-02",
        batch_size=2
    ))
    assert len(batches) == 4  # 8 total points divided into batches of 2
    assert sum(len(b) for b in batches) == 8

    # Candles streaming iterator
    candle_batches = list(historical_dataset_service.iter_spot_candles(
        underlying="NIFTY",
        start_date="2024-12-30",
        end_date="2026-01-02",
        timeframe="1m",
        batch_size=4
    ))
    assert len(candle_batches) == 2
    assert sum(len(b) for b in candle_batches) == 8

    historical_dataset_service.set_root_override(None)


def test_multi_year_validation_independent_child_reports(multi_year_synthetic_dataset):
    validator = DatasetValidator(multi_year_synthetic_dataset)
    report = validator.validate_underlying("NIFTY")

    assert report.all_passed is True
    assert report.discovered_roots_count == 3
    assert len(report.child_reports) == 3
    assert all(cr.all_passed for cr in report.child_reports)
    assert all(cr.overall_status == "valid" for cr in report.child_reports)


def test_multi_year_partition_conflict_detection(multi_year_synthetic_dataset):
    disc = DatasetDiscovery(multi_year_synthetic_dataset)
    conflicts = disc.detect_conflicts("NIFTY")
    assert len(conflicts) == 0


def test_single_root_backward_compatibility(multi_year_synthetic_dataset):
    child_2026 = os.path.join(multi_year_synthetic_dataset, "NIFTY_1MIN_2026")
    disc = DatasetDiscovery(child_2026)

    assert disc.is_multi_root is False
    assert len(disc.discovered_roots) == 1
    assert disc.discovered_roots[0].name == "NIFTY_1MIN_2026"

    validator = DatasetValidator(child_2026)
    report = validator.validate_underlying("NIFTY")
    assert report.all_passed is True
    assert report.discovered_roots_count == 1


def test_spot_duplicate_identical_and_conflicting():
    tmp = tempfile.mkdtemp(prefix="spot_dup_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        spot_dir = os.path.join(tmp, "spot", "underlying=NIFTY")
        os.makedirs(spot_dir, exist_ok=True)

        # 1. Identical duplicates
        dt = datetime(2026, 1, 15, 9, 15, tzinfo=ist)
        tbl_identical = pa.Table.from_arrays(
            [pa.array([dt, dt], type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array([24000.0, 24000.0], type=pa.float32())],
            names=["ts", "spot"]
        )
        pq.write_table(tbl_identical, os.path.join(spot_dir, "spot_1min.parquet"))

        reader = HistoricalSpotReader(tmp, "NIFTY")
        df = reader.load_df()
        assert len(df) == 1
        assert float(df["spot"][0]) == 24000.0

        # 2. Conflicting prices at the same timestamp
        tbl_conflict = pa.Table.from_arrays(
            [pa.array([dt, dt], type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array([24000.0, 24500.0], type=pa.float32())],
            names=["ts", "spot"]
        )
        pq.write_table(tbl_conflict, os.path.join(spot_dir, "spot_1min.parquet"))
        from backend.app.market_data.historical_dataset.spot_reader import SpotDataConflictError
        with pytest.raises(SpotDataConflictError):
            reader.load_df()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_futures_distinct_files_sharing_basename():
    tmp = tempfile.mkdtemp(prefix="fut_dup_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        root_a = os.path.join(tmp, "root_a")
        root_b = os.path.join(tmp, "root_b")
        os.makedirs(os.path.join(root_a, "futures", "underlying=NIFTY"), exist_ok=True)
        os.makedirs(os.path.join(root_b, "futures", "underlying=NIFTY"), exist_ok=True)

        # Two distinct files with identical filename "futures_1min_2024.parquet" in different roots
        dt_a = datetime(2024, 1, 15, 9, 15, tzinfo=ist)
        dt_b = datetime(2024, 1, 16, 9, 15, tzinfo=ist)
        exp = date(2024, 1, 25)

        def make_fut_tbl(dt_val):
            return pa.Table.from_arrays(
                [
                    pa.array([dt_val], type=pa.timestamp("us", tz="Asia/Kolkata")),
                    pa.array(["NIFTY24JANFUT"], type=pa.string()),
                    pa.array([exp], type=pa.date32()),
                    pa.array([24000.0], type=pa.float32()),
                    pa.array([24010.0], type=pa.float32()),
                    pa.array([23990.0], type=pa.float32()),
                    pa.array([24005.0], type=pa.float32()),
                    pa.array([100], type=pa.int32()),
                    pa.array([1000], type=pa.int32()),
                ],
                names=["ts", "symbol", "expiry", "open", "high", "low", "close", "volume", "oi"]
            )

        pq.write_table(make_fut_tbl(dt_a), os.path.join(root_a, "futures", "underlying=NIFTY", "futures_1min_2024.parquet"))
        pq.write_table(make_fut_tbl(dt_b), os.path.join(root_b, "futures", "underlying=NIFTY", "futures_1min_2024.parquet"))

        disc = DatasetDiscovery(tmp)
        reader = HistoricalFuturesReader(disc, "NIFTY")
        bars = reader.load_futures(limit=None)
        # Both distinct files must be loaded, giving 2 bars
        assert len(bars) == 2
        timestamps = [b.timestamp[:10] for b in bars]
        assert "2024-01-15" in timestamps
        assert "2024-01-16" in timestamps
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_missing_options_category_with_valid_spot():
    tmp = tempfile.mkdtemp(prefix="spot_only_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        spot_dir = os.path.join(tmp, "spot", "underlying=NIFTY")
        os.makedirs(spot_dir, exist_ok=True)
        spot_file = os.path.join(spot_dir, "spot_1min.parquet")
        spot_tbl = pa.Table.from_arrays(
            [pa.array([datetime(2026, 1, 15, 9, 15, tzinfo=ist)], type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array([24000.0], type=pa.float32())],
            names=["ts", "spot"]
        )
        pq.write_table(spot_tbl, spot_file)

        m = {
            "name": "SPOT_ONLY",
            "underlyings": {"NIFTY": {"months": 0}},
            "partitions": [],
            "files": [
                {"path": "spot/underlying=NIFTY/spot_1min.parquet", "bytes": os.path.getsize(spot_file)}
            ]
        }
        with open(os.path.join(tmp, "_manifest.json"), "w") as f:
            json.dump(m, f)

        val = DatasetValidator(tmp)
        report = val.validate_underlying("NIFTY")
        # Spot is present, options is not expected/present -> passes with options skipped
        assert report.all_passed is True
        assert report.overall_status == "valid"
        assert any(s.name == "options_files_present" for s in report.checks_skipped)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_missing_partition_reported_across_child_roots():
    tmp = tempfile.mkdtemp(prefix="missing_part_test_")
    try:
        root_a = os.path.join(tmp, "root_a")
        root_b = os.path.join(tmp, "root_b")
        os.makedirs(root_a, exist_ok=True)
        os.makedirs(root_b, exist_ok=True)

        # Root A manifest expects (2024, 1) and (2024, 2), but (2024, 2) is missing from Root A
        m_a = {
            "name": "ROOT_A",
            "underlyings": {"NIFTY": {"months": 2}},
            "partitions": [
                {"underlying": "NIFTY", "year": 2024, "month": 1, "path": "options/underlying=NIFTY/year=2024/month=01/part.parquet"},
                {"underlying": "NIFTY", "year": 2024, "month": 2, "path": "options/underlying=NIFTY/year=2024/month=02/part.parquet"},
            ]
        }
        with open(os.path.join(root_a, "_manifest.json"), "w") as f:
            json.dump(m_a, f)
        # Create only month 1 in Root A
        os.makedirs(os.path.join(root_a, "options", "underlying=NIFTY", "year=2024", "month=01"), exist_ok=True)
        with open(os.path.join(root_a, "options", "underlying=NIFTY", "year=2024", "month=01", "part.parquet"), "wb") as f:
            f.write(b"PAR1")

        # Root B has (2025, 1)
        m_b = {
            "name": "ROOT_B",
            "underlyings": {"NIFTY": {"months": 1}},
            "partitions": [
                {"underlying": "NIFTY", "year": 2025, "month": 1, "path": "options/underlying=NIFTY/year=2025/month=01/part.parquet"}
            ]
        }
        with open(os.path.join(root_b, "_manifest.json"), "w") as f:
            json.dump(m_b, f)
        os.makedirs(os.path.join(root_b, "options", "underlying=NIFTY", "year=2025", "month=01"), exist_ok=True)
        with open(os.path.join(root_b, "options", "underlying=NIFTY", "year=2025", "month=01", "part.parquet"), "wb") as f:
            f.write(b"PAR1")

        disc = DatasetDiscovery(tmp)
        missing = disc.get_missing_partitions("NIFTY")
        assert (2024, 2) in missing
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_conflicting_partitions_detected_and_raised():
    tmp = tempfile.mkdtemp(prefix="conflict_test_")
    try:
        root_a = os.path.join(tmp, "root_a")
        root_b = os.path.join(tmp, "root_b")
        os.makedirs(os.path.join(root_a, "options", "underlying=NIFTY", "year=2024", "month=01"), exist_ok=True)
        os.makedirs(os.path.join(root_b, "options", "underlying=NIFTY", "year=2024", "month=01"), exist_ok=True)

        with open(os.path.join(root_a, "options", "underlying=NIFTY", "year=2024", "month=01", "part.parquet"), "wb") as f:
            f.write(b"PAR1")
        with open(os.path.join(root_b, "options", "underlying=NIFTY", "year=2024", "month=01", "part.parquet"), "wb") as f:
            f.write(b"PAR1")

        disc = DatasetDiscovery(tmp)
        conflicts = disc.detect_conflicts("NIFTY")
        assert len(conflicts) == 1
        assert "(2024, 01)" in conflicts[0]

        from backend.app.market_data.historical_dataset.discovery import DatasetConflictError
        with pytest.raises(DatasetConflictError):
            disc.get_root_for_year("NIFTY", 2024, month=1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_manifest_path_traversal_rejection():
    tmp = tempfile.mkdtemp(prefix="traversal_test_")
    try:
        m = {
            "name": "EVIL",
            "underlyings": {"NIFTY": {"months": 1}},
            "partitions": [
                {"underlying": "NIFTY", "year": 2024, "month": 1, "path": "../../../etc/passwd"}
            ],
            "files": [
                {"path": "../../../etc/passwd", "bytes": 100}
            ]
        }
        with open(os.path.join(tmp, "_manifest.json"), "w") as f:
            json.dump(m, f)

        val = ManifestManager(tmp)
        is_valid, errors = val.validate_structure()
        assert is_valid is False
        assert any("unsafe or escaping" in err for err in errors)

        res = val.verify_file("../../../etc/passwd")
        assert res["status"] == "path_traversal"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_unauthenticated_access_to_licensed_data_rejected(synthetic_dataset):
    historical_dataset_service.set_root_override(synthetic_dataset)

    # Calling unauthenticated /market/candles for NIFTY must return 401
    resp = client.get("/api/v1/market/candles?symbol=NIFTY")
    assert resp.status_code == 401
    assert "Authentication required" in resp.json()["detail"]

    # Calling unauthenticated /market/quotes for NIFTY does not return licensed quotes
    resp_quotes = client.get("/api/v1/market/quotes?symbols=NIFTY")
    assert resp_quotes.status_code == 200
    assert len(resp_quotes.json()) == 0

    historical_dataset_service.set_root_override(None)


def test_backtest_internal_research_queries_exceeding_180_days(multi_year_synthetic_dataset):
    historical_dataset_service.set_root_override(multi_year_synthetic_dataset)

    # ParquetDataReader internal research query for backtesting spans 2024-12-30 to 2026-01-02 (368 days)
    # Must NOT fail with 180-day window restriction and must NOT be capped at 5000
    candles = ParquetDataReader.load_candles(
        symbol="NIFTY",
        start_date="2024-12-30",
        end_date="2026-01-02",
        timeframe="1m",
        limit=None
    )
    assert len(candles) == 8  # All 8 candles returned across years
    assert candles[0].timestamp.startswith("2024-12-30")
    assert candles[-1].timestamp.startswith("2026-01-02")

    historical_dataset_service.set_root_override(None)


def test_api_rest_date_window_still_enforced_180_days(synthetic_dataset):
    historical_dataset_service.set_root_override(synthetic_dataset)
    # Public REST endpoint still protects server with 180-day bound
    token = create_access_token({"sub": "test_user_id"})
    headers = {"Authorization": f"Bearer {token}"}
    resp = client.get("/api/v1/market-data/spot?underlying=NIFTY&start_date=2024-01-01&end_date=2025-01-01", headers=headers)
    assert resp.status_code == 400
    assert "exceeds the maximum allowed window of 180 days" in resp.json()["detail"]
    historical_dataset_service.set_root_override(None)


def test_api_malformed_inputs_rejected(synthetic_dataset):
    historical_dataset_service.set_root_override(synthetic_dataset)
    token = create_access_token({"sub": "test_user_id"})
    headers = {"Authorization": f"Bearer {token}"}

    # Invalid strike
    r1 = client.get("/api/v1/market-data/options/contract?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=-500&right=CE", headers=headers)
    assert r1.status_code in (400, 422)

    # Invalid right
    r2 = client.get("/api/v1/market-data/options/contract?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&strike=24000&right=INVALID", headers=headers)
    assert r2.status_code in (400, 422)

    # Invalid at_time
    r3 = client.get("/api/v1/market-data/options/chain?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&at_time=99:99", headers=headers)
    assert r3.status_code in (400, 422)

    historical_dataset_service.set_root_override(None)


def test_privacy_absolute_filesystem_path_not_exposed(multi_year_synthetic_dataset):
    historical_dataset_service.set_root_override(multi_year_synthetic_dataset)
    token = create_access_token({"sub": "test_user_id"})
    headers = {"Authorization": f"Bearer {token}"}

    resp = client.get("/api/v1/market-data/availability", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    underlyings = data["underlyings"]
    assert len(underlyings) > 0
    child_roots = underlyings[0]["child_roots"]
    for cr in child_roots:
        assert not cr["location"].startswith("/")
        assert not cr["location"].startswith("\\")

    historical_dataset_service.set_root_override(None)


def test_bounded_memory_iterator_is_genuinely_lazy(monkeypatch):
    """
    Verifies that calling iter_points yields the first batch without reading
    subsequent Parquet files in the multi-root dataset.
    """
    tmp = tempfile.mkdtemp(prefix="lazy_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        root_2024 = os.path.join(tmp, "nifty_2024")
        root_2025 = os.path.join(tmp, "nifty_2025")
        os.makedirs(os.path.join(root_2024, "spot", "underlying=NIFTY"), exist_ok=True)
        os.makedirs(os.path.join(root_2025, "spot", "underlying=NIFTY"), exist_ok=True)

        d1 = datetime(2024, 6, 1, 9, 15, tzinfo=ist)
        d2 = datetime(2024, 6, 1, 9, 16, tzinfo=ist)
        d3 = datetime(2025, 6, 1, 9, 15, tzinfo=ist)

        t1 = pa.Table.from_arrays([pa.array([d1, d2], type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array([20000.0, 20005.0], type=pa.float32())], names=["ts", "spot"])
        t2 = pa.Table.from_arrays([pa.array([d3], type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array([22000.0], type=pa.float32())], names=["ts", "spot"])

        f1_path = os.path.join(root_2024, "spot", "underlying=NIFTY", "spot_1min.parquet")
        f2_path = os.path.join(root_2025, "spot", "underlying=NIFTY", "spot_1min.parquet")
        pq.write_table(t1, f1_path)
        pq.write_table(t2, f2_path)

        disc = DatasetDiscovery(tmp)
        reader = HistoricalSpotReader(disc, "NIFTY")

        # Track which files are opened by ParquetFile
        opened_files = []
        original_init = pq.ParquetFile.__init__

        def tracking_init(self, source, *args, **kwargs):
            opened_files.append(str(source))
            return original_init(self, source, *args, **kwargs)

        monkeypatch.setattr(pq.ParquetFile, "__init__", tracking_init)

        iterator = reader.iter_points(batch_size=2)
        assert len(opened_files) == 0  # No files opened upon iterator creation

        first_batch = next(iterator)
        assert len(first_batch) == 2
        assert first_batch[0].spot == 20000.0
        # Only the 2024 file should have been opened to satisfy the first batch
        assert len(opened_files) == 1
        assert "nifty_2024" in opened_files[0]
        assert not any("nifty_2025" in f for f in opened_files)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_backtest_with_over_5000_candles():
    """
    Proves that internal research queries for backtesting return more than 5,000 candles
    without silent truncation.
    """
    tmp = tempfile.mkdtemp(prefix="large_spot_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        spot_dir = os.path.join(tmp, "spot", "underlying=NIFTY")
        os.makedirs(spot_dir, exist_ok=True)

        n = 6000
        start_dt = datetime(2026, 1, 1, 9, 15, tzinfo=ist)
        timestamps = [start_dt + timedelta(minutes=i) for i in range(n)]
        prices = [24000.0 + (i % 100) * 0.5 for i in range(n)]

        tbl = pa.Table.from_arrays(
            [pa.array(timestamps, type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array(prices, type=pa.float32())],
            names=["ts", "spot"]
        )
        pq.write_table(tbl, os.path.join(spot_dir, "spot_1min.parquet"))

        historical_dataset_service.set_root_override(tmp)
        candles = ParquetDataReader.load_candles("NIFTY", limit=None)
        assert len(candles) == 6000
        assert candles[0].timestamp.startswith("2026-01-01")
        assert len(candles) > 5000
        historical_dataset_service.set_root_override(None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_bounded_auxiliary_memory_in_spot_iteration():
    """1. Bounded auxiliary memory in spot iteration: verify reader streams batches without growing state."""
    tmp = tempfile.mkdtemp(prefix="spot_mem_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        spot_dir = os.path.join(tmp, "spot", "underlying=NIFTY")
        os.makedirs(spot_dir, exist_ok=True)
        n = 1500
        start_dt = datetime(2026, 1, 1, 9, 15, tzinfo=ist)
        timestamps = [start_dt + timedelta(minutes=i) for i in range(n)]
        prices = [24000.0 + (i % 50) for i in range(n)]

        tbl = pa.Table.from_arrays(
            [pa.array(timestamps, type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array(prices, type=pa.float32())],
            names=["ts", "spot"]
        )
        pq.write_table(tbl, os.path.join(spot_dir, "spot_1min.parquet"))

        reader = HistoricalSpotReader(tmp, "NIFTY")
        batches = list(reader.iter_points(batch_size=200))
        assert len(batches) == 8  # 1500 / 200 = 7 full + 1 partial
        total_pts = sum(len(b) for b in batches)
        assert total_pts == 1500
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_bounded_auxiliary_memory_in_futures_iteration():
    """2. Bounded auxiliary memory in futures iteration."""
    tmp = tempfile.mkdtemp(prefix="fut_mem_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        fut_dir = os.path.join(tmp, "futures", "underlying=NIFTY")
        os.makedirs(fut_dir, exist_ok=True)
        n = 600
        start_dt = datetime(2026, 1, 1, 9, 15, tzinfo=ist)
        exp_d = date(2026, 1, 29)
        timestamps = [start_dt + timedelta(minutes=i) for i in range(n)]
        tbl = pa.Table.from_arrays(
            [
                pa.array(timestamps, type=pa.timestamp("us", tz="Asia/Kolkata")),
                pa.array(["NIFTY26JANFUT"] * n),
                pa.array([exp_d] * n, type=pa.date32()),
                pa.array([24100.0] * n, type=pa.float32()),
                pa.array([24120.0] * n, type=pa.float32()),
                pa.array([24090.0] * n, type=pa.float32()),
                pa.array([24110.0] * n, type=pa.float32()),
                pa.array([100] * n, type=pa.int64()),
                pa.array([50000] * n, type=pa.int64()),
            ],
            names=["ts", "symbol", "expiry", "open", "high", "low", "close", "volume", "oi"]
        )
        pq.write_table(tbl, os.path.join(fut_dir, "futures_1min_2026.parquet"))

        reader = HistoricalFuturesReader(tmp, "NIFTY")
        batches = list(reader.iter_futures(batch_size=250))
        assert len(batches) == 3
        total_bars = sum(len(b) for b in batches)
        assert total_bars == 600
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_conflicting_duplicates_in_iterator_paths():
    """3. Conflicting duplicates in iterator paths raise integrity errors instead of silent skipping."""
    tmp = tempfile.mkdtemp(prefix="conflict_iter_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        spot_dir = os.path.join(tmp, "spot", "underlying=NIFTY")
        os.makedirs(spot_dir, exist_ok=True)
        dt = datetime(2026, 1, 15, 9, 15, tzinfo=ist)

        # Conflicting spot observations at identical timestamp
        tbl_spot = pa.Table.from_arrays(
            [pa.array([dt, dt], type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array([24000.0, 24500.0], type=pa.float32())],
            names=["ts", "spot"]
        )
        pq.write_table(tbl_spot, os.path.join(spot_dir, "spot_1min.parquet"))

        reader = HistoricalSpotReader(tmp, "NIFTY")
        with pytest.raises(SpotDataConflictError) as exc_info:
            list(reader.iter_points(batch_size=100))
        assert "Conflicting spot observations" in str(exc_info.value)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_same_close_different_ohlcv_oi_futures_conflict():
    """4. Same-close but different-OHLCV/OI futures records raise FuturesDataConflictError in both paths."""
    tmp = tempfile.mkdtemp(prefix="fut_diff_ohlcv_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        fut_dir = os.path.join(tmp, "futures", "underlying=NIFTY")
        os.makedirs(fut_dir, exist_ok=True)
        dt = datetime(2026, 1, 15, 9, 15, tzinfo=ist)
        exp_d = date(2026, 1, 29)

        # Same close (24110.0), but different open (24100.0 vs 24080.0)
        tbl = pa.Table.from_arrays(
            [
                pa.array([dt, dt], type=pa.timestamp("us", tz="Asia/Kolkata")),
                pa.array(["NIFTY26JANFUT", "NIFTY26JANFUT"]),
                pa.array([exp_d, exp_d], type=pa.date32()),
                pa.array([24100.0, 24080.0], type=pa.float32()),  # differing open!
                pa.array([24120.0, 24120.0], type=pa.float32()),
                pa.array([24080.0, 24080.0], type=pa.float32()),
                pa.array([24110.0, 24110.0], type=pa.float32()),  # identical close
                pa.array([100, 100], type=pa.int64()),
                pa.array([50000, 50000], type=pa.int64()),
            ],
            names=["ts", "symbol", "expiry", "open", "high", "low", "close", "volume", "oi"]
        )
        pq.write_table(tbl, os.path.join(fut_dir, "futures_1min_2026.parquet"))

        reader = HistoricalFuturesReader(tmp, "NIFTY")
        # 1. Materialized path raises FuturesDataConflictError
        with pytest.raises(FuturesDataConflictError) as exc_mat:
            reader.load_df()
        assert "open" in str(exc_mat.value)

        # 2. Iterator path raises FuturesDataConflictError
        with pytest.raises(FuturesDataConflictError) as exc_iter:
            list(reader.iter_futures(batch_size=10))
        assert "open" in str(exc_iter.value)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_higher_timeframe_iterator_streaming_no_full_materialization(monkeypatch):
    """5. Higher-timeframe iter_candles streams batches without calling get_candles or full materialization."""
    tmp = tempfile.mkdtemp(prefix="htf_iter_test_")
    ist = ZoneInfo("Asia/Kolkata")
    try:
        spot_dir = os.path.join(tmp, "spot", "underlying=NIFTY")
        os.makedirs(spot_dir, exist_ok=True)
        # 15 minutes of 1-minute data -> 3 five-minute candles
        start_dt = datetime(2026, 1, 15, 9, 15, tzinfo=ist)
        timestamps = [start_dt + timedelta(minutes=i) for i in range(15)]
        prices = [24000.0 + i for i in range(15)]

        tbl = pa.Table.from_arrays(
            [pa.array(timestamps, type=pa.timestamp("us", tz="Asia/Kolkata")), pa.array(prices, type=pa.float32())],
            names=["ts", "spot"]
        )
        pq.write_table(tbl, os.path.join(spot_dir, "spot_1min.parquet"))

        reader = HistoricalSpotReader(tmp, "NIFTY")
        # Monkeypatch get_candles to ensure it is NEVER called
        def forbid_get_candles(*args, **kwargs):
            raise AssertionError("get_candles() was called during streaming iter_candles!")
        monkeypatch.setattr(reader, "get_candles", forbid_get_candles)

        batches = list(reader.iter_candles(timeframe="5m", batch_size=2))
        assert len(batches) == 2  # 3 candles in batches of 2 -> [2, 1]
        assert len(batches[0]) == 2
        assert len(batches[1]) == 1

        c1 = batches[0][0]
        assert c1.open == 24000.0
        assert c1.close == 24004.0
        assert c1.high == 24004.0
        assert c1.low == 24000.0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_utc_to_ist_conversion_and_naive_ist_preservation():
    """6 & 7. UTC-to-IST conversion policy and naive IST timestamp preservation."""
    ist = ZoneInfo("Asia/Kolkata")
    # A. UTC datetime converts instant to Asia/Kolkata (+05:30)
    utc_dt = datetime(2026, 10, 1, 9, 15, tzinfo=timezone.utc)
    res_utc = ParquetDataReader._normalize_timestamp(utc_dt)
    assert res_utc == "2026-10-01 14:45:00"

    # B. Naive datetime preserves documented IST wall-clock
    naive_dt = datetime(2026, 10, 1, 9, 15)
    res_naive = ParquetDataReader._normalize_timestamp(naive_dt)
    assert res_naive == "2026-10-01 09:15:00"

    # C. Asia/Kolkata aware datetime retains local exchange time
    ist_dt = datetime(2026, 10, 1, 9, 15, tzinfo=ist)
    res_ist = ParquetDataReader._normalize_timestamp(ist_dt)
    assert res_ist == "2026-10-01 09:15:00"

    # D. ISO UTC string converts to IST
    res_iso = ParquetDataReader._normalize_timestamp("2026-10-01T09:15:00Z")
    assert res_iso == "2026-10-01 14:45:00"


def test_invalid_calendar_dates_across_options_endpoints():
    """8. Invalid calendar dates return HTTP 400 Bad Request, never 500 Internal Server Error."""
    client = TestClient(app)
    db = TestingSessionLocal()
    try:
        user = User(email="date_val@algosphere.io", hashed_password="pw", full_name="Date Test User", is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        token = create_access_token(data={"sub": str(user.id)})
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Non-existent leap day / invalid day for month
        res = client.get("/api/v1/market-data/options/strikes?underlying=NIFTY&date=2026-02-31", headers=headers)
        assert res.status_code in (400, 422)
        assert res.status_code != 500

        # 2. Invalid month > 12
        res2 = client.get("/api/v1/market-data/options/chain?underlying=NIFTY&date=2026-01-15&expiry=2026-13-40&at_time=15:10", headers=headers)
        assert res2.status_code in (400, 422)
        assert res2.status_code != 500

        # 3. Invalid time
        res3 = client.get("/api/v1/market-data/options/chain?underlying=NIFTY&date=2026-01-15&expiry=2026-01-29&at_time=25:70", headers=headers)
        assert res3.status_code in (400, 422)
        assert res3.status_code != 500

        # 4. Spot start_date later than end_date
        res4 = client.get("/api/v1/market-data/spot?underlying=NIFTY&start_date=2026-03-01&end_date=2026-01-01", headers=headers)
        assert res4.status_code in (400, 422)
        assert res4.status_code != 500
        assert "start_date" in res4.json()["detail"]
    finally:
        db.close()


def test_replay_truncation_metadata_and_range_reporting():
    """9 & 10. Replay truncation metadata and requested versus loaded range exposure."""
    sess = ReplaySession("test_trunc_sess", owner_id="user_123")
    sess.requested_start_date = "2026-01-01"
    sess.total_available_candles = 65000
    sess.is_truncated = True
    sess.max_replay_limit = 50000
    sess.candles_loaded = 50000
    sess.first_replay_timestamp = "2026-01-15 09:15:00"
    sess.last_replay_timestamp = "2026-02-28 15:30:00"

    status = sess.get_status()
    assert status["is_truncated"] is True
    assert status["requested_start_date"] == "2026-01-01"
    assert status["total_available_candles"] == 65000
    assert status["candles_loaded"] == 50000
    assert status["max_replay_limit"] == 50000
    assert status["first_replay_timestamp"] == "2026-01-15 09:15:00"
    assert status["last_replay_timestamp"] == "2026-02-28 15:30:00"


def test_s3_bucket_object_iam_resource_separation():
    """11. CloudFormation IAM Policy verifies least privilege separation between bucket and object resources."""
    cf_path = os.path.join(os.path.dirname(__file__), "..", "..", "infrastructure", "aws", "cloudformation_lab.yaml")
    with open(cf_path, "r") as f:
        content = f.read()

    # S3 ListBucket must target bucket ARN, not object ARN
    assert "- s3:ListBucket" in content
    assert "Resource: !Sub 'arn:aws:s3:::${MarketDataBucket}'" in content

    # S3 GetObject/PutObject must target object ARN
    assert "- s3:GetObject" in content
    assert "- s3:PutObject" in content
    assert "Resource: !Sub 'arn:aws:s3:::${MarketDataBucket}/*'" in content

    # Lambda should NOT be granted assume role on EC2 BackendInstanceRole
    assert "Service: ec2.amazonaws.com" in content
    assert "lambda.amazonaws.com" not in content


def test_replay_bounded_memory_streaming_over_50k(monkeypatch):
    """
    Verifies that ReplaySession.load_dataset() enforces the 50,000-candle limit
    during streaming iteration (via collections.deque(maxlen=50000)) so peak memory
    is strictly bounded without accumulating the full dataset into memory.
    Tests:
    - Over 50k candles (60,000): is_truncated=True, keeps latest 50k.
    - Exactly 50k candles: is_truncated=False, keeps all 50k.
    - Under 50k candles (30,000): is_truncated=False, keeps all 30k.
    """
    from backend.app.schemas.schemas import Candle
    from backend.app.market_data.replay import ReplaySession, MAX_REPLAY_CANDLES
    from backend.app.market_data.parquet_reader import ParquetDataReader

    # 1. Test >50,000 candles (60,000 candles across 12 batches of 5,000)
    def mock_iter_60k(*args, **kwargs):
        for batch_idx in range(12):
            yield [
                Candle(
                    timestamp=f"2026-01-01 {batch_idx * 5000 + i:06d}",
                    open=100.0 + i,
                    high=105.0 + i,
                    low=95.0 + i,
                    close=102.0 + i,
                    volume=1000
                )
                for i in range(5000)
            ]

    monkeypatch.setattr(ParquetDataReader, "iter_candles", mock_iter_60k)

    sess_60k = ReplaySession("sess_test_60k", owner_id="user_test")
    sess_60k.load_dataset("MOCK_60K", timeframe="1m")

    assert sess_60k.total_available_candles == 60000
    assert sess_60k.is_truncated is True
    assert sess_60k.candles_loaded == MAX_REPLAY_CANDLES
    assert len(sess_60k.candles) == MAX_REPLAY_CANDLES
    # The first candle in the capped buffer must be candle #10000 (0-indexed)
    assert sess_60k.first_replay_timestamp == "2026-01-01 010000"
    assert sess_60k.last_replay_timestamp == "2026-01-01 059999"

    # 2. Test exactly 50,000 candles
    def mock_iter_50k(*args, **kwargs):
        for batch_idx in range(10):
            yield [
                Candle(
                    timestamp=f"2026-01-01 {batch_idx * 5000 + i:06d}",
                    open=100.0,
                    high=105.0,
                    low=95.0,
                    close=102.0,
                    volume=1000
                )
                for i in range(5000)
            ]

    monkeypatch.setattr(ParquetDataReader, "iter_candles", mock_iter_50k)
    sess_50k = ReplaySession("sess_test_50k", owner_id="user_test")
    sess_50k.load_dataset("MOCK_50K", timeframe="1m")

    assert sess_50k.total_available_candles == 50000
    assert sess_50k.is_truncated is False
    assert sess_50k.candles_loaded == 50000
    assert sess_50k.first_replay_timestamp == "2026-01-01 000000"
    assert sess_50k.last_replay_timestamp == "2026-01-01 049999"

    # 3. Test under 50,000 candles (30,000 candles)
    def mock_iter_30k(*args, **kwargs):
        for batch_idx in range(6):
            yield [
                Candle(
                    timestamp=f"2026-01-01 {batch_idx * 5000 + i:06d}",
                    open=100.0,
                    high=105.0,
                    low=95.0,
                    close=102.0,
                    volume=1000
                )
                for i in range(5000)
            ]

    monkeypatch.setattr(ParquetDataReader, "iter_candles", mock_iter_30k)
    sess_30k = ReplaySession("sess_test_30k", owner_id="user_test")
    sess_30k.load_dataset("MOCK_30K", timeframe="1m")

    assert sess_30k.total_available_candles == 30000
    assert sess_30k.is_truncated is False
    assert sess_30k.candles_loaded == 30000
    assert sess_30k.first_replay_timestamp == "2026-01-01 000000"
    assert sess_30k.last_replay_timestamp == "2026-01-01 029999"


def test_higher_timeframe_missing_first_minute_bucket_timestamp(tmp_path):
    """
    Verifies that when higher-timeframe session-anchored resampling occurs
    (e.g. 15-minute bars starting at 09:15 IST) and the first observation is at
    09:17 IST (09:15 and 09:16 are missing), the emitted candle timestamp represents
    the canonical interval boundary (09:15:00), not the first observation time (09:17:00).
    Verifies parity between get_candles() and iter_candles().
    """
    from backend.app.market_data.historical_dataset.spot_reader import HistoricalSpotReader
    import pyarrow as pa
    import pyarrow.parquet as pq

    root_dir = str(tmp_path / "spot_ts_test")
    spot_dir = os.path.join(root_dir, "spot", "underlying=NIFTY")
    os.makedirs(spot_dir, exist_ok=True)

    # 15m bucket 1: 09:15 - 09:30. Observations at 09:17 and 09:25
    # 15m bucket 2: 09:30 - 09:45. Observations at 09:32 and 09:40
    timestamps = [
        datetime(2026, 1, 15, 9, 17, 0),
        datetime(2026, 1, 15, 9, 25, 0),
        datetime(2026, 1, 15, 9, 32, 0),
        datetime(2026, 1, 15, 9, 40, 0),
    ]
    spots = [24000.0, 24050.0, 24080.0, 24060.0]

    tbl = pa.Table.from_arrays(
        [pa.array(timestamps), pa.array(spots)],
        names=["ts", "spot"]
    )
    pq.write_table(tbl, os.path.join(spot_dir, "spot_1min.parquet"))

    reader = HistoricalSpotReader(root_dir, underlying="NIFTY")

    # 1. Test get_candles
    candles = reader.get_candles(timeframe="15m")
    assert len(candles) == 2
    assert candles[0].timestamp == "2026-01-15T09:15:00"  # Interval boundary, NOT 09:17:00!
    assert candles[0].open == 24000.0
    assert candles[0].close == 24050.0
    assert candles[1].timestamp == "2026-01-15T09:30:00"  # Interval boundary, NOT 09:32:00!
    assert candles[1].open == 24080.0
    assert candles[1].close == 24060.0

    # 2. Test iter_candles
    iter_candles_list = []
    for batch in reader.iter_candles(timeframe="15m", batch_size=2):
        iter_candles_list.extend(batch)

    assert len(iter_candles_list) == 2
    assert iter_candles_list[0].timestamp == "2026-01-15T09:15:00"
    assert iter_candles_list[0].open == 24000.0
    assert iter_candles_list[0].close == 24050.0
    assert iter_candles_list[1].timestamp == "2026-01-15T09:30:00"
    assert iter_candles_list[1].open == 24080.0
    assert iter_candles_list[1].close == 24060.0


def test_duplicate_and_out_of_order_stream_guarantees(tmp_path):
    """
    Verifies stream-order and duplicate-detection guarantees in iter_points:
    1. Contiguous identical duplicate points are safely deduplicated.
    2. Contiguous conflicting duplicate points raise SpotDataConflictError.
    3. Non-monotonic / out-of-order duplicates appearing after >1,000 distinct timestamps
       raise SpotDataConflictError (cannot bypass detection via window eviction).
    4. Futures out-of-order timestamps raise FuturesDataConflictError.
    """
    from backend.app.market_data.historical_dataset.spot_reader import HistoricalSpotReader, SpotDataConflictError
    from backend.app.market_data.historical_dataset.futures_reader import HistoricalFuturesReader, FuturesDataConflictError
    import pyarrow as pa
    import pyarrow.parquet as pq

    # 1. Test duplicate after >1,000 distinct keys in spot data
    # Create 1,050 distinct sequential minute records, followed by a duplicate of timestamp #10
    root_dir = str(tmp_path / "spot_order_test")
    spot_dir = os.path.join(root_dir, "spot", "underlying=NIFTY")
    os.makedirs(spot_dir, exist_ok=True)

    base_time = datetime(2026, 1, 1, 9, 15, 0)
    timestamps = [base_time + timedelta(minutes=i) for i in range(1050)]
    prices = [24000.0 + (i * 0.1) for i in range(1050)]

    # Append an out-of-order duplicate from early in the sequence (timestamp #10)
    timestamps.append(timestamps[10])
    prices.append(prices[10])

    tbl = pa.Table.from_arrays(
        [pa.array(timestamps), pa.array(prices)],
        names=["ts", "spot"]
    )
    pq.write_table(tbl, os.path.join(spot_dir, "spot_1min.parquet"))

    reader = HistoricalSpotReader(root_dir, underlying="NIFTY")
    with pytest.raises(SpotDataConflictError, match="Non-monotonic or out-of-order"):
        for _ in reader.iter_points(batch_size=500):
            pass

    # 2. Test futures out-of-order timestamp for same contract
    fut_root = str(tmp_path / "fut_order_test")
    fut_dir = os.path.join(fut_root, "futures", "underlying=NIFTY")
    os.makedirs(fut_dir, exist_ok=True)

    fut_ts = [
        datetime(2026, 1, 1, 9, 15, 0),
        datetime(2026, 1, 1, 9, 16, 0),
        datetime(2026, 1, 1, 9, 14, 0),  # Out-of-order!
    ]
    fut_tbl = pa.Table.from_arrays(
        [
            pa.array(fut_ts),
            pa.array(["NIFTY26JANFUT", "NIFTY26JANFUT", "NIFTY26JANFUT"]),
            pa.array([date(2026, 1, 29), date(2026, 1, 29), date(2026, 1, 29)]),
            pa.array([24000.0, 24010.0, 24005.0]),
            pa.array([24020.0, 24030.0, 24015.0]),
            pa.array([23990.0, 24000.0, 23995.0]),
            pa.array([24010.0, 24020.0, 24000.0]),
            pa.array([1000, 1100, 1050]),
            pa.array([50000, 50100, 50050])
        ],
        names=["ts", "symbol", "expiry", "open", "high", "low", "close", "volume", "oi"]
    )
    pq.write_table(fut_tbl, os.path.join(fut_dir, "futures_1min_2026.parquet"))

    fut_reader = HistoricalFuturesReader(fut_root, underlying="NIFTY")
    with pytest.raises(FuturesDataConflictError, match="Non-monotonic or out-of-order"):
        for _ in fut_reader.iter_futures(batch_size=10):
            pass


def test_replay_deliberately_unsorted_batches_over_50k(monkeypatch):
    """
    Regression test: Replay ordering must guarantee that the retained 50,000 candles
    are the chronologically latest, even if the underlying Parquet provider returns
    deliberately unsorted or shuffled batches exceeding 50,000 candles.
    """
    from backend.app.schemas.schemas import Candle
    from backend.app.market_data.replay import ReplaySession, MAX_REPLAY_CANDLES
    from backend.app.market_data.parquet_reader import ParquetDataReader

    # 12 batches of 5,000 candles = 60,000 candles
    batches = [
        [
            Candle(
                timestamp=f"2026-01-01 {batch_idx * 5000 + i:06d}",
                open=100.0 + i,
                high=105.0 + i,
                low=95.0 + i,
                close=102.0 + i,
                volume=1000
            )
            for i in range(5000)
        ]
        for batch_idx in range(12)
    ]

    # Deliberately yield batches in scrambled / non-chronological order
    scrambled_order = [7, 2, 11, 0, 5, 9, 1, 10, 3, 6, 4, 8]
    def mock_iter_scrambled(*args, **kwargs):
        for idx in scrambled_order:
            yield batches[idx]

    monkeypatch.setattr(ParquetDataReader, "iter_candles", mock_iter_scrambled)

    sess = ReplaySession("sess_scrambled", owner_id="user_test")
    sess.load_dataset("SCRAMBLED_SYM", timeframe="1m")

    assert sess.total_available_candles == 60000
    assert sess.is_truncated is True
    assert sess.candles_loaded == MAX_REPLAY_CANDLES
    assert len(sess.candles) == MAX_REPLAY_CANDLES

    # Must retain candles #10000 through #59999 chronologically
    assert sess.first_replay_timestamp == "2026-01-01 010000"
    assert sess.last_replay_timestamp == "2026-01-01 059999"
    assert sess.candles[0].timestamp == "2026-01-01 010000"
    assert sess.candles[-1].timestamp == "2026-01-01 059999"

    # Strictly monotonically increasing timestamps
    for i in range(1, len(sess.candles)):
        assert sess.candles[i].timestamp > sess.candles[i - 1].timestamp


def test_parquet_data_conflict_error_on_conflicting_duplicates(tmp_path):
    """
    Regression test: Conflicting duplicate OHLCV/OI observations must raise an explicit
    ParquetDataConflictError, never merely log and skip.
    Tests:
    1. Adjacent conflicting duplicates raise ParquetDataConflictError in iter_candles and load_candles.
    2. Non-adjacent conflicting duplicates separated by >1,000 records in unsorted input
       raise ParquetDataConflictError in load_candles.
    3. Non-adjacent identical duplicates separated by >1,000 records in unsorted input
       are safely deduplicated without error.
    """
    from backend.app.market_data.parquet_reader import (
        ParquetDataReader, ParquetDataConflictError, MarketDataStorageProvider
    )
    import pyarrow as pa
    import pyarrow.parquet as pq

    class DirectProvider(MarketDataStorageProvider):
        def __init__(self, path: str):
            self.path = path
        def get_parquet_file(self, symbol: str):
            return pq.ParquetFile(self.path), self.path
        def iter_batches(self, symbol, columns, batch_size=65536, start_date=None, end_date=None):
            pf, _ = self.get_parquet_file(symbol)
            yield from pf.iter_batches(batch_size=batch_size, columns=columns)
        def read_table(self, symbol, columns, filters=None):
            return pq.read_table(self.path, columns=columns)

    # 1. Adjacent conflicting duplicates (different close at same timestamp)
    f1 = str(tmp_path / "conflicting_adjacent.parquet")
    t1 = pa.Table.from_pydict({
        "datetime": ["2026-10-01 09:15:00", "2026-10-01 09:15:00"],
        "open": [100.0, 100.0],
        "high": [105.0, 105.0],
        "low": [99.0, 99.0],
        "close": [102.0, 104.5],  # Conflict!
        "volume": [1000, 1000],
        "open_interest": [0, 0]
    })
    pq.write_table(t1, f1)
    p1 = DirectProvider(f1)

    with pytest.raises(ParquetDataConflictError, match="Conflicting candle observation"):
        list(ParquetDataReader.iter_candles("TEST_CONF1", storage_provider=p1))

    with pytest.raises(ParquetDataConflictError, match="Conflicting candle observation"):
        ParquetDataReader.load_candles("TEST_CONF1", storage_provider=p1)

    # 2. Conflicting duplicates separated by >1,000 records in deliberately unsorted input
    f2 = str(tmp_path / "conflicting_separated.parquet")
    timestamps = ["2026-10-01 09:15:00"]
    opens = [100.0]
    highs = [105.0]
    lows = [99.0]
    closes = [102.0]
    volumes = [1000]
    ois = [0]

    # Insert 1,100 intervening distinct records
    base_dt = datetime(2026, 10, 1, 9, 16, 0)
    for i in range(1100):
        cur_dt = base_dt + timedelta(minutes=i)
        timestamps.append(cur_dt.strftime("%Y-%m-%d %H:%M:%S"))
        opens.append(100.0 + (i * 0.01))
        highs.append(105.0 + (i * 0.01))
        lows.append(99.0 + (i * 0.01))
        closes.append(102.0 + (i * 0.01))
        volumes.append(1000)
        ois.append(0)

    # Now append conflicting duplicate for 09:15:00 at index 1101
    timestamps.append("2026-10-01 09:15:00")
    opens.append(100.0)
    highs.append(105.0)
    lows.append(99.0)
    closes.append(104.5)  # Conflict!
    volumes.append(1000)
    ois.append(0)

    t2 = pa.Table.from_pydict({
        "datetime": timestamps,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
        "open_interest": ois
    })
    pq.write_table(t2, f2)
    p2 = DirectProvider(f2)

    with pytest.raises(ParquetDataConflictError, match="Conflicting candle observation"):
        ParquetDataReader.load_candles("TEST_CONF2", storage_provider=p2)

    # 3. Identical duplicates separated by >1,000 records in unsorted input (consensus -> safe deduplication)
    f3 = str(tmp_path / "identical_separated.parquet")
    closes[-1] = 102.0
    t3 = pa.Table.from_pydict({
        "datetime": timestamps,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
        "open_interest": ois
    })
    pq.write_table(t3, f3)
    p3 = DirectProvider(f3)

    candles = ParquetDataReader.load_candles("TEST_IDENTICAL", storage_provider=p3)
    # Total input: 1102 rows. Deduplication must produce exactly 1101 unique rows
    assert len(candles) == 1101
    assert candles[0].timestamp == "2026-10-01 09:15:00"
    assert candles[0].close == 102.0


def test_replay_duplicate_conflict_rejection(monkeypatch):
    """
    Regression test: ReplaySession.load_dataset() raises ParquetDataConflictError
    when conflicting duplicate observations occur in the replay window.
    """
    from backend.app.schemas.schemas import Candle
    from backend.app.market_data.replay import ReplaySession
    from backend.app.market_data.parquet_reader import ParquetDataReader, ParquetDataConflictError

    def mock_conflicting_stream(*args, **kwargs):
        yield [
            Candle(timestamp="2026-01-01 09:15:00", open=100.0, high=105.0, low=95.0, close=102.0, volume=1000),
            Candle(timestamp="2026-01-01 09:15:00", open=100.0, high=105.0, low=95.0, close=104.0, volume=1000),  # Conflicting!
        ]

    monkeypatch.setattr(ParquetDataReader, "iter_candles", mock_conflicting_stream)
    sess = ReplaySession("sess_conflict", owner_id="user_test")
    with pytest.raises(ParquetDataConflictError, match="Conflicting candle observation"):
        sess.load_dataset("CONFLICT_SYM")

