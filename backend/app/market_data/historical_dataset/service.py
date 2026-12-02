from collections import OrderedDict
import os
from typing import List, Optional, Dict, Any, Iterator
from datetime import datetime, date
from backend.app.market_data.historical_dataset.config import get_dataset_root, is_dataset_configured
from backend.app.market_data.historical_dataset.discovery import DatasetDiscovery
from backend.app.market_data.historical_dataset.storage import is_s3_uri
from backend.app.market_data.historical_dataset.validation import DatasetValidator
from backend.app.market_data.historical_dataset.spot_reader import HistoricalSpotReader
from backend.app.market_data.historical_dataset.futures_reader import HistoricalFuturesReader
from backend.app.market_data.historical_dataset.options_reader import HistoricalOptionsReader
from backend.app.market_data.historical_dataset.schemas import (
    DatasetAvailabilityResponse,
    DatasetSummary,
    DatasetValidationReport,
    SpotPointItem,
    FuturesBarItem,
    OptionContractBar,
    OptionChainResponse,
    StraddleBar,
    ExpiryDepthItem
)
from backend.app.schemas.schemas import Candle

MAX_DATE_WINDOW_DAYS = 180

def validate_date_range(start_date: Optional[str], end_date: Optional[str], max_days: int = MAX_DATE_WINDOW_DAYS):
    if not start_date or not end_date:
        return
    try:
        s = datetime.strptime(start_date[:10], "%Y-%m-%d").date()
        e = datetime.strptime(end_date[:10], "%Y-%m-%d").date()
    except ValueError as err:
        raise ValueError(f"Invalid date format: {err}. Expected YYYY-MM-DD.")
    if s > e:
        raise ValueError(f"start_date ({start_date}) cannot be after end_date ({end_date}).")
    span = (e - s).days
    if span > max_days:
        raise ValueError(
            f"Requested date range spans {span} days, which exceeds the maximum allowed window of {max_days} days. "
            f"Please narrow the date range or paginate requests."
        )

class HistoricalDatasetService:
    def __init__(self, cache_maxsize: int = 64):
        self._root_override: Optional[str] = None
        self._cached_readers: Dict[tuple, Any] = {}
        self._query_cache: OrderedDict[tuple, Any] = OrderedDict()
        self._cache_maxsize = cache_maxsize

    def get_root(self) -> Optional[str]:
        return self._root_override or get_dataset_root()

    def set_root_override(self, root: Optional[str]):
        """Useful for testing against fixture directories."""
        self._root_override = root
        self._cached_readers.clear()
        self._query_cache.clear()

    def is_configured(self) -> bool:
        root = self.get_root()
        if not root:
            return False
        if is_s3_uri(root):
            return True
        return os.path.isdir(root)

    def _cache_get(self, key: tuple) -> Any:
        val = self._query_cache.get(key)
        if val is not None:
            self._query_cache.move_to_end(key)
        return val

    def _cache_put(self, key: tuple, value: Any) -> Any:
        self._query_cache[key] = value
        self._query_cache.move_to_end(key)
        while len(self._query_cache) > self._cache_maxsize:
            self._query_cache.popitem(last=False)
        return value

    def get_discovery(self) -> Optional[DatasetDiscovery]:
        root = self.get_root()
        if not root:
            return None
        return DatasetDiscovery(root)

    def get_availability(self) -> DatasetAvailabilityResponse:
        root = self.get_root()
        if not root:
            return DatasetAvailabilityResponse(
                configured=False,
                status="unconfigured",
                dataset_root_configured=False,
                underlyings=[],
                message="HISTORICAL_DATA_ROOT environment variable is not configured or path does not exist."
            )

        discovery = DatasetDiscovery(root)
        underlyings = discovery.discover_underlyings()
        if not discovery.discovered_roots:
            return DatasetAvailabilityResponse(
                configured=True,
                status="empty",
                dataset_root_configured=True,
                underlyings=[],
                message="Configured directory exists but contains no valid dataset roots or Parquet data."
            )

        summaries: List[DatasetSummary] = []
        has_conflicts = False
        for u in underlyings:
            if discovery.detect_conflicts(u):
                has_conflicts = True
            summaries.append(discovery.get_summary(u))

        status_val = "conflict" if has_conflicts else ("ready" if summaries else "empty")
        msg = f"Found {len(summaries)} historical underlying dataset(s) across {len(discovery.discovered_roots)} root(s)."
        if has_conflicts:
            msg += " Warning: Conflicting partition ownership detected across roots."

        return DatasetAvailabilityResponse(
            configured=True,
            status=status_val,
            dataset_root_configured=True,
            underlyings=summaries,
            message=msg
        )

    def validate_dataset(self, underlying: str = "NIFTY", check_checksums: bool = False) -> DatasetValidationReport:
        root = self.get_root()
        if not root:
            raise FileNotFoundError("Dataset root not configured.")
        validator = DatasetValidator(root)
        return validator.validate_underlying(underlying, check_checksums=check_checksums)

    def get_spot_reader(self, underlying: str = "NIFTY") -> HistoricalSpotReader:
        root = self.get_root()
        if not root:
            raise FileNotFoundError("Dataset root not configured.")
        key = ("spot", underlying.upper())
        if key not in self._cached_readers:
            discovery = self.get_discovery()
            self._cached_readers[key] = HistoricalSpotReader(root, underlying=underlying, discovery=discovery)
        return self._cached_readers[key]

    def get_futures_reader(self, underlying: str = "NIFTY") -> HistoricalFuturesReader:
        root = self.get_root()
        if not root:
            raise FileNotFoundError("Dataset root not configured.")
        key = ("futures", underlying.upper())
        if key not in self._cached_readers:
            discovery = self.get_discovery()
            self._cached_readers[key] = HistoricalFuturesReader(root, underlying=underlying, discovery=discovery)
        return self._cached_readers[key]

    def get_options_reader(self, underlying: str = "NIFTY") -> HistoricalOptionsReader:
        root = self.get_root()
        if not root:
            raise FileNotFoundError("Dataset root not configured.")
        key = ("options", underlying.upper())
        if key not in self._cached_readers:
            discovery = self.get_discovery()
            self._cached_readers[key] = HistoricalOptionsReader(root, underlying=underlying, discovery=discovery)
        return self._cached_readers[key]

    def get_spot_points(
        self,
        underlying: str = "NIFTY",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 500,
        offset: int = 0
    ) -> List[SpotPointItem]:
        validate_date_range(start_date, end_date)
        reader = self.get_spot_reader(underlying)
        return reader.get_points(
            start_date=start_date,
            end_date=end_date,
            limit=min(limit, 5000),
            offset=offset
        )

    def iter_spot_points(
        self,
        underlying: str = "NIFTY",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        batch_size: int = 5000
    ) -> Iterator[List[SpotPointItem]]:
        reader = self.get_spot_reader(underlying)
        return reader.iter_points(
            start_date=start_date,
            end_date=end_date,
            batch_size=batch_size
        )

    def get_spot_candles(
        self,
        underlying: str = "NIFTY",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        timeframe: str = "1m",
        limit: int = 500,
        offset: int = 0
    ) -> List[Candle]:
        validate_date_range(start_date, end_date)
        reader = self.get_spot_reader(underlying)
        return reader.get_candles(
            start_date=start_date,
            end_date=end_date,
            timeframe=timeframe,
            limit=min(limit, 5000),
            offset=offset
        )

    def iter_spot_candles(
        self,
        underlying: str = "NIFTY",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        timeframe: str = "1m",
        batch_size: int = 5000
    ) -> Iterator[List[Candle]]:
        reader = self.get_spot_reader(underlying)
        return reader.iter_candles(
            start_date=start_date,
            end_date=end_date,
            timeframe=timeframe,
            batch_size=batch_size
        )

    def get_futures_bars(
        self,
        underlying: str = "NIFTY",
        expiry: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 500,
        offset: int = 0
    ) -> List[FuturesBarItem]:
        validate_date_range(start_date, end_date)
        reader = self.get_futures_reader(underlying)
        exp_date = datetime.strptime(expiry[:10], "%Y-%m-%d").date() if expiry else None
        return reader.load_futures(
            expiry=exp_date,
            start_date=start_date,
            end_date=end_date,
            limit=min(limit, 5000),
            offset=offset
        )

    def iter_futures_bars(
        self,
        underlying: str = "NIFTY",
        expiry: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        batch_size: int = 5000
    ) -> Iterator[List[FuturesBarItem]]:
        reader = self.get_futures_reader(underlying)
        exp_date = datetime.strptime(expiry[:10], "%Y-%m-%d").date() if expiry else None
        return reader.iter_futures(
            expiry=exp_date,
            start_date=start_date,
            end_date=end_date,
            batch_size=batch_size
        )

    def get_option_expiries(self, underlying: str = "NIFTY", monthly_only: bool = False) -> List[str]:
        cache_key = ("expiries", underlying.upper(), monthly_only)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return list(cached)
        reader = self.get_options_reader(underlying)
        expiries = reader.get_monthly_expiries() if monthly_only else reader.get_expiries()
        res = [e.isoformat() for e in expiries]
        return list(self._cache_put(cache_key, res))

    def get_option_strikes(self, underlying: str = "NIFTY", query_date: str = "", expiry: Optional[str] = None) -> List[float]:
        cache_key = ("strikes", underlying.upper(), query_date, expiry or "")
        cached = self._cache_get(cache_key)
        if cached is not None:
            return list(cached)
        reader = self.get_options_reader(underlying)
        d = datetime.strptime(query_date[:10], "%Y-%m-%d").date()
        exp_date = datetime.strptime(expiry[:10], "%Y-%m-%d").date() if expiry else None
        return list(self._cache_put(cache_key, reader.get_strikes(d, expiry=exp_date)))

    def get_option_chain(
        self,
        underlying: str = "NIFTY",
        query_date: str = "",
        expiry: str = "",
        at_time: str = "15:10"
    ) -> OptionChainResponse:
        cache_key = ("chain", underlying.upper(), query_date, expiry, at_time)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        reader = self.get_options_reader(underlying)
        d = datetime.strptime(query_date[:10], "%Y-%m-%d").date()
        exp = datetime.strptime(expiry[:10], "%Y-%m-%d").date()
        return self._cache_put(cache_key, reader.get_option_chain(d, expiry=exp, at_time=at_time))

    def get_option_contract(
        self,
        underlying: str = "NIFTY",
        query_date: str = "",
        expiry: str = "",
        strike: float = 0.0,
        right: str = "CE",
        limit: int = 500,
        offset: int = 0
    ) -> List[OptionContractBar]:
        reader = self.get_options_reader(underlying)
        d = datetime.strptime(query_date[:10], "%Y-%m-%d").date()
        exp = datetime.strptime(expiry[:10], "%Y-%m-%d").date()
        return reader.get_contract_bars(d, expiry=exp, strike=strike, right=right, limit=min(limit, 5000), offset=offset)

    def get_option_contract_range(
        self,
        underlying: str = "NIFTY",
        expiry: str = "",
        strike: float = 0.0,
        right: str = "CE",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 500,
        offset: int = 0
    ) -> List[OptionContractBar]:
        validate_date_range(start_date, end_date)
        reader = self.get_options_reader(underlying)
        exp = datetime.strptime(expiry[:10], "%Y-%m-%d").date()
        s_d = datetime.strptime(start_date[:10], "%Y-%m-%d").date() if start_date else None
        e_d = datetime.strptime(end_date[:10], "%Y-%m-%d").date() if end_date else None
        return reader.get_contract_bars_range(
            expiry=exp,
            strike=strike,
            right=right,
            start_date=s_d,
            end_date=e_d,
            limit=min(limit, 5000),
            offset=offset
        )

    def iter_option_contract(
        self,
        underlying: str = "NIFTY",
        expiry: str = "",
        strike: float = 0.0,
        right: str = "CE",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        batch_size: int = 5000
    ) -> Iterator[List[OptionContractBar]]:
        reader = self.get_options_reader(underlying)
        exp = datetime.strptime(expiry[:10], "%Y-%m-%d").date()
        s_d = datetime.strptime(start_date[:10], "%Y-%m-%d").date() if start_date else None
        e_d = datetime.strptime(end_date[:10], "%Y-%m-%d").date() if end_date else None
        return reader.iter_contract_bars(
            expiry=exp,
            strike=strike,
            right=right,
            start_date=s_d,
            end_date=e_d,
            batch_size=batch_size
        )

    def get_option_straddle(
        self,
        underlying: str = "NIFTY",
        query_date: str = "",
        expiry: str = "",
        strike: Optional[float] = None,
        limit: int = 500,
        offset: int = 0
    ) -> List[StraddleBar]:
        reader = self.get_options_reader(underlying)
        d = datetime.strptime(query_date[:10], "%Y-%m-%d").date()
        exp = datetime.strptime(expiry[:10], "%Y-%m-%d").date()

        target_strike = strike
        if target_strike is None:
            # Pick ATM strike
            target_strike = reader.get_atm_strike(d, exp, both_legs=True)
            if target_strike is None:
                return []

        return reader.get_straddle(d, expiry=exp, strike=target_strike, limit=min(limit, 5000), offset=offset)

    def get_expiry_depth(
        self,
        underlying: str = "NIFTY",
        query_date: str = ""
    ) -> List[ExpiryDepthItem]:
        reader = self.get_options_reader(underlying)
        d = datetime.strptime(query_date[:10], "%Y-%m-%d").date()
        return reader.get_expiry_depth(d)

historical_dataset_service = HistoricalDatasetService()
