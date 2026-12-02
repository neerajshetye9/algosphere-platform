import time
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any
import hashlib
import secrets
import json
import urllib.request
from jose import jwt, JWTError, jwk
from passlib.context import CryptContext
from backend.app.config import settings
from backend.app.core.exceptions import UnauthorizedException
from backend.app.core.logging import logger

# Initialize CryptContext
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# In-memory JWKS cache with expiration
_jwks_cache: Dict[str, Any] = {"keys": {}, "expires_at": 0}


def hash_password(password: str) -> str:
    try:
        return pwd_context.hash(password)
    except Exception as e:
        logger.error(f"Password hashing service failure: {e}")
        raise RuntimeError("Password hashing service unavailable. Operation failed closed.") from e


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not plain_password or not hashed_password:
        return False
    try:
        if hashed_password.startswith("sha256$"):
            # Legacy backward compatibility check for existing accounts; never generates new SHA-256
            parts = hashed_password.split("$")
            if len(parts) == 3:
                salt = parts[1]
                original_hash = parts[2]
                test_hash = hashlib.sha256((salt + plain_password).encode("utf-8")).hexdigest()
                return secrets.compare_digest(test_hash, original_hash)
            return False
        return pwd_context.verify(plain_password, hashed_password)
    except Exception as e:
        logger.error(f"Password verification error: {e}")
        return False


def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (
        expires_delta if expires_delta else timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_access_token(token: str) -> Dict[str, Any]:
    """
    Decodes and cryptographically verifies local development tokens.
    Rejects forged, tampered, or expired tokens.
    """
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        if not payload.get("sub"):
            raise UnauthorizedException("Token missing subject identifier")
        return payload
    except JWTError as e:
        logger.warning(f"JWT decode error: {e}")
        raise UnauthorizedException("Could not validate credentials: " + str(e))


def _fetch_cognito_jwks(user_pool_id: str, region: str, force_refresh: bool = False) -> Dict[str, Any]:
    """
    Retrieves and caches Amazon Cognito User Pool JWKS with TTL support.
    """
    global _jwks_cache
    now = time.time()
    if not force_refresh and _jwks_cache["expires_at"] > now and _jwks_cache["keys"]:
        return _jwks_cache["keys"]

    jwks_url = f"https://cognito-idp.{region}.amazonaws.com/{user_pool_id}/.well-known/jwks.json"
    try:
        req = urllib.request.Request(jwks_url, headers={"User-Agent": "AlgoSphere-Backend"})
        with urllib.request.urlopen(req, timeout=5) as response:
            data = json.loads(response.read().decode("utf-8"))
            keys_dict = {key["kid"]: key for key in data.get("keys", [])}
            _jwks_cache = {
                "keys": keys_dict,
                "expires_at": now + 3600  # Cache for 1 hour
            }
            logger.info(f"Loaded {len(keys_dict)} keys from Cognito JWKS ({user_pool_id})")
            return keys_dict
    except Exception as e:
        logger.error(f"Failed to fetch Cognito JWKS from {jwks_url}: {e}")
        raise UnauthorizedException("Authentication service unavailable: unable to fetch public JWKS")


def verify_cognito_token(token: str, jwks_keys: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Amazon Cognito JWT verification adapter.
    Performs complete cryptographic verification:
    1. Extracts 'kid' from unverified JWT header.
    2. Matches 'kid' against Cognito User Pool JWKS.
    3. Verifies RSA signature with RS256 algorithm.
    4. Validates issuer (iss).
    5. Validates expiration (exp) and not before (nbf).
    6. Validates token_use ('id' or 'access').
    7. Validates audience / client_id matching settings.COGNITO_APP_CLIENT_ID.
    """
    if not settings.USE_COGNITO:
        return decode_access_token(token)

    if not settings.COGNITO_USER_POOL_ID or not settings.COGNITO_APP_CLIENT_ID:
        raise UnauthorizedException("Cognito authentication not configured on server")

    expected_issuer = f"https://cognito-idp.{settings.COGNITO_REGION}.amazonaws.com/{settings.COGNITO_USER_POOL_ID}"

    try:
        # Step 1: Extract header to obtain key ID
        headers = jwt.get_unverified_header(token)
    except Exception as e:
        raise UnauthorizedException(f"Invalid token format: {e}")

    kid = headers.get("kid")
    if not kid:
        raise UnauthorizedException("Token missing 'kid' in header")

    # Step 2: Retrieve matching key from JWKS
    if jwks_keys is None:
        keys = _fetch_cognito_jwks(settings.COGNITO_USER_POOL_ID, settings.COGNITO_REGION)
        if kid not in keys:
            # Refresh cache once in case of key rotation
            keys = _fetch_cognito_jwks(settings.COGNITO_USER_POOL_ID, settings.COGNITO_REGION, force_refresh=True)
    else:
        keys = jwks_keys

    key_data = keys.get(kid)
    if not key_data:
        raise UnauthorizedException(f"Public key for kid '{kid}' not found in Cognito JWKS")

    # Step 3: Cryptographically verify signature and standard claims
    try:
        payload = jwt.decode(
            token,
            key_data,
            algorithms=["RS256"],
            issuer=expected_issuer,
            options={"verify_aud": False}  # We perform custom token_use aware audience check below
        )
    except JWTError as e:
        logger.warning(f"Cognito token cryptographic validation failed: {e}")
        raise UnauthorizedException(f"Invalid token signature or expired: {e}")

    # Step 4: Validate token_use and audience/client_id
    token_use = payload.get("token_use")
    if token_use not in ["id", "access"]:
        raise UnauthorizedException(f"Invalid token_use: '{token_use}'. Expected 'id' or 'access'")

    app_client_id = settings.COGNITO_APP_CLIENT_ID
    if token_use == "id":
        aud = payload.get("aud")
        if aud != app_client_id:
            raise UnauthorizedException(f"Token audience '{aud}' does not match expected client '{app_client_id}'")
    elif token_use == "access":
        cid = payload.get("client_id")
        if cid != app_client_id:
            raise UnauthorizedException(f"Token client_id '{cid}' does not match expected client '{app_client_id}'")

    # Step 5: Validate subject (user ID)
    user_id = payload.get("sub")
    if not user_id:
        raise UnauthorizedException("Cognito token missing subject ('sub') claim")

    return payload
