import base64
import re
from typing import List, Optional
from datetime import date, datetime
from fastapi import APIRouter, Depends, Query, HTTPException, Response, status
from backend.app.dependencies import get_current_user
from backend.app.models.entities import User
from backend.app.market_data.historical_dataset.service import historical_dataset_service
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

router = APIRouter(prefix="/market-data", tags=["Historical Market Data"])

UNDERLYING_REGEX = r"^[A-Za-z0-9_]{1,20}$"
DATE_REGEX = r"^\d{4}-\d{2}-\d{2}$"
TIME_REGEX = r"^([01]\d|2[0-3]):([0-5]\d)$"
RIGHT_REGEX = r"^(CE|PE|ce|pe)$"

def _ensure_dataset_configured():
    if not historical_dataset_service.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Historical market dataset is not configured on this AlgoSphere instance. "
                   "Set HISTORICAL_DATA_ROOT in server environment to enable historical analysis."
        )

def _sanitize_error(e: Exception) -> str:
    msg = str(e)
    # Redact local filesystem paths
    msg = re.sub(r"(/[\w.-]+)+", "<path>", msg)
    return msg

def _validate_date(d_str: Optional[str], param_name: str) -> Optional[date]:
    if not d_str:
        return None
    try:
        parts = d_str.split("-")
        if len(parts) != 3:
            raise ValueError()
        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        return date(y, m, d)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid calendar date for '{param_name}': '{d_str}'. Must be a valid calendar date in YYYY-MM-DD format."
        )

def _validate_time(t_str: Optional[str], param_name: str = "at_time") -> None:
    if not t_str:
        return
    try:
        parts = t_str.split(":")
        if len(parts) != 2:
            raise ValueError()
        h, m = int(parts[0]), int(parts[1])
        if h < 0 or h > 23 or m < 0 or m > 59:
            raise ValueError()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid time value for '{param_name}': '{t_str}'. Expected valid HH:MM (00:00 to 23:59)."
        )

def _validate_date_window(s_d: Optional[date], e_d: Optional[date], s_str: Optional[str], e_str: Optional[str], max_days: int = 180):
    if s_d and e_d:
        if s_d > e_d:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"start_date ({s_str}) cannot be after end_date ({e_str})."
            )
        span = (e_d - s_d).days
        if span > max_days:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Requested date range spans {span} days, which exceeds the maximum allowed window of {max_days} days. Please narrow the date range or paginate requests."
            )

def _decode_cursor(cursor: Optional[str], fallback_offset: int) -> int:
    if not cursor:
        return fallback_offset
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("ascii")
        val = int(raw.split(":", 1)[-1])
        return max(0, val)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid pagination cursor")


def _encode_next_cursor(offset: int, limit: int, returned_count: int) -> Optional[str]:
    if returned_count < limit:
        return None
    next_offset = offset + returned_count
    return base64.urlsafe_b64encode(f"offset:{next_offset}".encode("ascii")).decode("ascii")


@router.get("/availability", response_model=DatasetAvailabilityResponse)
def get_dataset_availability(current_user: User = Depends(get_current_user)):
    """Returns dataset configuration status, discovered underlyings, and storage coverage."""
    return historical_dataset_service.get_availability()

@router.get("/datasets", response_model=List[DatasetSummary])
def get_datasets(current_user: User = Depends(get_current_user)):
    """Lists summary of available underlyings and partition coverage."""
    _ensure_dataset_configured()
    avail = historical_dataset_service.get_availability()
    return avail.underlyings

@router.get("/validate", response_model=DatasetValidationReport)
def validate_dataset(
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying name, e.g. NIFTY"),
    check_checksums: bool = Query(False, description="Run SHA256 verification against manifest"),
    current_user: User = Depends(get_current_user)
):
    """Executes data sanity and provenance validation on the specified underlying."""
    _ensure_dataset_configured()

    if check_checksums and not getattr(current_user, "is_superuser", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Full SHA-256 checksum verification across large historical archives is restricted to the administrative CLI (scripts/validate_historical_dataset.py) to prevent resource exhaustion."
        )

    try:
        return historical_dataset_service.validate_dataset(underlying=underlying, check_checksums=check_checksums)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=_sanitize_error(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Validation failed: {_sanitize_error(e)}")

@router.get("/spot/points", response_model=List[SpotPointItem])
def get_spot_points(
    response: Response,
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying name (e.g. NIFTY)"),
    start_date: Optional[str] = Query(None, pattern=DATE_REGEX, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, pattern=DATE_REGEX, description="End date (YYYY-MM-DD)"),
    limit: int = Query(500, ge=1, le=5000, description="Max points to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    cursor: Optional[str] = Query(None, description="Opaque pagination cursor"),
    current_user: User = Depends(get_current_user)
):
    """
    Exposes authentic index-level spot price observations as a timestamp/point series.
    (Case B: Preserves the authentic index level without synthetic flat OHLC projection).
    """
    s_d = _validate_date(start_date, "start_date")
    e_d = _validate_date(end_date, "end_date")
    _validate_date_window(s_d, e_d, start_date, end_date)
    _ensure_dataset_configured()
    eff_offset = _decode_cursor(cursor, offset)

    try:
        points = historical_dataset_service.get_spot_points(
            underlying=underlying,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            offset=eff_offset
        )
        if not points:
            raise HTTPException(status_code=404, detail=f"No spot points found for {underlying} in the specified date range.")
        next_cur = _encode_next_cursor(eff_offset, limit, len(points))
        if next_cur:
            response.headers["X-Next-Cursor"] = next_cur
        return points
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=_sanitize_error(e))

@router.get("/spot", response_model=List[Candle])
def get_spot_candles(
    response: Response,
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying name (e.g. NIFTY)"),
    timeframe: str = Query("1m", description="Candle timeframe: 1m, 5m, 15m, 30m, 1h, 1d"),
    start_date: Optional[str] = Query(None, pattern=DATE_REGEX, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, pattern=DATE_REGEX, description="End date (YYYY-MM-DD)"),
    limit: int = Query(500, ge=1, le=5000, description="Max candles to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    cursor: Optional[str] = Query(None, description="Opaque pagination cursor"),
    current_user: User = Depends(get_current_user)
):
    """
    Retrieves chronological spot candles with session-anchored resampling.
    1-minute bars represent flat synthetic OHLC (open=high=low=close=spot, is_derived=True).
    Higher timeframes are session-anchored (09:15 IST).
    """
    s_d = _validate_date(start_date, "start_date")
    e_d = _validate_date(end_date, "end_date")
    _validate_date_window(s_d, e_d, start_date, end_date)
    _ensure_dataset_configured()
    eff_offset = _decode_cursor(cursor, offset)

    try:
        candles = historical_dataset_service.get_spot_candles(
            underlying=underlying,
            start_date=start_date,
            end_date=end_date,
            timeframe=timeframe,
            limit=limit,
            offset=eff_offset
        )
        if not candles:
            raise HTTPException(status_code=404, detail=f"No spot data found for {underlying} in the specified date range.")
        next_cur = _encode_next_cursor(eff_offset, limit, len(candles))
        if next_cur:
            response.headers["X-Next-Cursor"] = next_cur
        return candles
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=_sanitize_error(e))

@router.get("/futures", response_model=List[FuturesBarItem])
def get_futures(
    response: Response,
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying symbol"),
    expiry: Optional[str] = Query(None, pattern=DATE_REGEX, description="Futures expiry date (YYYY-MM-DD)"),
    start_date: Optional[str] = Query(None, pattern=DATE_REGEX, description="Start date (YYYY-MM-DD)"),
    end_date: Optional[str] = Query(None, pattern=DATE_REGEX, description="End date (YYYY-MM-DD)"),
    limit: int = Query(500, ge=1, le=5000, description="Max bars to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    cursor: Optional[str] = Query(None, description="Opaque pagination cursor"),
    current_user: User = Depends(get_current_user)
):
    """Retrieves futures contract minute bars with open interest and expiry metadata."""
    _validate_date(expiry, "expiry")
    s_d = _validate_date(start_date, "start_date")
    e_d = _validate_date(end_date, "end_date")
    _validate_date_window(s_d, e_d, start_date, end_date)
    _ensure_dataset_configured()
    eff_offset = _decode_cursor(cursor, offset)

    try:
        bars = historical_dataset_service.get_futures_bars(
            underlying=underlying,
            expiry=expiry,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            offset=eff_offset
        )
        if not bars:
            raise HTTPException(status_code=404, detail=f"No futures bars found for {underlying}.")
        next_cur = _encode_next_cursor(eff_offset, limit, len(bars))
        if next_cur:
            response.headers["X-Next-Cursor"] = next_cur
        return bars
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=_sanitize_error(e))

@router.get("/options/expiries", response_model=List[str])
def get_option_expiries(
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying symbol"),
    monthly_only: bool = Query(False, description="Filter for monthly expiries only"),
    current_user: User = Depends(get_current_user)
):
    """Lists available options expiries for the underlying."""
    _ensure_dataset_configured()
    try:
        expiries = historical_dataset_service.get_option_expiries(underlying=underlying, monthly_only=monthly_only)
        if not expiries:
            raise HTTPException(status_code=404, detail=f"No option expiries found for {underlying}.")
        return expiries
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=_sanitize_error(e))

@router.get("/options/strikes", response_model=List[float])
def get_option_strikes(
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying symbol"),
    date: str = Query(..., pattern=DATE_REGEX, description="Trading date (YYYY-MM-DD)"),
    expiry: Optional[str] = Query(None, pattern=DATE_REGEX, description="Expiry date (YYYY-MM-DD)"),
    current_user: User = Depends(get_current_user)
):
    """Lists available option strikes for a given trading date and optional expiry."""
    _validate_date(date, "date")
    _validate_date(expiry, "expiry")
    _ensure_dataset_configured()

    try:
        strikes = historical_dataset_service.get_option_strikes(underlying=underlying, query_date=date, expiry=expiry)
        if not strikes:
            raise HTTPException(status_code=404, detail=f"No strikes found for {underlying} on {date}.")
        return strikes
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=_sanitize_error(e))

@router.get("/options/chain", response_model=OptionChainResponse)
def get_option_chain(
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying symbol"),
    date: str = Query(..., pattern=DATE_REGEX, description="Trading date (YYYY-MM-DD)"),
    expiry: str = Query(..., pattern=DATE_REGEX, description="Contract expiry (YYYY-MM-DD)"),
    at_time: str = Query("15:10", pattern=TIME_REGEX, description="Time of day (HH:MM)"),
    current_user: User = Depends(get_current_user)
):
    """Retrieves the full option chain at a specific minute with ATM selection based on parity forward."""
    _validate_date(date, "date")
    _validate_date(expiry, "expiry")
    _validate_time(at_time, "at_time")
    _ensure_dataset_configured()

    try:
        chain_res = historical_dataset_service.get_option_chain(
            underlying=underlying,
            query_date=date,
            expiry=expiry,
            at_time=at_time
        )
        if not chain_res.chain:
            raise HTTPException(status_code=404, detail=f"No option chain data found for {underlying} on {date} at {at_time}.")
        return chain_res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=_sanitize_error(e))

@router.get("/options/contract", response_model=List[OptionContractBar])
def get_option_contract(
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying symbol"),
    date: str = Query(..., pattern=DATE_REGEX, description="Trading date (YYYY-MM-DD)"),
    expiry: str = Query(..., pattern=DATE_REGEX, description="Contract expiry (YYYY-MM-DD)"),
    strike: float = Query(..., gt=0.0, description="Strike price"),
    right: str = Query("CE", pattern=RIGHT_REGEX, description="Right: CE or PE"),
    limit: int = Query(500, ge=1, le=5000, description="Max bars to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    current_user: User = Depends(get_current_user)
):
    """Retrieves 1-minute historical bars for a specific contract with IV and Greeks."""
    _validate_date(date, "date")
    _validate_date(expiry, "expiry")
    _ensure_dataset_configured()

    try:
        bars = historical_dataset_service.get_option_contract(
            underlying=underlying,
            query_date=date,
            expiry=expiry,
            strike=strike,
            right=right,
            limit=limit,
            offset=offset
        )
        if not bars:
            raise HTTPException(status_code=404, detail=f"No contract bars found for {underlying} {strike} {right} on {date}.")
        return bars
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=_sanitize_error(e))

@router.get("/options/straddle", response_model=List[StraddleBar])
def get_option_straddle(
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying symbol"),
    date: str = Query(..., pattern=DATE_REGEX, description="Trading date (YYYY-MM-DD)"),
    expiry: str = Query(..., pattern=DATE_REGEX, description="Contract expiry (YYYY-MM-DD)"),
    strike: Optional[float] = Query(None, gt=0.0, description="Strike price (defaults to ATM if omitted)"),
    limit: int = Query(500, ge=1, le=5000, description="Max bars to return"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    current_user: User = Depends(get_current_user)
):
    """Retrieves synthetic straddle (CE + PE joined strictly on timestamp) with net Greeks."""
    _validate_date(date, "date")
    _validate_date(expiry, "expiry")
    _ensure_dataset_configured()

    try:
        straddle = historical_dataset_service.get_option_straddle(
            underlying=underlying,
            query_date=date,
            expiry=expiry,
            strike=strike,
            limit=limit,
            offset=offset
        )
        if not straddle:
            raise HTTPException(status_code=404, detail=f"No straddle could be formed for {underlying} on {date}.")
        return straddle
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=_sanitize_error(e))

@router.get("/options/expiry-depth", response_model=List[ExpiryDepthItem])
def get_expiry_depth(
    underlying: str = Query("NIFTY", pattern=UNDERLYING_REGEX, description="Underlying symbol"),
    date: str = Query(..., pattern=DATE_REGEX, description="Trading date (YYYY-MM-DD)"),
    current_user: User = Depends(get_current_user)
):
    """Analyzes market depth across all listed expiries for a trading date."""
    _validate_date(date, "date")
    _ensure_dataset_configured()

    try:
        depth = historical_dataset_service.get_expiry_depth(underlying=underlying, query_date=date)
        if not depth:
            raise HTTPException(status_code=404, detail=f"No depth data found for {underlying} on {date}.")
        return depth
    except ValueError as e:
        raise HTTPException(status_code=400, detail=_sanitize_error(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=_sanitize_error(e))
