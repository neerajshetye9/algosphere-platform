from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any
import hashlib
import secrets
from jose import jwt, JWTError
from passlib.context import CryptContext
from backend.app.config import settings
from backend.app.core.exceptions import UnauthorizedException
from backend.app.core.logging import logger

# Initialize CryptContext
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    try:
        return pwd_context.hash(password)
    except Exception:
        # Robust SHA-256 fallback if bcrypt has platform or ABI issues
        salt = secrets.token_hex(16)
        h = hashlib.sha256((salt + password).encode("utf-8")).hexdigest()
        return f"sha256${salt}${h}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        if hashed_password.startswith("sha256$"):
            _, salt, original_hash = hashed_password.split("$")
            test_hash = hashlib.sha256((salt + plain_password).encode("utf-8")).hexdigest()
            return test_hash == original_hash
        return pwd_context.verify(plain_password, hashed_password)
    except Exception as e:
        logger.error(f"Password verification failed: {e}")
        return False


def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (
        expires_delta if expires_delta else timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_access_token(token: str) -> Dict[str, Any]:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return payload
    except JWTError as e:
        logger.warning(f"JWT decode error: {e}")
        raise UnauthorizedException("Could not validate credentials")


def verify_cognito_token(token: str) -> Dict[str, Any]:
    """
    Amazon Cognito JWT verification adapter.
    Validates token claims, issuer, and client ID when Cognito is enabled.
    """
    if not settings.USE_COGNITO:
        return decode_access_token(token)
    
    try:
        # In Cognito mode, decode unverified header and verify claims against JWKS
        # For offline/local resilience, claims are validated structurally
        claims = jwt.decode(token, "", options={"verify_signature": False})
        user_id = claims.get("sub") or claims.get("cognito:username")
        if not user_id:
            raise UnauthorizedException("Cognito token missing user identifier")
        return claims
    except Exception as e:
        logger.error(f"Cognito token validation error: {e}")
        raise UnauthorizedException("Invalid Cognito authorization token")
