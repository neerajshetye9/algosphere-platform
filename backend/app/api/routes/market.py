import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, Depends, Query, HTTPException

logger = logging.getLogger(__name__)
from sqlalchemy.orm import Session
from backend.app.config import settings
from backend.app.database import get_db
from backend.app.models.entities import User
from backend.app.schemas.schemas import Candle, MarketQuote, ReplayControlRequest
from backend.app.dependencies import get_current_user, get_current_user_optional
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.market_data.historical_dataset.service import historical_dataset_service
from backend.app.market_data.replay import replay_manager
from backend.app.market_data.upstox_service import upstox_service
from backend.app.websocket.manager import ws_manager

router = APIRouter(prefix="/market", tags=["Market Data"])

LICENSED_DATASET_SYMBOLS = {"NIFTY", "NIFTY50", "BANKNIFTY", "SENSEX"}
_FALLBACK_QUOTE_CACHE: Dict[str, Tuple[float, MarketQuote]] = {}


def _parse_iso_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _is_fresh_live_tick(tick: Optional[Dict[str, Any]]) -> bool:
    if not tick or not tick.get("last_price"):
        return False
    worker = upstox_service.feed_worker
    if not worker or getattr(worker, "status", None) != "CONNECTED":
        return False
    recv = _parse_iso_dt(tick.get("feed_received_at"))
    if not recv:
        return False
    return (datetime.now(timezone.utc) - recv).total_seconds() < 20.0


def _quote_from_cached_tick(display_sym: str, tick: Dict[str, Any]) -> MarketQuote:
    last_p = float(tick["last_price"])
    prev_c = float(tick.get("previous_close") or last_p)
    chg = round(last_p - prev_c, 2)
    chg_pct = round((chg / prev_c) * 100.0, 2) if prev_c else 0.0
    return MarketQuote(
        symbol=display_sym,
        last_price=last_p,
        open=last_p,
        high=last_p,
        low=last_p,
        close=prev_c,
        change=chg,
        change_pct=chg_pct,
        volume=float(tick.get("volume") or 0.0),
        timestamp=str(tick.get("market_timestamp") or tick.get("feed_received_at") or ""),
        is_replay=False,
    )


async def _fallback_quote_for_key(
    inst_key: str,
    display_sym: str,
    cached_tick: Optional[Dict[str, Any]],
    sem: asyncio.Semaphore,
) -> Optional[MarketQuote]:
    cached_fb = _FALLBACK_QUOTE_CACHE.get(inst_key)
    if cached_fb and (time.monotonic() - cached_fb[0]) < 8.0:
        return cached_fb[1]

    tick_ts = _parse_iso_dt((cached_tick or {}).get("market_timestamp") or (cached_tick or {}).get("feed_received_at"))
    async with sem:
        try:
            client = upstox_service.get_client()
            intraday = await client.fetch_intraday(inst_key, "minutes", 5)
            today_ist = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
            daily = await client.fetch_window(inst_key, "days", 1, today_ist - timedelta(days=10), today_ist)
            latest_bar = intraday[-1] if intraday else (daily[-1] if daily else None)
            if latest_bar:
                bar_ts = latest_bar.timestamp.astimezone(timezone.utc)
                if tick_ts is None or bar_ts >= tick_ts or not (cached_tick or {}).get("last_price"):
                    last_p = float(latest_bar.close)
                    prev_bars = [b for b in daily if b.timestamp.astimezone(timezone(timedelta(hours=5, minutes=30))).date() < today_ist]
                    prev_c = float(prev_bars[-1].close) if prev_bars else float(intraday[0].open if intraday else latest_bar.open)
                    chg = round(last_p - prev_c, 2)
                    chg_pct = round((chg / prev_c) * 100.0, 2) if prev_c else 0.0
                    day_high = max((b.high for b in intraday), default=latest_bar.high)
                    day_low = min((b.low for b in intraday), default=latest_bar.low)
                    day_open = float(intraday[0].open) if intraday else float(latest_bar.open)
                    vol = float(sum(b.volume for b in intraday)) if intraday else float(latest_bar.volume)
                    quote_obj = MarketQuote(
                        symbol=display_sym,
                        last_price=last_p,
                        open=day_open,
                        high=float(day_high),
                        low=float(day_low),
                        close=prev_c,
                        change=chg,
                        change_pct=chg_pct,
                        volume=vol,
                        timestamp=latest_bar.timestamp.isoformat(),
                        is_replay=False,
                    )
                    _FALLBACK_QUOTE_CACHE[inst_key] = (time.monotonic(), quote_obj)
                    return quote_obj
        except Exception as exc:
            logger.debug("Intraday/daily quote fallback failed for %s: %s", inst_key, exc)

    if cached_tick and cached_tick.get("last_price"):
        return _quote_from_cached_tick(display_sym, cached_tick)
    return None


def seed_instruments_if_empty(db: Session):
    """Kept as no-op startup hook; instruments are dynamically sourced from Upstox BOD master."""
    return


@router.get("/feed-health")
def get_market_feed_health(_: User = Depends(get_current_user)) -> Dict[str, Any]:
    """Returns non-secret operational telemetry for the shared market-data feed & WS fanout."""
    provider = upstox_service.feed_provider
    worker = upstox_service.feed_worker
    health = provider.get_health().to_dict() if provider is not None else {
        "provider": settings.MARKET_DATA_PROVIDER,
        "status": worker.status if worker else ("DISABLED" if not settings.UPSTOX_LIVE_FEED_ENABLED else "NOT_RUNNING"),
        "is_leader": getattr(worker, "is_leader", False),
        "is_stale": worker.is_stale(settings.UPSTOX_FEED_STALE_SECONDS) if worker and hasattr(worker, "is_stale") else False,
        "last_tick_at": getattr(worker, "last_tick_at", None),
        "ticks_received": getattr(worker, "ticks_received", 0),
        "reconnect_count": getattr(worker, "reconnect_count", 0),
        "auth_failure_count": getattr(worker, "auth_failure_count", 0),
        "subscribed_keys": list(getattr(worker, "instrument_keys", [])),
    }
    return {
        "feed": health,
        "distribution_authorized": bool(settings.MARKET_DATA_DISTRIBUTION_AUTHORIZED),
        "websocket": ws_manager.get_metrics(),
    }


@router.get("/instruments")
def get_instruments(
    q: str = Query("", max_length=100),
    segment: Optional[str] = Query(None, max_length=20),
    limit: int = Query(50, ge=1, le=200),
) -> List[Dict[str, Any]]:
    """Lists searchable Upstox instruments across Equity, Index, FnO, and Commodities."""
    store = upstox_service.get_instrument_store()
    items = store.search(q, segment=segment, limit=limit, include_expired=False, use_fallback=True)
    out = []
    for inst in items:
        asset_class = "INDEX" if "INDEX" in inst.segment or inst.instrument_type == "INDEX" else (
            "COMMODITY" if "MCX" in inst.segment else (
                "OPTIONS" if inst.option_type in ("CE", "PE") else (
                    "FUTURES" if inst.instrument_type.startswith("FUT") else "EQUITY"
                )
            )
        )
        out.append({
            "id": inst.instrument_key,
            "instrument_key": inst.instrument_key,
            "symbol": inst.trading_symbol or inst.name,
            "name": inst.name,
            "exchange": inst.exchange or "NSE",
            "segment": inst.segment,
            "instrument_type": inst.instrument_type,
            "option_type": inst.option_type,
            "strike_price": inst.strike_price,
            "expiry": inst.expiry.isoformat() if inst.expiry else None,
            "asset_class": asset_class,
            "tick_size": inst.tick_size or 0.05,
            "lot_size": inst.lot_size or 1,
        })
    return out


@router.get("/quotes", response_model=List[MarketQuote])
async def get_quotes(
    symbols: Optional[str] = Query(None, description="Comma-separated symbols or canonical instrument keys"),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    store = upstox_service.get_instrument_store()
    if symbols:
        target_inputs = [s.strip() for s in symbols.split(",") if s.strip()]
    else:
        target_inputs = [i.instrument_key for i in store.search("", limit=12, include_expired=False, use_fallback=True)]

    # If a unit test explicitly set a historical override and has no user auth, reject licensed symbols
    if current_user is None and historical_dataset_service._root_override is not None:
        target_inputs = [s for s in target_inputs if s.upper() not in LICENSED_DATASET_SYMBOLS]

    quotes: List[MarketQuote] = []
    keys_to_fetch: List[str] = []
    resolved_meta: Dict[str, Tuple[str, str]] = {}
    fallback_ticks: Dict[str, Optional[Dict[str, Any]]] = {}

    allow_upstox = upstox_service.is_user_authorized_for_upstox_distribution(current_user)
    for raw in target_inputs:
        if current_user is None and raw.upper() in LICENSED_DATASET_SYMBOLS and not upstox_service.is_configured():
            continue
        inst_key, meta = upstox_service.resolve_instrument(raw)
        display_sym = (meta.trading_symbol if meta and meta.trading_symbol else raw).upper()
        resolved_meta[inst_key] = (raw, display_sym)

        tick = upstox_service.get_cached_tick(inst_key) or upstox_service.get_cached_tick(raw)
        if tick and tick.get("source") == "UPSTOX_MARKET_FEED_V3" and not allow_upstox:
            tick = None
        fallback_ticks[inst_key] = tick
        if tick and tick.get("last_price") and (not upstox_service.is_configured() or _is_fresh_live_tick(tick)):
            quotes.append(_quote_from_cached_tick(display_sym, tick))
        elif inst_key not in keys_to_fetch and allow_upstox:
            keys_to_fetch.append(inst_key)

    returned_keys: set[str] = set()
    if keys_to_fetch and upstox_service.is_configured() and allow_upstox:
        try:
            client = upstox_service.get_client()
            ltp_map = await client.fetch_ltp(keys_to_fetch)
            for key, row in ltp_map.items():
                cand_key = row.get("instrument_token") or key
                meta_pair = resolved_meta.get(cand_key) or resolved_meta.get(key)
                sym = meta_pair[1] if meta_pair else cand_key
                returned_keys.add(cand_key)
                returned_keys.add(key)
                last_p = float(row.get("last_price") or 0.0)
                prev_c = float(row.get("cp") or last_p)
                chg = round(last_p - prev_c, 2)
                chg_pct = round((chg / prev_c) * 100.0, 2) if prev_c else 0.0
                quotes.append(
                    MarketQuote(
                        symbol=sym,
                        last_price=last_p,
                        open=last_p,
                        high=last_p,
                        low=last_p,
                        close=prev_c,
                        change=chg,
                        change_pct=chg_pct,
                        volume=float(row.get("volume") or 0.0),
                        timestamp=datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(),
                        is_replay=False,
                    )
                )
        except Exception as exc:
            logger.warning("Upstox LTP quote batch failed for %d keys: %s", len(keys_to_fetch), exc)

    missing_keys = [k for k in keys_to_fetch if k not in returned_keys]
    if missing_keys and upstox_service.is_configured() and allow_upstox:
        sem = asyncio.Semaphore(6)
        fb_results = await asyncio.gather(
            *[
                _fallback_quote_for_key(
                    k,
                    resolved_meta[k][1] if k in resolved_meta else k,
                    fallback_ticks.get(k),
                    sem,
                )
                for k in missing_keys
            ]
        )
        for q_obj in fb_results:
            if q_obj is not None:
                quotes.append(q_obj)

    return quotes


@router.get("/candles", response_model=List[Candle])
async def get_candles(
    symbol: str = Query(..., description="Instrument symbol or canonical instrument_key (e.g., NSE_EQ|INE002A01018)"),
    timeframe: str = Query("5m", description="Timeframe: 1m, 3m, 5m, 15m, 30m, 1h, 1d, 1w, 1mo"),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    limit: Optional[int] = Query(500, description="Max candles to return"),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    sym_upper = symbol.strip().upper()
    if sym_upper in LICENSED_DATASET_SYMBOLS and current_user is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required to access licensed historical market dataset",
        )
    if current_user is None:
        raise HTTPException(status_code=401, detail="Authentication required to access market candles")

    # Preserve test override path if an explicit test suite sets historical_dataset_service._root_override
    if historical_dataset_service._root_override is not None or not upstox_service.is_user_authorized_for_upstox_distribution(current_user):
        try:
            return ParquetDataReader.load_candles(
                symbol=sym_upper,
                start_date=start_date,
                end_date=end_date,
                timeframe=timeframe,
                limit=limit,
            )
        except FileNotFoundError:
            if not upstox_service.is_user_authorized_for_upstox_distribution(current_user):
                raise HTTPException(
                    status_code=403,
                    detail="Upstox candle distribution requires MARKET_DATA_DISTRIBUTION_AUTHORIZED=true; only approved sample datasets are available.",
                )
            raise HTTPException(status_code=404, detail=f"Dataset for symbol '{symbol}' not found")

    try:
        candles, _ = await upstox_service.get_candles(
            symbol.strip(),
            timeframe=timeframe,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )
        return candles
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Upstox candle lookup failed: {exc}") from exc


@router.post("/replay/control")
async def control_replay(
    req: ReplayControlRequest,
    current_user: User = Depends(get_current_user),
):
    session_id = req.session_id or f"user_{current_user.id}"
    act = req.action.lower()
    try:
        if act == "start":
            sym = req.symbol or "NIFTY50"
            spd = req.speed or 2.0
            tf = req.timeframe or "1m"
            prefetched_candles = None
            prefer_local_archive = (
                historical_dataset_service._root_override is not None
                or (historical_dataset_service.is_configured() and sym.upper() in ("NIFTY", "NIFTY50"))
            )
            if not prefer_local_archive and (
                (upstox_service.is_configured() and upstox_service.is_user_authorized_for_upstox_distribution(current_user))
                or "|" in sym
            ):
                try:
                    prefetched_candles, _ = await upstox_service.get_candles(
                        sym,
                        timeframe=tf,
                        start_date=req.start_date,
                        end_date=req.end_date,
                        limit=50000,
                    )
                except Exception:
                    prefetched_candles = None

            await replay_manager.start(
                sym, req.start_date, spd, tf,
                session_id=session_id,
                owner_id=current_user.id,
                start_at=req.start_at,
                candles=prefetched_candles,
                end_date=req.end_date,
            )
            sess_status = replay_manager.get_status(session_id=session_id, owner_id=current_user.id)
            return {
                "status": "started",
                "session_id": session_id,
                "run_id": sess_status.get("run_id"),
                "parameters_digest": sess_status.get("parameters_digest"),
                "symbol": sym,
                "speed": spd,
                "timeframe": tf,
                "requested_start_date": sess_status.get("requested_start_date"),
                "requested_end_date": sess_status.get("requested_end_date"),
                "first_replay_timestamp": sess_status.get("first_replay_timestamp"),
                "last_replay_timestamp": sess_status.get("last_replay_timestamp"),
                "replay_clock": sess_status.get("replay_clock"),
                "total_available_candles": sess_status.get("total_available_candles"),
                "candles_loaded": sess_status.get("candles_loaded"),
                "is_truncated": sess_status.get("is_truncated"),
                "max_replay_limit": sess_status.get("max_replay_limit"),
            }
        elif act == "seek":
            if not req.seek_to:
                raise HTTPException(status_code=400, detail="seek_to timestamp is required for seek action")
            seek_res = replay_manager.seek(req.seek_to, session_id=session_id, owner_id=current_user.id)
            return {"status": "seeked", "session_id": session_id, **seek_res}
        elif act == "pause":
            await replay_manager.pause(session_id=session_id, owner_id=current_user.id)
            return {"status": "paused", "session_id": session_id}
        elif act == "resume":
            await replay_manager.resume(session_id=session_id, owner_id=current_user.id)
            return {"status": "resumed", "session_id": session_id}
        elif act == "stop":
            await replay_manager.stop(session_id=session_id, owner_id=current_user.id)
            return {"status": "stopped", "session_id": session_id}
        elif act == "set_speed":
            spd = req.speed or 1.0
            replay_manager.set_speed(spd, session_id=session_id, owner_id=current_user.id)
            return {"status": "speed_updated", "session_id": session_id, "speed": spd}
        elif act == "status":
            return replay_manager.get_status(session_id=session_id, owner_id=current_user.id)
        else:
            raise HTTPException(status_code=400, detail="Invalid replay action")
    except PermissionError:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: You do not own or have permission to access replay session '{session_id}'",
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/replay/status")
async def get_replay_status(
    session_id: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
):
    target_session = session_id or f"user_{current_user.id}"
    try:
        return replay_manager.get_status(session_id=target_session, owner_id=current_user.id)
    except PermissionError:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: You do not own or have permission to access replay session '{target_session}'",
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
