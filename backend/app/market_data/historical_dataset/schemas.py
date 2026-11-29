from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field

class ChildRootSummary(BaseModel):
    name: str
    path: str
    months: int
    first_date: Optional[str] = None
    last_date: Optional[str] = None
    has_spot: bool = False
    has_futures: bool = False
    has_options: bool = False

class DatasetSummary(BaseModel):
    underlying: str
    months_here: int
    months_in_full_set: Optional[int] = None
    rows_here: Optional[int] = None
    first_date: Optional[str] = None
    last_date: Optional[str] = None
    full_set_first: Optional[str] = None
    full_set_last: Optional[str] = None
    complete: bool = False
    has_spot: bool = False
    has_futures: bool = False
    has_options: bool = False
    futures_files_count: int = 0
    expiries_count: Optional[int] = None
    discovered_roots_count: int = 1
    child_roots: List[ChildRootSummary] = []

class DatasetAvailabilityResponse(BaseModel):
    configured: bool
    status: str
    dataset_root_configured: bool
    underlyings: List[DatasetSummary] = []
    message: Optional[str] = None

class SpotPointItem(BaseModel):
    timestamp: str
    spot: float
    is_point: bool = True

class SpotCandleItem(BaseModel):
    timestamp: str
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: int = 0
    is_derived: bool = True
    is_genuine_ohlc: bool = False

class FuturesBarItem(BaseModel):
    timestamp: str
    symbol: str
    expiry: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    oi: int
    fut_basis: Optional[float] = None

class Greeks(BaseModel):
    iv: Optional[float] = None
    delta: Optional[float] = None
    gamma: Optional[float] = None
    vega: Optional[float] = None
    theta: Optional[float] = None
    tte: Optional[float] = None
    dte: Optional[int] = None

class OptionContractBar(BaseModel):
    timestamp: str
    date: str
    symbol: str
    expiry: str
    strike: float
    right: str  # CE or PE
    open: float
    high: float
    low: float
    close: float
    volume: int
    oi: int
    spot: float
    forward: float
    greeks: Greeks
    moneyness: Optional[float] = None
    basis: Optional[float] = None
    fut_basis: Optional[float] = None
    fut_price: Optional[float] = None

class OptionChainItem(BaseModel):
    strike: float
    right: str
    symbol: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    oi: int
    spot: float
    forward: float
    iv: Optional[float] = None
    delta: Optional[float] = None
    gamma: Optional[float] = None
    vega: Optional[float] = None
    theta: Optional[float] = None
    dte: Optional[int] = None
    moneyness: Optional[float] = None

class OptionChainResponse(BaseModel):
    underlying: str
    date: str
    expiry: str
    at_time: str
    atm_strike: Optional[int] = None
    spot: Optional[float] = None
    forward: Optional[float] = None
    total_strikes: int
    chain: List[OptionChainItem]

class StraddleBar(BaseModel):
    timestamp: str
    straddle: float
    ce_close: float
    pe_close: float
    net_delta: Optional[float] = None
    avg_iv: Optional[float] = None
    net_theta: Optional[float] = None
    net_vega: Optional[float] = None
    forward: Optional[float] = None
    spot: Optional[float] = None

class ExpiryDepthItem(BaseModel):
    expiry: str
    dte: int
    strikes: int
    rows: int
    traded_bars: int
    strike_min: float
    strike_max: float
    forward: Optional[float] = None

class ValidationCheckResult(BaseModel):
    name: str
    passed: bool
    message: str
    details: Optional[Dict[str, Any]] = None

class ValidationSkippedCheck(BaseModel):
    name: str
    reason: str

class ChildRootValidationReport(BaseModel):
    root_name: str
    root_path: str
    overall_status: str
    all_passed: bool
    checks: List[ValidationCheckResult]
    checks_skipped: List[ValidationSkippedCheck] = []
    missing_files: List[str] = []
    corrupt_files: List[str] = []
    iv_solved_pct: Optional[float] = None
    total_rows: Optional[int] = None
    summary: str

class DatasetValidationReport(BaseModel):
    underlying: str
    overall_status: str = "valid"  # "valid", "partial", "invalid"
    all_passed: bool
    checks: List[ValidationCheckResult]
    checks_skipped: List[ValidationSkippedCheck] = []
    missing_files: List[str] = []
    corrupt_files: List[str] = []
    warnings: List[str] = []
    total_rows: Optional[int] = None
    iv_solved_pct: Optional[float] = None
    discovered_roots_count: int = 1
    child_reports: List[ChildRootValidationReport] = []
    summary: str
