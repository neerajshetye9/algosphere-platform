import os
from typing import Optional
from backend.app.config import settings
from backend.app.market_data.historical_dataset.storage import is_s3_uri, strip_s3_scheme


def get_dataset_root() -> Optional[str]:
    """
    Returns the resolved path or S3 URI to the historical dataset root directory.
    Checks settings.HISTORICAL_DATA_ROOT first, then os.environ.
    Supports both local POSIX paths and `s3://<bucket>/<prefix>` locations.
    """
    path = settings.HISTORICAL_DATA_ROOT or os.environ.get("HISTORICAL_DATA_ROOT")
    if not path:
        return None
    raw = str(path).strip()
    if is_s3_uri(raw):
        cleaned = strip_s3_scheme(raw)
        return f"s3://{cleaned}" if cleaned else None
    expanded = os.path.abspath(os.path.expanduser(raw))
    if os.path.isdir(expanded):
        return expanded
    return None


def is_dataset_configured() -> bool:
    """Returns True if HISTORICAL_DATA_ROOT is configured and points to a valid local dir or S3 prefix."""
    return get_dataset_root() is not None
