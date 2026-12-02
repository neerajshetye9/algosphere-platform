from typing import List
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from backend.app.config import settings
from backend.app.database import get_db
from backend.app.models.entities import Watchlist, WatchlistItem, User
from backend.app.schemas.schemas import (
    WatchlistCreate, WatchlistResponse, WatchlistItemAdd, WatchlistItemDetail
)
from backend.app.dependencies import get_current_user
from backend.app.market_data.upstox_service import upstox_service

router = APIRouter(prefix="/watchlists", tags=["Watchlists"])


def _to_response(w: Watchlist) -> WatchlistResponse:
    store = upstox_service.get_instrument_store()
    details = []
    for i in w.items:
        resolved = store.resolve(i.instrument_key or i.symbol)
        details.append(
            WatchlistItemDetail(
                symbol=i.symbol,
                instrument_key=i.instrument_key or (resolved.instrument_key if resolved else None),
                exchange=(resolved.exchange if resolved else None) or i.exchange or "NSE",
                segment=(resolved.segment if resolved else None) or i.segment or "NSE_EQ",
                instrument_type=(resolved.instrument_type if resolved else None) or "EQ",
                lot_size=int(resolved.lot_size) if resolved and resolved.lot_size else 1,
            )
        )
    return WatchlistResponse(
        id=w.id,
        name=w.name,
        symbols=[i.symbol for i in w.items],
        items=details,
        created_at=w.created_at,
    )


@router.get("", response_model=List[WatchlistResponse])
def list_watchlists(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    watchlists = db.query(Watchlist).filter(Watchlist.user_id == current_user.id).all()
    if not watchlists:
        store = upstox_service.get_instrument_store()
        default_wl = Watchlist(user_id=current_user.id, name="My Watchlist")
        db.add(default_wl)
        db.flush()
        for sym in ["NIFTY50", "BANKNIFTY", "RELIANCE", "TCS", "INFY", "HDFCBANK"]:
            resolved = store.resolve(sym)
            db.add(
                WatchlistItem(
                    watchlist_id=default_wl.id,
                    symbol=resolved.trading_symbol if resolved else sym,
                    instrument_key=resolved.instrument_key if resolved else None,
                    exchange=resolved.exchange if resolved else "NSE",
                    segment=resolved.segment if resolved else "NSE_EQ",
                )
            )
        db.commit()
        db.refresh(default_wl)
        watchlists = [default_wl]

    return [_to_response(w) for w in watchlists]


@router.post("", response_model=WatchlistResponse)
def create_watchlist(
    wl_in: WatchlistCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    store = upstox_service.get_instrument_store()
    wl = Watchlist(user_id=current_user.id, name=wl_in.name)
    db.add(wl)
    db.flush()

    for s in (wl_in.symbols or []):
        resolved = store.resolve(s)
        db.add(
            WatchlistItem(
                watchlist_id=wl.id,
                symbol=(resolved.trading_symbol if resolved and resolved.trading_symbol else s).upper(),
                instrument_key=resolved.instrument_key if resolved else (s if "|" in s else None),
                exchange=resolved.exchange if resolved else "NSE",
                segment=resolved.segment if resolved else "NSE_EQ",
            )
        )

    db.commit()
    db.refresh(wl)
    return _to_response(wl)


@router.delete("/{watchlist_id}")
def delete_watchlist(
    watchlist_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    wl = db.query(Watchlist).filter(
        Watchlist.id == watchlist_id,
        Watchlist.user_id == current_user.id
    ).first()
    if not wl:
        raise HTTPException(status_code=404, detail="Watchlist not found")
    db.delete(wl)
    db.commit()
    return {"status": "success", "message": "Watchlist deleted"}


@router.post("/{watchlist_id}/items")
def add_symbol_to_watchlist(
    watchlist_id: str,
    item_in: WatchlistItemAdd,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    wl = db.query(Watchlist).filter(
        Watchlist.id == watchlist_id,
        Watchlist.user_id == current_user.id
    ).first()
    if not wl:
        raise HTTPException(status_code=404, detail="Watchlist not found")

    store = upstox_service.get_instrument_store()
    resolved = store.resolve(item_in.instrument_key or item_in.symbol)
    sym = item_in.symbol.upper()
    inst_key = item_in.instrument_key or (resolved.instrument_key if resolved else (item_in.symbol if "|" in item_in.symbol else None))
    exch = item_in.exchange or (resolved.exchange if resolved else "NSE")
    seg = item_in.segment or (resolved.segment if resolved else "NSE_EQ")

    existing = db.query(WatchlistItem).filter(
        WatchlistItem.watchlist_id == wl.id,
        WatchlistItem.symbol == sym
    ).first()
    if not existing:
        db.add(
            WatchlistItem(
                watchlist_id=wl.id,
                symbol=sym,
                instrument_key=inst_key,
                exchange=exch,
                segment=seg,
            )
        )
        db.commit()

    return {"status": "success", "symbol": sym, "instrument_key": inst_key, "exchange": exch, "segment": seg}


@router.delete("/{watchlist_id}/items/{symbol}")
def remove_symbol_from_watchlist(
    watchlist_id: str,
    symbol: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    wl = db.query(Watchlist).filter(
        Watchlist.id == watchlist_id,
        Watchlist.user_id == current_user.id
    ).first()
    if not wl:
        raise HTTPException(status_code=404, detail="Watchlist not found")

    item = db.query(WatchlistItem).filter(
        WatchlistItem.watchlist_id == wl.id,
        WatchlistItem.symbol == symbol.upper()
    ).first()
    if item:
        db.delete(item)
        db.commit()

    return {"status": "success", "message": f"Removed {symbol}"}
