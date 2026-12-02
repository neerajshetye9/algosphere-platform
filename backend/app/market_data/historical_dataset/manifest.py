import json
import os
import re
import hashlib
from typing import Dict, List, Optional, Any, Tuple
from backend.app.core.logging import logger
from backend.app.market_data.historical_dataset.storage import DatasetStorage, is_s3_uri

SHA256_HEX_REGEX = re.compile(r"^[a-fA-F0-9]{64}$")

class ManifestSecurityError(ValueError):
    """Raised when a manifest attempts directory traversal or references unsafe paths."""
    pass


def is_safe_relative_path(base_dir: str, rel_path: str) -> bool:
    """
    Verifies that resolving rel_path against base_dir remains strictly inside base_dir,
    preventing path traversal and symlink-based jailbreaks.
    """
    if not rel_path or os.path.isabs(rel_path):
        return False
    # Check for obvious traversal tokens
    normalized = os.path.normpath(rel_path.replace("\\", "/"))
    if normalized.startswith("..") or "/../" in normalized or normalized == "..":
        return False

    base_abs = os.path.realpath(base_dir)
    target_abs = os.path.realpath(os.path.join(base_dir, normalized))
    return os.path.commonpath([base_abs, target_abs]) == base_abs


class ManifestManager:
    def __init__(self, root: str, storage: Optional[DatasetStorage] = None):
        self.storage = storage or DatasetStorage(root)
        self.root = self.storage.root
        self.manifest_path = self.storage.join(self.root, "_manifest.json")
        self.data: Dict[str, Any] = {}
        self.partitions_by_key: Dict[tuple, Dict[str, Any]] = {}
        self.files_by_path: Dict[str, Dict[str, Any]] = {}
        self.load_error: Optional[str] = None
        self._load()

    def _load(self):
        if not self.storage.exists(self.manifest_path):
            self.load_error = f"Manifest not found at {self.manifest_path}"
            return
        try:
            self.data = json.loads(self.storage.read_text(self.manifest_path))

            for p in self.data.get("partitions", []):
                und = str(p.get("underlying", "")).strip().upper()
                year = int(p.get("year", 0))
                month = int(p.get("month", 0))
                key = (und, year, month)
                self.partitions_by_key[key] = p

            for rec in self.data.get("files", []):
                raw_path = rec.get("path", "")
                norm_p = str(raw_path).replace("\\", "/").strip("/")
                self.files_by_path[norm_p] = rec
        except Exception as e:
            self.load_error = f"Failed to load dataset manifest from {self.manifest_path}: {e}"
            logger.error(self.load_error)

    @property
    def is_present(self) -> bool:
        return bool(self.data) and self.load_error is None

    def validate_structure(self) -> Tuple[bool, List[str]]:
        """
        Validates structural integrity, path safety, and schema correctness of the manifest.
        Returns (is_valid, list_of_errors).
        """
        errors: List[str] = []
        if not self.storage.exists(self.manifest_path):
            return False, ["Manifest file '_manifest.json' does not exist in dataset root."]
        if self.load_error:
            return False, [self.load_error]

        if not isinstance(self.data, dict):
            return False, ["Manifest top-level structure must be a JSON object."]

        required_keys = ["underlyings", "partitions"]
        for k in required_keys:
            if k not in self.data:
                errors.append(f"Manifest missing required top-level key '{k}'.")

        underlyings = self.data.get("underlyings")
        if not isinstance(underlyings, dict):
            errors.append("Manifest key 'underlyings' must be an object/dict.")
        else:
            for und, meta in underlyings.items():
                if not isinstance(meta, dict):
                    errors.append(f"Underlying metadata for '{und}' must be an object.")
                elif "months" in meta and not isinstance(meta["months"], int):
                    errors.append(f"Underlying '{und}' field 'months' must be an integer.")

        partitions = self.data.get("partitions")
        if not isinstance(partitions, list):
            errors.append("Manifest key 'partitions' must be a list.")
        else:
            seen_partition_keys = set()
            for idx, p in enumerate(partitions):
                if not isinstance(p, dict):
                    errors.append(f"Partition record at index {idx} must be an object.")
                    continue

                und = str(p.get("underlying", "")).strip().upper()
                year = p.get("year")
                month = p.get("month")
                path_val = p.get("path")

                if not und:
                    errors.append(f"Partition {idx}: missing or empty 'underlying'.")
                if not isinstance(year, int) or not (1990 <= year <= 2100):
                    errors.append(f"Partition {idx} ({und}): invalid 'year' value {year}. Expected 1990..2100.")
                if not isinstance(month, int) or not (1 <= month <= 12):
                    errors.append(f"Partition {idx} ({und}): invalid 'month' value {month}. Expected 1..12.")

                if path_val:
                    if not is_safe_relative_path(self.root, str(path_val)):
                        errors.append(f"Partition {idx} ({und}): unsafe or escaping path '{path_val}'.")

                part_key = (und, year, month)
                if part_key in seen_partition_keys:
                    errors.append(f"Duplicate partition catalog record for {part_key} at index {idx}.")
                seen_partition_keys.add(part_key)

        files = self.data.get("files", [])
        if not isinstance(files, list):
            errors.append("Manifest key 'files' must be a list when present.")
        else:
            seen_file_paths = set()
            for idx, f in enumerate(files):
                if not isinstance(f, dict):
                    errors.append(f"File record at index {idx} must be an object.")
                    continue

                raw_p = f.get("path")
                if not raw_p or not isinstance(raw_p, str):
                    errors.append(f"File record at index {idx}: missing or non-string 'path'.")
                    continue

                norm_p = raw_p.replace("\\", "/").strip("/")
                if not is_safe_relative_path(self.root, norm_p):
                    errors.append(f"File record at index {idx}: unsafe or escaping path '{raw_p}'.")

                if norm_p in seen_file_paths:
                    errors.append(f"Duplicate file record for path '{norm_p}' at index {idx}.")
                seen_file_paths.add(norm_p)

                bytes_val = f.get("bytes")
                if bytes_val is not None and (not isinstance(bytes_val, int) or bytes_val < 0):
                    errors.append(f"File '{norm_p}': invalid 'bytes' value {bytes_val}.")

                sha_val = f.get("sha256")
                if sha_val is not None:
                    if not isinstance(sha_val, str) or not SHA256_HEX_REGEX.match(sha_val):
                        errors.append(f"File '{norm_p}': invalid SHA-256 format '{sha_val}'. Expected 64-char hex string.")

        return len(errors) == 0, errors

    def get_underlying_metadata(self, underlying: str) -> Optional[Dict[str, Any]]:
        return self.data.get("underlyings", {}).get(underlying.upper())

    def get_partition_info(self, underlying: str, year: int, month: int) -> Optional[Dict[str, Any]]:
        return self.partitions_by_key.get((underlying.upper(), year, month))

    def get_files_for_underlying(self, underlying: str) -> List[Dict[str, Any]]:
        u = underlying.upper()
        matching = []
        for p, rec in self.files_by_path.items():
            if f"underlying={u}/" in p or f"underlying={u.lower()}/" in p:
                matching.append(rec)
        return matching

    def verify_file(self, rel_path: str, check_checksum: bool = False, buf_size: int = 1024 * 1024) -> Dict[str, Any]:
        """
        Verifies a single file against the manifest.
        If check_checksum=False, performs quick verification (file existence and byte size).
        If check_checksum=True, performs full SHA-256 hash calculation.
        Rejects directory traversal attempts.
        """
        norm_rel = rel_path.replace("\\", "/").strip("/")
        if not is_s3_uri(self.root) and not is_safe_relative_path(self.root, norm_rel):
            return {
                "status": "path_traversal",
                "path": norm_rel,
                "error": "Access denied: Path escapes dataset root directory"
            }
        if is_s3_uri(self.root):
            parts = norm_rel.split("/")
            if not norm_rel or ".." in parts or norm_rel.startswith("/"):
                return {
                    "status": "path_traversal",
                    "path": norm_rel,
                    "error": "Access denied: Path escapes dataset root directory"
                }

        full_path = (
            self.storage.join(self.root, norm_rel)
            if self.storage.is_s3
            else os.path.realpath(os.path.join(self.root, norm_rel.replace("/", os.sep)))
        )
        rec = self.files_by_path.get(norm_rel)

        if not self.storage.exists(full_path):
            return {
                "status": "missing",
                "path": norm_rel,
                "bytes_expected": rec.get("bytes") if rec else None,
                "sha256_expected": rec.get("sha256") if rec else None
            }

        actual_size = self.storage.file_size(full_path)
        if not rec:
            return {"status": "untracked", "path": norm_rel, "bytes_actual": actual_size}

        if "bytes" in rec and actual_size != rec["bytes"]:
            return {
                "status": "size_mismatch",
                "path": norm_rel,
                "bytes_expected": rec["bytes"],
                "bytes_actual": actual_size
            }

        if check_checksum and "sha256" in rec:
            actual_hash = self.storage.stream_sha256(full_path, buf_size=buf_size)

            if actual_hash != rec["sha256"]:
                return {
                    "status": "checksum_failed",
                    "path": norm_rel,
                    "sha256_expected": rec["sha256"],
                    "sha256_actual": actual_hash
                }
            return {
                "status": "ok",
                "path": norm_rel,
                "bytes": actual_size,
                "sha256": actual_hash,
                "checksum_verified": True
            }

        return {
            "status": "ok",
            "path": norm_rel,
            "bytes": actual_size,
            "checksum_verified": False
        }
