import secrets
import time
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.logging import logger, redact_secrets
from backend.app.database import get_db
from backend.app.dependencies import get_current_user, require_superuser
from backend.app.integrations.aws_credentials import (
    load_upstox_token_from_ssm,
    save_upstox_token_to_ssm,
    token_fingerprint,
)
from backend.app.market_data.upstox_service import upstox_service
from backend.app.models.entities import AuditLog, User
from backend.app.websocket.manager import ws_manager

IST = ZoneInfo("Asia/Kolkata")
router = APIRouter(prefix="/upstox", tags=["Upstox Market Data"])


class AdminUpstoxTokenUpdate(BaseModel):
    access_token: str = Field(..., min_length=16, max_length=4096)
    token_type: str = Field(default="standard", pattern="^(standard|analytics)$")
    expires_at: str = Field(default="", max_length=64)
    persist_to_ssm: bool = Field(default=False)


class NotifierWebhookPayload(BaseModel):
    access_token: str = Field(..., min_length=16, max_length=4096)
    client_id: Optional[str] = None
    user_id: Optional[str] = None
    expires_at: Optional[str] = None


def _require_upstox_client(current_user: Optional[User] = None):
    if current_user is not None and not upstox_service.is_user_authorized_for_upstox_distribution(current_user):
        raise HTTPException(
            status_code=403,
            detail=(
                "Live Upstox distribution to additional users requires MARKET_DATA_DISTRIBUTION_AUTHORIZED=true "
                "with written provider/exchange authorization. Use synthetic/sample demo data for multi-user sessions."
            ),
        )
    if not upstox_service.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Upstox API is not configured. Configure UPSTOX_ACCESS_TOKEN via AWS SSM/env to enable Upstox market data.",
        )
    return upstox_service.get_client()


def _record_audit(db: Session, user_id: str, action: str, details: dict, ip_address: Optional[str] = None) -> None:
    try:
        db.add(
            AuditLog(
                user_id=user_id,
                action=action,
                details=details,
                ip_address=ip_address,
            )
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Failed writing audit log for %s: %s", action, redact_secrets(str(exc)))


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
    provider = upstox_service.feed_provider
    worker = upstox_service.feed_worker
    health = provider.get_health() if provider is not None else None
    return {
        "token_configured": upstox_service.is_configured(),
        "token_type": settings.UPSTOX_TOKEN_TYPE,
        "token_expires_at": settings.UPSTOX_TOKEN_EXPIRES_AT or None,
        "token_fingerprint": token_fingerprint(settings.UPSTOX_ACCESS_TOKEN),
        "token_source": upstox_service.token_source,
        "live_feed_enabled": bool(settings.UPSTOX_LIVE_FEED_ENABLED),
        "distribution_authorized": bool(settings.MARKET_DATA_DISTRIBUTION_AUTHORIZED),
        "provider": health.provider if health else settings.MARKET_DATA_PROVIDER,
        "live_feed_mode": settings.UPSTOX_MARKET_DATA_MODE,
        "feed_status": health.status if health else (worker.status if worker else ("DISABLED" if not settings.UPSTOX_LIVE_FEED_ENABLED else "NOT_RUNNING")),
        "is_leader": health.is_leader if health else getattr(worker, "is_leader", False),
        "is_stale": health.is_stale if health else (worker.is_stale(settings.UPSTOX_FEED_STALE_SECONDS) if worker and hasattr(worker, "is_stale") else False),
        "ticks_received": health.ticks_received if health else getattr(worker, "ticks_received", 0),
        "reconnect_count": health.reconnect_count if health else getattr(worker, "reconnect_count", 0),
        "auth_failure_count": health.auth_failure_count if health else getattr(worker, "auth_failure_count", 0),
        "last_tick_at": health.last_tick_at if health else (worker.last_tick_at if worker else None),
        "last_error": redact_secrets(health.last_error if health else (worker.last_error if worker else "")) or None,
        "subscribed_keys": list(health.subscribed_keys) if health else (list(worker.instrument_keys) if worker else []),
        "instrument_master_available": store.master_file.exists(),
        "instrument_master_meta": meta,
        "cached_live_quotes_count": len(upstox_service.live_quotes),
        "ws_metrics": ws_manager.get_metrics(),
        "exchange_time_epoch": exchange_epoch,
        "exchange_time_ist": datetime.fromtimestamp(exchange_epoch, IST).isoformat() if exchange_epoch else None,
        "system_time_epoch": sys_epoch,
        "clock_skew_sec": round(exchange_epoch - sys_epoch, 2) if exchange_epoch else 0.0,
        "paper_trading_only": True,
    }


@router.post("/admin/token")
async def admin_update_upstox_token(
    payload: AdminUpstoxTokenUpdate,
    request: Request,
    current_user: User = Depends(require_superuser),
    db: Session = Depends(get_db),
):
    """Authenticated, audited AWS/Admin endpoint to update Upstox token and reload feed worker."""
    ssm_saved = False
    if payload.persist_to_ssm or settings.AWS_LOAD_RUNTIME_SECRETS:
        ssm_saved = save_upstox_token_to_ssm(
            payload.access_token,
            token_type=payload.token_type,
            expires_at=payload.expires_at,
        )
    await upstox_service.reload_credentials(
        payload.access_token,
        token_type=payload.token_type,
        expires_at=payload.expires_at,
        source="admin_api",
    )
    fp = token_fingerprint(payload.access_token)
    _record_audit(
        db,
        current_user.id,
        "UPSTOX_TOKEN_UPDATED",
        {
            "token_type": settings.UPSTOX_TOKEN_TYPE,
            "persist_to_ssm": bool(ssm_saved),
            "token_fingerprint": fp,
        },
        ip_address=request.client.host if request.client else None,
    )
    return {
        "status": "reloaded",
        "token_type": settings.UPSTOX_TOKEN_TYPE,
        "token_fingerprint": fp,
        "persisted_to_ssm": ssm_saved,
        "feed_status": upstox_service.feed_worker.status if upstox_service.feed_worker else "NOT_RUNNING",
    }


@router.post("/admin/reload")
async def admin_reload_upstox_from_ssm(
    request: Request,
    current_user: User = Depends(require_superuser),
    db: Session = Depends(get_db),
):
    """Reloads Upstox token from canonical AWS SSM SecureString without echoing any secret."""
    ssm_data = load_upstox_token_from_ssm()
    if not ssm_data or not ssm_data.get("access_token"):
        raise HTTPException(
            status_code=404,
            detail=f"No Upstox token found in SSM parameter {settings.AWS_SSM_UPSTOX_TOKEN_PARAM}",
        )
    await upstox_service.reload_credentials(
        ssm_data["access_token"],
        token_type=ssm_data.get("token_type", "standard"),
        expires_at=ssm_data.get("expires_at", ""),
        source="ssm_reload",
    )
    fp = token_fingerprint(ssm_data["access_token"])
    _record_audit(
        db,
        current_user.id,
        "UPSTOX_TOKEN_RELOADED_SSM",
        {"param": settings.AWS_SSM_UPSTOX_TOKEN_PARAM, "token_fingerprint": fp},
        ip_address=request.client.host if request.client else None,
    )
    return {"status": "reloaded_from_ssm", "token_fingerprint": fp, "token_type": settings.UPSTOX_TOKEN_TYPE}


@router.post("/admin/validate-token")
async def admin_validate_upstox_token(
    _: User = Depends(require_superuser),
):
    """Validates current Upstox token (standard or analytics) against read-only APIs safely."""
    if not upstox_service.is_configured():
        return {"valid": False, "reason": "Token not configured"}
    headers = {"Authorization": f"Bearer {settings.UPSTOX_ACCESS_TOKEN}", "Accept": "application/json"}
    profile_ok = False
    ws_auth_ok = False
    history_ok = False
    user_ref = None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            prof = await client.get("https://api.upstox.com/v2/user/profile", headers=headers)
            if prof.status_code == 200:
                profile_ok = True
                data = prof.json().get("data") or {}
                user_ref = data.get("user_id")
            ws_auth = await client.get("https://api.upstox.com/v3/feed/market-data-feed/authorize", headers=headers)
            ws_auth_ok = ws_auth.status_code == 200
            hist = await client.get(
                "https://api.upstox.com/v3/historical-candle/NSE_INDEX%7CNifty%2050/days/1/2026-01-05/2026-01-01",
                headers=headers,
            )
            history_ok = hist.status_code == 200
    except Exception as exc:
        logger.warning("Upstox token capability probe error: %s", redact_secrets(str(exc)))
    return {
        "valid": bool(ws_auth_ok or history_ok or profile_ok),
        "token_type": settings.UPSTOX_TOKEN_TYPE,
        "token_fingerprint": token_fingerprint(settings.UPSTOX_ACCESS_TOKEN),
        "upstox_user_id": user_ref,
        "supported_capabilities": {
            "user_profile": profile_ok,
            "websocket_v3_authorize": ws_auth_ok,
            "historical_v3": history_ok,
        },
    }


@router.post("/notifier-webhook/{webhook_secret}")
async def upstox_notifier_webhook(
    webhook_secret: str,
    payload: NotifierWebhookPayload,
    request: Request,
    db: Session = Depends(get_db),
):
    """
    Optional approval-assisted Upstox Notifier Webhook receiver.
    Disabled unless UPSTOX_NOTIFIER_WEBHOOK_ENABLED=true and UPSTOX_WEBHOOK_SECRET is configured.
    """
    if not settings.UPSTOX_NOTIFIER_WEBHOOK_ENABLED or not settings.UPSTOX_WEBHOOK_SECRET:
        raise HTTPException(status_code=404, detail="Not found")
    if not secrets.compare_digest(webhook_secret.strip(), settings.UPSTOX_WEBHOOK_SECRET.strip()):
        raise HTTPException(status_code=403, detail="Invalid webhook verification secret")
    if settings.UPSTOX_API_KEY and payload.client_id and payload.client_id != settings.UPSTOX_API_KEY:
        raise HTTPException(status_code=400, detail="Webhook client_id does not match configured UPSTOX_API_KEY")

    if settings.AWS_LOAD_RUNTIME_SECRETS:
        save_upstox_token_to_ssm(
            payload.access_token,
            token_type="standard",
            expires_at=payload.expires_at or "",
        )
    await upstox_service.reload_credentials(
        payload.access_token,
        token_type="standard",
        expires_at=payload.expires_at or "",
        source="upstox_notifier_webhook",
    )
    fp = token_fingerprint(payload.access_token)
    _record_audit(
        db,
        "upstox-webhook",
        "UPSTOX_WEBHOOK_TOKEN_RECEIVED",
        {"token_fingerprint": fp, "upstox_user_id": payload.user_id},
        ip_address=request.client.host if request.client else None,
    )
    return {"status": "accepted", "token_fingerprint": fp}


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
    current_user: User = Depends(get_current_user),
):
    client = _require_upstox_client(current_user)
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
    current_user: User = Depends(get_current_user),
):
    """Fetches active option contracts, expiries, strikes & lot sizes via Upstox GET /v2/option/contract."""
    client = _require_upstox_client(current_user)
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
    current_user: User = Depends(get_current_user),
):
    """Fetches live Upstox Option Chain with ATM/OTM/ITM tags, OI, PCR, IV, and Option Greeks."""
    client = _require_upstox_client(current_user)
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
        logger.exception("Upstox option chain request failed")
        raise HTTPException(status_code=502, detail=f"Upstox option chain lookup failed: {redact_secrets(str(exc))}") from exc


@router.get("/candles")
async def get_upstox_candles(
    instrument_key: str = Query(..., min_length=3, max_length=100),
    unit: str = Query(..., pattern="^(minutes|hours|days|weeks|months)$"),
    interval: int = Query(..., ge=1, le=300),
    start_date: date = Query(...),
    end_date: date = Query(...),
    include_intraday: bool = Query(True),
    current_user: User = Depends(get_current_user),
):
    """Cache-first Upstox V3 history + intraday endpoint across all segments/symbols."""
    if start_date > end_date:
        raise HTTPException(status_code=400, detail="start_date must be on or before end_date")
    _require_upstox_client(current_user)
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
        raise HTTPException(status_code=400, detail=redact_secrets(str(exc))) from exc
    except Exception as exc:
        logger.exception("Upstox historical data request failed")
        raise HTTPException(status_code=502, detail="Upstox historical data request failed") from exc


@router.get("/unified/candles")
async def get_unified_candles(
    instrument_key: str = Query(..., min_length=3, max_length=100),
    symbol: Optional[str] = Query(None, max_length=50),
    timeframe: str = Query("5m", pattern="^(1m|2m|3m|5m|10m|15m|30m|45m|1h|2h|3h|4h|1d|1w|1mo)$"),
    start_date: date = Query(...),
    end_date: date = Query(...),
    current_user: User = Depends(get_current_user),
):
    """Unified Upstox-first V3 historical + intraday endpoint for all symbols."""
    if start_date > end_date:
        raise HTTPException(status_code=400, detail="start_date must be on or before end_date")
    if not upstox_service.is_user_authorized_for_upstox_distribution(current_user):
        raise HTTPException(
            status_code=403,
            detail="Live Upstox candle distribution requires MARKET_DATA_DISTRIBUTION_AUTHORIZED=true or feed-owner session.",
        )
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
        raise HTTPException(status_code=400, detail=redact_secrets(str(exc))) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=redact_secrets(str(exc))) from exc
    except Exception as exc:
        logger.exception("Unified Upstox historical market-data lookup failed")
        raise HTTPException(status_code=502, detail="Unified historical market-data lookup failed") from exc


async def close_upstox_historical_client() -> None:
    await upstox_service.close()
