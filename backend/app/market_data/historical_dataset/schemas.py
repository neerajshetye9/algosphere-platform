import re
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, field_validator

class ChildRootSummary(BaseModel):
    name: str
    location: str  # Sanitized relative identifier or directory name (never absolute server filesystem path)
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
    status: str  # "ready", "empty", "conflict", "unconfigured"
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
    volume: float = 0.0
    open_interest: Optional[float] = None
    is_derived: bool = True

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
    right: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    oi: int
    spot: Optional[float] = None
    forward: Optional[float] = None
    greeks: Greeks
    moneyness: Optional[float] = None
    basis: Optional[float] = None
    fut_basis: Optional[float] = None
    fut_price: Optional[float] = None

    @field_validator("right")
    @classmethod
    def validate_right(cls, v: str) -> str:
        u = v.strip().upper()
        if u not in ("CE", "PE"):
            raise ValueError(f"Invalid option right '{v}'. Expected 'CE' or 'PE'.")
        return u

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
    spot: Optional[float] = None
    forward: Optional[float] = None
    iv: Optional[float] = None
    delta: Optional[float] = None
    gamma: Optional[float] = None
    vega: Optional[float] = None
    theta: Optional[float] = None
    dte: Optional[int] = None
    moneyness: Optional[float] = None

    @field_validator("right")
    @classmethod
    def validate_right(cls, v: str) -> str:
        u = v.strip().upper()
        if u not in ("CE", "PE"):
            raise ValueError(f"Invalid option right '{v}'. Expected 'CE' or 'PE'.")
        return u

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

    @field_validator("at_time")
    @classmethod
    def validate_at_time_format(cls, v: str) -> str:
        if not re.match(r"^([01]\d|2[0-3]):([0-5]\d)$", v.strip()):
            raise ValueError(f"Invalid at_time format '{v}'. Expected 'HH:MM' (24-hour).")
        return v.strip()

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
    location: str  # Sanitized relative identifier or directory name (never absolute server filesystem path)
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
