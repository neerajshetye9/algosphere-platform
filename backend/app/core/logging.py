import logging
import re
import sys
from typing import Iterable, Optional

_AUTH_HEADER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}", re.IGNORECASE)
_QUERY_TOKEN_RE = re.compile(r"((?:access_token|token|secret|password|api_secret)=)([^&\s'\"]+)", re.IGNORECASE)
_DB_URL_PWD_RE = re.compile(r"((?:mysql|postgres|postgresql|mariadb)(?:\+\w+)?://[^:\s/]+:)([^@\s/]+)(@)", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?:\.[A-Za-z0-9_\-]*)?")


def redact_secrets(text: str, extra_secrets: Optional[Iterable[str]] = None) -> str:
    """Scrubs bearer tokens, query secrets, DB passwords, JWTs, and configured credentials."""
    if not text:
        return text
    out = _AUTH_HEADER_RE.sub(r"\1[REDACTED_TOKEN]", str(text))
    out = _QUERY_TOKEN_RE.sub(r"\1[REDACTED]", out)
    out = _DB_URL_PWD_RE.sub(r"\1[REDACTED]\3", out)
    out = _JWT_RE.sub("[REDACTED_JWT]", out)

    secrets_list = list(extra_secrets) if extra_secrets is not None else []
    if extra_secrets is None:
        try:
            from backend.app.config import settings
            secrets_list = settings.get_sensitive_values()
        except Exception:
            secrets_list = []

    for sec in secrets_list:
        if sec and sec in out:
            out = out.replace(sec, "[REDACTED_SECRET]")
    return out


class SecretRedactionFilter(logging.Filter):
    """Logging filter that strips sensitive credentials from messages, args, and tracebacks."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = redact_secrets(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
            if record.exc_text:
                record.exc_text = redact_secrets(record.exc_text)
        except Exception:
            pass
        return True


def setup_logger(name: str = "algosphere") -> logging.Logger:
    log = logging.getLogger(name)
    redaction_filter = SecretRedactionFilter()
    if not log.handlers:
        log.setLevel(logging.INFO)
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] [%(name)s]: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        handler.addFilter(redaction_filter)
        log.addHandler(handler)
    else:
        for handler in log.handlers:
            if not any(isinstance(f, SecretRedactionFilter) for f in handler.filters):
                handler.addFilter(redaction_filter)

    # Also attach redaction filter to root & uvicorn loggers so HTTP access logs never leak query tokens
    for target_name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx"):
        target = logging.getLogger(target_name)
        if not any(isinstance(f, SecretRedactionFilter) for f in target.filters):
            target.addFilter(redaction_filter)
    return log


logger = setup_logger()
