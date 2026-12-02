"""Runtime retrieval & storage helpers for AWS SSM Parameter Store & Secrets Manager."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from backend.app.config import settings
from backend.app.core.logging import logger, redact_secrets


def token_fingerprint(token: Optional[str]) -> str:
    """Returns a non-reversible short SHA-256 fingerprint for audit logs (never the token)."""
    clean = (token or "").strip()
    if not clean:
        return "none"
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()[:10]


def load_upstox_token_from_ssm(
    param_name: Optional[str] = None,
    region: Optional[str] = None,
) -> Optional[Dict[str, str]]:
    target_param = param_name or settings.AWS_SSM_UPSTOX_TOKEN_PARAM
    target_region = region or settings.AWS_REGION
    try:
        client = boto3.client("ssm", region_name=target_region)
        resp = client.get_parameter(Name=target_param, WithDecryption=True)
        raw_val = (resp.get("Parameter") or {}).get("Value", "")
        if not raw_val:
            return None
        # Support either raw token string or structured JSON {"access_token": ..., "token_type": ..., "expires_at": ...}
        if raw_val.lstrip().startswith("{"):
            parsed = json.loads(raw_val)
            tok = str(parsed.get("access_token") or "").strip()
            if not tok:
                return None
            return {
                "access_token": tok,
                "token_type": str(parsed.get("token_type") or settings.UPSTOX_TOKEN_TYPE or "standard"),
                "expires_at": str(parsed.get("expires_at") or ""),
            }
        return {
            "access_token": raw_val.strip(),
            "token_type": settings.UPSTOX_TOKEN_TYPE or "standard",
            "expires_at": settings.UPSTOX_TOKEN_EXPIRES_AT or "",
        }
    except (NoCredentialsError, ClientError, BotoCoreError, Exception) as exc:
        logger.debug("SSM Upstox token lookup skipped/unavailable: %s", redact_secrets(str(exc)))
        return None


def save_upstox_token_to_ssm(
    access_token: str,
    *,
    token_type: str = "standard",
    expires_at: str = "",
    param_name: Optional[str] = None,
    region: Optional[str] = None,
) -> bool:
    clean = (access_token or "").strip()
    if not clean:
        raise ValueError("Upstox access token cannot be empty")
    target_param = param_name or settings.AWS_SSM_UPSTOX_TOKEN_PARAM
    target_region = region or settings.AWS_REGION
    payload = json.dumps(
        {
            "access_token": clean,
            "token_type": (token_type or "standard").strip().lower(),
            "expires_at": (expires_at or "").strip(),
        },
        separators=(",", ":"),
    )
    try:
        client = boto3.client("ssm", region_name=target_region)
        client.put_parameter(
            Name=target_param,
            Value=payload,
            Type="SecureString",
            Overwrite=True,
        )
        logger.info(
            "Updated encrypted Upstox token in SSM %s (fingerprint=%s, type=%s)",
            target_param,
            token_fingerprint(clean),
            token_type,
        )
        return True
    except (NoCredentialsError, ClientError, BotoCoreError) as exc:
        logger.error("Failed persisting Upstox token to SSM %s: %s", target_param, redact_secrets(str(exc)))
        return False


def load_app_secrets_from_secrets_manager(
    secret_id: Optional[str] = None,
    region: Optional[str] = None,
) -> Dict[str, Any]:
    target_secret = secret_id or settings.AWS_SECRETS_APP_CONFIG_ID
    target_region = region or settings.AWS_REGION
    try:
        client = boto3.client("secretsmanager", region_name=target_region)
        resp = client.get_secret_value(SecretId=target_secret)
        raw = resp.get("SecretString") or "{}"
        data = json.loads(raw)
        if not isinstance(data, dict):
            return {}
        return data
    except (NoCredentialsError, ClientError, BotoCoreError, Exception) as exc:
        logger.debug("Secrets Manager app config lookup skipped/unavailable: %s", redact_secrets(str(exc)))
        return {}


def hydrate_runtime_credentials_from_aws() -> bool:
    """
    Loads persistent application signing secrets & encrypted Upstox credentials from AWS
    when AWS_LOAD_RUNTIME_SECRETS=true. Never overwrites explicit non-empty test overrides
    unless missing or default.
    """
    if not settings.AWS_LOAD_RUNTIME_SECRETS:
        return False

    hydrated = False
    app_sec = load_app_secrets_from_secrets_manager()
    if app_sec:
        if app_sec.get("SECRET_KEY"):
            settings.SECRET_KEY = str(app_sec["SECRET_KEY"])
            hydrated = True
        if app_sec.get("INTERNAL_INGESTION_SECRET"):
            settings.INTERNAL_INGESTION_SECRET = str(app_sec["INTERNAL_INGESTION_SECRET"])
            hydrated = True
        for key_name in ("UPSTOX_API_KEY", "UPSTOX_API_SECRET", "UPSTOX_REDIRECT_URI", "UPSTOX_WEBHOOK_SECRET"):
            if app_sec.get(key_name) and not getattr(settings, key_name, ""):
                setattr(settings, key_name, str(app_sec[key_name]))
                hydrated = True

    ssm_tok = load_upstox_token_from_ssm()
    if ssm_tok and ssm_tok.get("access_token"):
        settings.UPSTOX_ACCESS_TOKEN = ssm_tok["access_token"]
        settings.UPSTOX_TOKEN_TYPE = ssm_tok.get("token_type", "standard")
        if ssm_tok.get("expires_at"):
            settings.UPSTOX_TOKEN_EXPIRES_AT = ssm_tok["expires_at"]
        hydrated = True

    if hydrated:
        logger.info("Hydrated runtime configuration securely from AWS SSM / Secrets Manager")
    return hydrated
