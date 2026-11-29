from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import Watchlist, WatchlistItem, User
from backend.app.schemas.schemas import WatchlistCreate, WatchlistUpdate, WatchlistResponse, WatchlistItemAdd
from backend.app.dependencies import get_current_user

router = APIRouter(prefix="/watchlists", tags=["Watchlists"])

@router.get("", response_model=List[WatchlistResponse])
def list_watchlists(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    watchlists = db.query(Watchlist).filter(Watchlist.user_id == current_user.id).all()
    # Create default watchlist if user has none
    if not watchlists:
        default_wl = Watchlist(user_id=current_user.id, name="Favorites")
        db.add(default_wl)
        db.flush()
        for sym in ["NIFTY50", "RELIANCE", "TCS", "AAPL"]:
            item = WatchlistItem(watchlist_id=default_wl.id, symbol=sym)
            db.add(item)
        db.commit()
        db.refresh(default_wl)
        watchlists = [default_wl]

    return [
        WatchlistResponse(
            id=w.id,
            name=w.name,
            symbols=[i.symbol for i in w.items],
            created_at=w.created_at
        )
        for w in watchlists
    ]

@router.post("", response_model=WatchlistResponse)
def create_watchlist(
    wl_in: WatchlistCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    wl = Watchlist(user_id=current_user.id, name=wl_in.name)
    db.add(wl)
    db.flush()

    for s in (wl_in.symbols or []):
        db.add(WatchlistItem(watchlist_id=wl.id, symbol=s.upper()))

    db.commit()
    db.refresh(wl)
    return WatchlistResponse(
        id=wl.id,
        name=wl.name,
        symbols=[i.symbol for i in wl.items],
        created_at=wl.created_at
    )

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

    sym = item_in.symbol.upper()
    existing = db.query(WatchlistItem).filter(
        WatchlistItem.watchlist_id == wl.id,
        WatchlistItem.symbol == sym
    ).first()
    if not existing:
        db.add(WatchlistItem(watchlist_id=wl.id, symbol=sym))
        db.commit()

    return {"status": "success", "symbol": sym}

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

    return {"status": "success", "message": f"{symbol} removed"}
