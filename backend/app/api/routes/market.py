from typing import List, Optional
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import Instrument, User
from backend.app.schemas.schemas import InstrumentSchema, Candle, MarketQuote, ReplayControlRequest
from backend.app.dependencies import get_current_user, get_current_user_optional
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.market_data.replay import replay_manager
from backend.app.indicators.engine import IndicatorEngine

router = APIRouter(prefix="/market", tags=["Market Data"])

LICENSED_DATASET_SYMBOLS = {"NIFTY", "NIFTY50", "BANKNIFTY", "SENSEX"}

DEFAULT_INSTRUMENTS = [
    {"symbol": "NIFTY50", "name": "Nifty 50 Index", "exchange": "NSE", "asset_class": "INDEX", "tick_size": 0.05, "lot_size": 50},
    {"symbol": "BANKNIFTY", "name": "Nifty Bank Index", "exchange": "NSE", "asset_class": "INDEX", "tick_size": 0.05, "lot_size": 15},
    {"symbol": "RELIANCE", "name": "Reliance Industries Ltd", "exchange": "NSE", "asset_class": "EQUITY", "tick_size": 0.05, "lot_size": 1},
    {"symbol": "TCS", "name": "Tata Consultancy Services Ltd", "exchange": "NSE", "asset_class": "EQUITY", "tick_size": 0.05, "lot_size": 1},
    {"symbol": "INFY", "name": "Infosys Ltd", "exchange": "NSE", "asset_class": "EQUITY", "tick_size": 0.05, "lot_size": 1},
    {"symbol": "HDFCBANK", "name": "HDFC Bank Ltd", "exchange": "NSE", "asset_class": "EQUITY", "tick_size": 0.05, "lot_size": 1},
    {"symbol": "AAPL", "name": "Apple Inc.", "exchange": "NASDAQ", "asset_class": "EQUITY", "tick_size": 0.01, "lot_size": 1},
    {"symbol": "TSLA", "name": "Tesla Inc.", "exchange": "NASDAQ", "asset_class": "EQUITY", "tick_size": 0.01, "lot_size": 1},
]

def seed_instruments_if_empty(db: Session):
    count = db.query(Instrument).count()
    if count == 0:
        for item in DEFAULT_INSTRUMENTS:
            inst = Instrument(**item)
            db.add(inst)
        db.commit()

@router.get("/instruments", response_model=List[InstrumentSchema])
def get_instruments(db: Session = Depends(get_db)):
    seed_instruments_if_empty(db)
    return db.query(Instrument).filter(Instrument.is_active == True).all()

@router.get("/quotes", response_model=List[MarketQuote])
def get_quotes(
    symbols: Optional[str] = Query(None, description="Comma separated symbols"),
    current_user: Optional[User] = Depends(get_current_user_optional)
):
    target_symbols = symbols.split(",") if symbols else [i["symbol"] for i in DEFAULT_INSTRUMENTS]
    quotes: List[MarketQuote] = []
    
    for s in target_symbols:
        s_clean = s.strip().upper()
        if s_clean in LICENSED_DATASET_SYMBOLS and current_user is None:
            # Skip unauthenticated access to licensed dataset
            continue
        try:
            candles = ParquetDataReader.load_candles(s_clean, limit=2)
            if candles:
                last_c = candles[-1]
                prev_c = candles[-2] if len(candles) > 1 else last_c
                chg = round(last_c.close - prev_c.close, 2)
                chg_pct = round((chg / prev_c.close) * 100.0, 2) if prev_c.close else 0.0

                quotes.append(
                    MarketQuote(
                        symbol=s_clean,
                        last_price=last_c.close,
                        open=last_c.open,
                        high=last_c.high,
                        low=last_c.low,
                        close=last_c.close,
                        change=chg,
                        change_pct=chg_pct,
                        volume=last_c.volume,
                        timestamp=last_c.timestamp,
                        is_replay=replay_manager.is_running
                    )
                )
        except Exception:
            continue
            
    return quotes

@router.get("/candles", response_model=List[Candle])
def get_candles(
    symbol: str = Query(..., description="Instrument symbol (e.g., NIFTY50)"),
    timeframe: str = Query("5m", description="Timeframe: 1m, 5m, 15m, 30m, 1h, 1d"),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    limit: Optional[int] = Query(500, description="Max candles to return"),
    current_user: Optional[User] = Depends(get_current_user_optional)
):
    sym_upper = symbol.strip().upper()
    if sym_upper in LICENSED_DATASET_SYMBOLS and current_user is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required to access licensed historical market dataset"
        )

    try:
        return ParquetDataReader.load_candles(
            symbol=sym_upper,
            start_date=start_date,
            end_date=end_date,
            timeframe=timeframe,
            limit=limit
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Dataset for symbol '{symbol}' not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/replay/control")
async def control_replay(
    req: ReplayControlRequest,
    current_user: User = Depends(get_current_user)
):
    session_id = req.session_id or f"user_{current_user.id}"
    act = req.action.lower()
    try:
        if act == "start":
            sym = req.symbol or "NIFTY50"
            spd = req.speed or 2.0
            tf = req.timeframe or "1m"
            await replay_manager.start(sym, req.start_date, spd, tf, session_id=session_id, owner_id=current_user.id)
            sess_status = replay_manager.get_status(session_id=session_id, owner_id=current_user.id)
            return {
                "status": "started",
                "session_id": session_id,
                "symbol": sym,
                "speed": spd,
                "timeframe": tf,
                "requested_start_date": sess_status.get("requested_start_date"),
                "first_replay_timestamp": sess_status.get("first_replay_timestamp"),
                "last_replay_timestamp": sess_status.get("last_replay_timestamp"),
                "total_available_candles": sess_status.get("total_available_candles"),
                "candles_loaded": sess_status.get("candles_loaded"),
                "is_truncated": sess_status.get("is_truncated"),
                "max_replay_limit": sess_status.get("max_replay_limit")
            }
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
            detail=f"Forbidden: You do not own or have permission to access replay session '{session_id}'"
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/replay/status")
async def get_replay_status(
    session_id: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user)
):
    target_session = session_id or f"user_{current_user.id}"
    try:
        return replay_manager.get_status(session_id=target_session, owner_id=current_user.id)
    except PermissionError:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: You do not own or have permission to access replay session '{target_session}'"
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
