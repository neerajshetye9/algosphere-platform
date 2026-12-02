import secrets
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from backend.app.database import get_db
from backend.app.core.security import decode_access_token, verify_cognito_token
from backend.app.core.exceptions import UnauthorizedException
from backend.app.models.entities import User
from backend.app.config import settings

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


def get_current_user(
    db: Session = Depends(get_db),
    token: str = Depends(oauth2_scheme),
    authorization: str = Header(None)
) -> User:
    auth_token = token
    if not auth_token and authorization and authorization.startswith("Bearer "):
        auth_token = authorization.split(" ")[1]

    if not auth_token:
        raise UnauthorizedException("Authentication token missing")

    try:
        if settings.USE_COGNITO:
            payload = verify_cognito_token(auth_token)
            user_id = payload.get("sub") or payload.get("cognito:username")
            user = db.query(User).filter(User.id == user_id).first()
            if not user:
                # Auto-provision user record for validated Cognito sub
                user = User(
                    id=user_id,
                    email=payload.get("email", f"{user_id}@cognito.local"),
                    full_name=payload.get("name", "Cognito User"),
                    hashed_password="EXTERNAL_COGNITO_AUTH"
                )
                db.add(user)
                db.commit()
                db.refresh(user)
        else:
            payload = decode_access_token(auth_token)
            user_id = payload.get("sub")
            if not user_id:
                raise UnauthorizedException("Invalid token payload")
            user = db.query(User).filter(User.id == user_id).first()

        if not user or not user.is_active:
            raise UnauthorizedException("User not found or inactive")

        return user
    except UnauthorizedException:
        raise
    except Exception as e:
        raise UnauthorizedException(f"Invalid credentials: {str(e)}")


def get_current_user_optional(
    db: Session = Depends(get_db),
    token: str = Depends(oauth2_scheme),
    authorization: str = Header(None)
) -> User | None:
    try:
        return get_current_user(db, token, authorization)
    except Exception:
        return None


def verify_internal_worker_token(
    x_internal_token: str | None = Header(None, alias="X-Internal-Token")
) -> bool:
    """
    Enforces internal service boundary for authoritative market ingestion and tick processing.
    Uses constant-time comparison to prevent timing side-channel attacks.
    Ordinary frontend users cannot supply market ticks.
    """
    if not x_internal_token or not settings.INTERNAL_INGESTION_SECRET:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Authoritative market ticks can only be submitted by trusted internal ingestion workers"
        )
    if not secrets.compare_digest(str(x_internal_token).strip(), settings.INTERNAL_INGESTION_SECRET.strip()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Authoritative market ticks can only be submitted by trusted internal ingestion workers"
        )
    return True
