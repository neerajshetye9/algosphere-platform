import os
from typing import Optional
from backend.app.config import settings

def get_dataset_root() -> Optional[str]:
    """
    Returns the resolved path to the historical dataset root directory.
    Checks settings.HISTORICAL_DATA_ROOT first, then os.environ.
    Returns None if not configured or if directory does not exist.
    """
    path = settings.HISTORICAL_DATA_ROOT or os.environ.get("HISTORICAL_DATA_ROOT")
    if not path:
        return None
    expanded = os.path.abspath(os.path.expanduser(path))
    if os.path.isdir(expanded):
        return expanded
    return None

def is_dataset_configured() -> bool:
    """Returns True if HISTORICAL_DATA_ROOT is configured and points to a valid directory."""
    return get_dataset_root() is not None
