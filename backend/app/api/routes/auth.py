from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.models.entities import User, UserPreference, VirtualPortfolio, UserChartState
from backend.app.schemas.schemas import (
    UserCreate, UserLogin, TokenResponse, UserResponse,
    UserPreferenceUpdate, UserChartStateUpdate, UserChartStateResponse
)
from backend.app.config import settings
from backend.app.core.security import hash_password, verify_password, create_access_token
from backend.app.dependencies import get_current_user

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _build_user_response(user: User, pref: UserPreference | None) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        is_superuser=bool(getattr(user, "is_superuser", False)),
        created_at=user.created_at,
        default_timeframe=pref.default_timeframe if pref else "5m",
        theme=pref.theme if pref else "dark",
        brokerage_mode=pref.brokerage_mode if (pref and pref.brokerage_mode) else "ZERODHA_STANDARD",
        custom_brokerage_flat=float(pref.custom_brokerage_flat) if (pref and pref.custom_brokerage_flat is not None) else 20.0,
        custom_brokerage_pct=float(pref.custom_brokerage_pct) if (pref and pref.custom_brokerage_pct is not None) else 0.03,
        custom_delivery_flat=float(pref.custom_delivery_flat) if (pref and pref.custom_delivery_flat is not None) else 0.0,
        custom_delivery_pct=float(pref.custom_delivery_pct) if (pref and pref.custom_delivery_pct is not None) else 0.0,
        custom_options_flat=float(pref.custom_options_flat) if (pref and pref.custom_options_flat is not None) else 20.0,
    )


@router.post("/register", response_model=TokenResponse)
def register(user_in: UserCreate, db: Session = Depends(get_db)):
    existing = db.query(User).filter(User.email == user_in.email).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email address already exists."
        )

    user = User(
        email=user_in.email,
        hashed_password=hash_password(user_in.password),
        full_name=user_in.full_name
    )
    db.add(user)
    db.flush()

    pref = UserPreference(user_id=user.id)
    portfolio = VirtualPortfolio(user_id=user.id, initial_capital=1000000.0, available_cash=1000000.0)
    db.add(pref)
    db.add(portfolio)
    db.commit()
    db.refresh(user)

    token = create_access_token({"sub": user.id, "email": user.email})
    return TokenResponse(
        access_token=token,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name
    )


@router.post("/login", response_model=TokenResponse)
def login(login_in: UserLogin, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == login_in.email).first()
    if not user or not verify_password(login_in.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password."
        )

    token = create_access_token({"sub": user.id, "email": user.email})
    return TokenResponse(
        access_token=token,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name
    )


@router.get("/config")
def get_auth_config():
    """Returns non-secret authentication and market-data governance metadata for frontend login UI."""
    return {
        "auth_mode": "cognito" if settings.USE_COGNITO else "local",
        "use_cognito": bool(settings.USE_COGNITO),
        "cognito_region": settings.COGNITO_REGION,
        "cognito_user_pool_id": settings.COGNITO_USER_POOL_ID if settings.USE_COGNITO else "",
        "cognito_app_client_id": settings.COGNITO_APP_CLIENT_ID if settings.USE_COGNITO else "",
        "cognito_domain": settings.COGNITO_DOMAIN if settings.USE_COGNITO else "",
        "market_data_distribution_authorized": bool(settings.MARKET_DATA_DISTRIBUTION_AUTHORIZED),
        "market_data_provider": settings.MARKET_DATA_PROVIDER,
    }


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pref = db.query(UserPreference).filter(UserPreference.user_id == current_user.id).first()
    return _build_user_response(current_user, pref)


@router.put("/preferences", response_model=UserResponse)
def update_preferences(
    pref_in: UserPreferenceUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    pref = db.query(UserPreference).filter(UserPreference.user_id == current_user.id).first()
    if not pref:
        pref = UserPreference(user_id=current_user.id)
        db.add(pref)

    if pref_in.default_timeframe is not None:
        pref.default_timeframe = pref_in.default_timeframe
    if pref_in.theme is not None:
        pref.theme = pref_in.theme
    if pref_in.brokerage_mode is not None:
        mode_u = pref_in.brokerage_mode.upper()
        if mode_u not in ("ZERODHA_STANDARD", "CUSTOM"):
            raise HTTPException(status_code=400, detail="brokerage_mode must be ZERODHA_STANDARD or CUSTOM")
        pref.brokerage_mode = mode_u
    if pref_in.custom_brokerage_flat is not None:
        pref.custom_brokerage_flat = pref_in.custom_brokerage_flat
    if pref_in.custom_brokerage_pct is not None:
        pref.custom_brokerage_pct = pref_in.custom_brokerage_pct
    if pref_in.custom_delivery_flat is not None:
        pref.custom_delivery_flat = pref_in.custom_delivery_flat
    if pref_in.custom_delivery_pct is not None:
        pref.custom_delivery_pct = pref_in.custom_delivery_pct
    if pref_in.custom_options_flat is not None:
        pref.custom_options_flat = pref_in.custom_options_flat

    db.commit()
    db.refresh(pref)
    return _build_user_response(current_user, pref)


@router.get("/chart-state", response_model=UserChartStateResponse)
def get_chart_state(
    instrument_key: str = Query(..., min_length=1, max_length=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Loads persisted chart timeframe, layout and drawings strictly owned by current_user."""
    state = db.query(UserChartState).filter(
        UserChartState.user_id == current_user.id,
        UserChartState.instrument_key == instrument_key.strip(),
    ).first()
    if not state:
        return UserChartStateResponse(instrument_key=instrument_key.strip(), timeframe="5m")
    return UserChartStateResponse.model_validate(state)


@router.put("/chart-state", response_model=UserChartStateResponse)
def save_chart_state(
    payload: UserChartStateUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Persists chart timeframe, layout and drawings strictly for current_user."""
    key = payload.instrument_key.strip()
    state = db.query(UserChartState).filter(
        UserChartState.user_id == current_user.id,
        UserChartState.instrument_key == key,
    ).first()
    if not state:
        state = UserChartState(
            user_id=current_user.id,
            instrument_key=key,
            timeframe=payload.timeframe,
            layout_json=payload.layout_json,
            drawings_json=payload.drawings_json,
        )
        db.add(state)
    else:
        state.timeframe = payload.timeframe
        if payload.layout_json is not None:
            state.layout_json = payload.layout_json
        if payload.drawings_json is not None:
            state.drawings_json = payload.drawings_json
    db.commit()
    db.refresh(state)
    return UserChartStateResponse.model_validate(state)
