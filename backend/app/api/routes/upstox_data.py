import time
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.app.config import settings
from backend.app.dependencies import get_current_user
from backend.app.market_data.upstox_service import upstox_service
from backend.app.models.entities import User

IST = ZoneInfo("Asia/Kolkata")
router = APIRouter(prefix="/upstox", tags=["Upstox Market Data"])


def _require_upstox_client():
    if not upstox_service.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Upstox API is not configured. Set UPSTOX_ACCESS_TOKEN in server .env to enable live and historical Upstox market data.",
        )
    return upstox_service.get_client()


@router.get("/status")
async def get_upstox_status(_: User = Depends(get_current_user)):
    """Reports Upstox market-data configuration, BOD master state, exchange clock, and live feed status."""
    store = upstox_service.get_instrument_store()
    meta = {}
    if store.metadata_file.exists():
        import json
        try:
            meta = json.loads(store.metadata_file.read_text())
        except Exception:
            meta = {}
    exchange_epoch = None
    if upstox_service.is_configured():
        try:
            client = upstox_service.get_client()
            if client.server_clock_age_seconds() > 120.0:
                await client.probe_server_time()
            exchange_epoch = client.get_server_utc_epoch()
        except Exception:
            exchange_epoch = None

    sys_epoch = time.time()
    worker = upstox_service.feed_worker
    return {
        "token_configured": upstox_service.is_configured(),
        "live_feed_enabled": bool(settings.UPSTOX_LIVE_FEED_ENABLED),
        "live_feed_mode": settings.UPSTOX_MARKET_DATA_MODE,
        "feed_status": worker.status if worker else ("DISABLED" if not settings.UPSTOX_LIVE_FEED_ENABLED else "NOT_RUNNING"),
        "last_tick_at": worker.last_tick_at if worker else None,
        "last_error": worker.last_error if worker else None,
        "subscribed_keys": list(worker.instrument_keys) if worker else [],
        "instrument_master_available": store.master_file.exists(),
        "instrument_master_meta": meta,
        "cached_live_quotes_count": len(upstox_service.live_quotes),
        "exchange_time_epoch": exchange_epoch,
        "exchange_time_ist": datetime.fromtimestamp(exchange_epoch, IST).isoformat() if exchange_epoch else None,
        "system_time_epoch": sys_epoch,
        "clock_skew_sec": round(exchange_epoch - sys_epoch, 2) if exchange_epoch else 0.0,
        "paper_trading_only": True,
    }


@router.post("/instruments/refresh")
async def refresh_upstox_instruments(_: User = Depends(get_current_user)):
    """Downloads and indexes the latest Upstox BOD JSON/GZIP instrument master across NSE/BSE/MCX/FnO."""
    store = upstox_service.get_instrument_store()
    try:
        count = await store.refresh(settings.UPSTOX_INSTRUMENT_MASTER_URL)
        return {"status": "success", "record_count": count, "source": "UPSTOX_BOD_JSON"}
    except Exception as exc:
        from backend.app.core.logging import logger
        logger.exception("Failed to refresh Upstox BOD instrument master")
        raise HTTPException(status_code=502, detail=f"Instrument master refresh failed: {exc}") from exc


@router.get("/instruments")
def search_upstox_instruments(
    q: str = Query("", max_length=100),
    segment: Optional[str] = Query(None, max_length=20),
    expiry: Optional[date] = None,
    strike: Optional[float] = Query(None, gt=0),
    include_expired: bool = Query(False),
    use_fallback: bool = Query(True),
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(get_current_user),
):
    """Search across all Upstox segments (NSE_EQ, BSE_EQ, NSE_INDEX, NSE_FO, MCX_FO, etc.)."""
    store = upstox_service.get_instrument_store()
    results = store.search(
        q,
        segment=segment,
        expiry=expiry,
        strike=strike,
        limit=limit,
        include_expired=include_expired,
        use_fallback=use_fallback,
    )
    if not results:
        raise HTTPException(
            status_code=503 if (not use_fallback and not store.master_file.exists()) else 404,
            detail="Upstox instrument master is not available; refresh it with the documented BOD JSON feed"
            if (not use_fallback and not store.master_file.exists()) else "No instruments matched the search",
        )
    return [
        {
            **item.__dict__,
            "expiry": item.expiry.isoformat() if item.expiry else None,
        }
        for item in results
    ]


@router.get("/quotes")
async def get_upstox_quotes(
    instrument_keys: str = Query(..., min_length=3, description="Comma-separated canonical instrument keys or symbols"),
    full: bool = Query(False),
    _: User = Depends(get_current_user),
):
    client = _require_upstox_client()
    raw_items = [s.strip() for s in instrument_keys.split(",") if s.strip()]
    resolved_keys = [upstox_service.resolve_instrument(item)[0] for item in raw_items]
    try:
        if full:
            data = await client.fetch_full_quotes(resolved_keys)
        else:
            data = await client.fetch_ltp(resolved_keys)
        return {"status": "success", "data": data}
    except Exception as exc:
        from backend.app.core.logging import logger
        logger.exception("Upstox quote fetch failed")
        raise HTTPException(status_code=502, detail=f"Upstox quote request failed: {exc}") from exc


@router.get("/option-contracts")
async def get_upstox_option_contracts(
    instrument_key: str = Query(..., min_length=3, max_length=100),
    expiry_date: Optional[str] = Query(None, max_length=30),
    _: User = Depends(get_current_user),
):
    """Fetches active option contracts, expiries, strikes & lot sizes via Upstox GET /v2/option/contract."""
    client = _require_upstox_client()
    resolved_key, _ = upstox_service.resolve_instrument(instrument_key)
    try:
        contracts = await client.fetch_option_contracts(resolved_key, expiry_date=expiry_date)
        expiries = sorted({str(c.get("expiry"))[:10] for c in contracts if c.get("expiry")})
        return {
            "instrument_key": resolved_key,
            "expiries": expiries,
            "contracts": contracts,
        }
    except Exception as exc:
        from backend.app.core.logging import logger
        logger.exception("Upstox option contracts request failed")
        raise HTTPException(status_code=502, detail=f"Upstox option contract lookup failed: {exc}") from exc


@router.get("/option-chain")
async def get_upstox_option_chain(
    instrument_key: str = Query(..., min_length=3, max_length=100),
    expiry_date: str = Query("current_week", max_length=30),
    _: User = Depends(get_current_user),
):
    """Fetches live Upstox Option Chain with ATM/OTM/ITM tags, OI, PCR, IV, and Option Greeks."""
    client = _require_upstox_client()
    resolved_key, _ = upstox_service.resolve_instrument(instrument_key)
    try:
        raw_chain = await client.fetch_option_chain(resolved_key, expiry_date=expiry_date)
        if not raw_chain:
            return {"instrument_key": resolved_key, "expiry_date": expiry_date, "underlying_spot_price": None, "atm_strike": None, "pcr": None, "strikes": []}

        spot_price = None
        for row in raw_chain:
            if row.get("underlying_spot_price") is not None:
                spot_price = float(row["underlying_spot_price"])
                break

        strikes = sorted(
            [float(row["strike_price"]) for row in raw_chain if row.get("strike_price") is not None]
        )
        atm_strike = (
            min(strikes, key=lambda s: abs(s - spot_price))
            if (spot_price is not None and strikes)
            else None
        )

        store = upstox_service.get_instrument_store()
        default_lot_size = None
        total_call_oi = 0.0
        total_put_oi = 0.0
        enriched = []
        for row in sorted(raw_chain, key=lambda r: float(r.get("strike_price") or 0)):
            strike_val = float(row.get("strike_price") or 0)
            ce = dict(row.get("call_options") or {})
            pe = dict(row.get("put_options") or {})
            if ce.get("instrument_key"):
                ce_inst = store.resolve(str(ce["instrument_key"]))
                if ce_inst:
                    ce["lot_size"] = ce_inst.lot_size
                    ce["trading_symbol"] = ce_inst.trading_symbol
                    if default_lot_size is None:
                        default_lot_size = ce_inst.lot_size
            if pe.get("instrument_key"):
                pe_inst = store.resolve(str(pe["instrument_key"]))
                if pe_inst:
                    pe["lot_size"] = pe_inst.lot_size
                    pe["trading_symbol"] = pe_inst.trading_symbol
                    if default_lot_size is None:
                        default_lot_size = pe_inst.lot_size
            ce_oi = float((ce.get("market_data") or {}).get("oi") or 0)
            pe_oi = float((pe.get("market_data") or {}).get("oi") or 0)
            total_call_oi += ce_oi
            total_put_oi += pe_oi

            if atm_strike is not None and strike_val == atm_strike:
                ce_moneyness = "ATM"
                pe_moneyness = "ATM"
            elif spot_price is not None:
                ce_moneyness = "ITM" if strike_val < spot_price else "OTM"
                pe_moneyness = "ITM" if strike_val > spot_price else "OTM"
            else:
                ce_moneyness = "OTM"
                pe_moneyness = "OTM"

            enriched.append(
                {
                    "expiry": row.get("expiry"),
                    "strike_price": strike_val,
                    "underlying_spot_price": spot_price,
                    "is_atm": atm_strike is not None and strike_val == atm_strike,
                    "pcr": row.get("pcr"),
                    "call_options": {**ce, "moneyness": ce_moneyness} if ce else None,
                    "put_options": {**pe, "moneyness": pe_moneyness} if pe else None,
                }
            )

        pcr = round(total_put_oi / total_call_oi, 3) if total_call_oi > 0 else None
        return {
            "instrument_key": resolved_key,
            "expiry_date": expiry_date,
            "underlying_spot_price": spot_price,
            "atm_strike": atm_strike,
            "lot_size": default_lot_size,
            "total_call_oi": total_call_oi,
            "total_put_oi": total_put_oi,
            "pcr": pcr,
            "strikes": enriched,
        }
    except Exception as exc:
        from backend.app.core.logging import logger
        logger.exception("Upstox option chain request failed")
        raise HTTPException(status_code=502, detail=f"Upstox option chain lookup failed: {exc}") from exc


@router.get("/candles")
async def get_upstox_candles(
    instrument_key: str = Query(..., min_length=3, max_length=100),
    unit: str = Query(..., pattern="^(minutes|hours|days|weeks|months)$"),
    interval: int = Query(..., ge=1, le=300),
    start_date: date = Query(...),
    end_date: date = Query(...),
    include_intraday: bool = Query(True),
    _: User = Depends(get_current_user),
):
    """Cache-first Upstox V3 history + intraday endpoint across all segments/symbols."""
    if start_date > end_date:
        raise HTTPException(status_code=400, detail="start_date must be on or before end_date")
    if not upstox_service.is_configured():
        raise HTTPException(status_code=503, detail="Upstox historical data is not configured")
    try:
        resolved_key, _ = upstox_service.resolve_instrument(instrument_key)
        manager = upstox_service.get_manager()
        candles, provenance = await manager.get_candles(
            resolved_key, unit, interval, start_date, end_date, include_intraday=include_intraday
        )
        return {
            "provenance": provenance.__dict__,
            "candles": [{
                "timestamp": item.timestamp.isoformat(), "open": item.open,
                "high": item.high, "low": item.low, "close": item.close,
                "volume": item.volume, "open_interest": item.open_interest,
            } for item in candles],
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        from backend.app.core.logging import logger
        logger.exception("Upstox historical data request failed")
        raise HTTPException(status_code=502, detail="Upstox historical data request failed") from exc


@router.get("/unified/candles")
async def get_unified_candles(
    instrument_key: str = Query(..., min_length=3, max_length=100),
    symbol: Optional[str] = Query(None, max_length=50),
    timeframe: str = Query("5m", pattern="^(1m|2m|3m|5m|10m|15m|30m|45m|1h|2h|3h|4h|1d|1w|1mo)$"),
    start_date: date = Query(...),
    end_date: date = Query(...),
    _: User = Depends(get_current_user),
):
    """Unified Upstox-first V3 historical + intraday endpoint for all symbols."""
    if start_date > end_date:
        raise HTTPException(status_code=400, detail="start_date must be on or before end_date")
    try:
        target = instrument_key or (symbol or "")
        candles, provenance = await upstox_service.get_candles(
            target,
            timeframe=timeframe,
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            limit=50000,
        )
        return {
            "provenance": provenance,
            "candles": [c.model_dump() for c in candles],
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        from backend.app.core.logging import logger
        logger.exception("Unified Upstox historical market-data lookup failed")
        raise HTTPException(status_code=502, detail="Unified historical market-data lookup failed") from exc


async def close_upstox_historical_client() -> None:
    await upstox_service.close()
