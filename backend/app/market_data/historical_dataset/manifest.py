import json
import os
import hashlib
from typing import Dict, List, Optional, Any, Tuple
from backend.app.core.logging import logger

class ManifestManager:
    def __init__(self, root: str):
        self.root = root
        self.manifest_path = os.path.join(root, "_manifest.json")
        self.data: Dict[str, Any] = {}
        self.partitions_by_key: Dict[tuple, Dict[str, Any]] = {}
        self.files_by_path: Dict[str, Dict[str, Any]] = {}
        self.load_error: Optional[str] = None
        self._load()

    def _load(self):
        if not os.path.exists(self.manifest_path):
            self.load_error = f"Manifest not found at {self.manifest_path}"
            return
        try:
            with open(self.manifest_path, "r", encoding="utf-8") as f:
                self.data = json.load(f)
            
            for p in self.data.get("partitions", []):
                key = (p.get("underlying", "").upper(), int(p.get("year", 0)), int(p.get("month", 0)))
                self.partitions_by_key[key] = p

            for rec in self.data.get("files", []):
                norm_p = rec.get("path", "").replace("\\", "/")
                self.files_by_path[norm_p] = rec
        except Exception as e:
            self.load_error = f"Failed to load dataset manifest from {self.manifest_path}: {e}"
            logger.error(self.load_error)

    @property
    def is_present(self) -> bool:
        return bool(self.data) and self.load_error is None

    def validate_structure(self) -> Tuple[bool, List[str]]:
        """
        Validates structural integrity of the manifest.
        Returns (is_valid, list_of_errors).
        """
        errors = []
        if not os.path.exists(self.manifest_path):
            return False, ["Manifest file '_manifest.json' does not exist in dataset root."]
        if self.load_error:
            return False, [self.load_error]

        required_keys = ["underlyings", "partitions"]
        for k in required_keys:
            if k not in self.data:
                errors.append(f"Manifest missing required top-level key '{k}'.")

        if not isinstance(self.data.get("underlyings"), dict):
            errors.append("Manifest key 'underlyings' must be an object/dict.")
        if not isinstance(self.data.get("partitions"), list):
            errors.append("Manifest key 'partitions' must be a list.")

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

    def verify_file(self, rel_path: str, buf_size: int = 1024 * 1024) -> Dict[str, Any]:
        """
        Verifies a single file against the manifest.
        Returns dict with keys: 'status' ('ok', 'missing', 'size_mismatch', 'checksum_failed', 'untracked'),
        'bytes_expected', 'bytes_actual', 'sha256_expected', 'sha256_actual'.
        """
        norm_rel = rel_path.replace("\\", "/").strip("/")
        full_path = os.path.join(self.root, norm_rel.replace("/", os.sep))
        rec = self.files_by_path.get(norm_rel)

        if not os.path.exists(full_path):
            return {
                "status": "missing",
                "path": norm_rel,
                "bytes_expected": rec.get("bytes") if rec else None,
                "sha256_expected": rec.get("sha256") if rec else None
            }

        actual_size = os.path.getsize(full_path)
        if not rec:
            return {"status": "untracked", "path": norm_rel, "bytes_actual": actual_size}

        if "bytes" in rec and actual_size != rec["bytes"]:
            return {
                "status": "size_mismatch",
                "path": norm_rel,
                "bytes_expected": rec["bytes"],
                "bytes_actual": actual_size
            }

        if "sha256" in rec:
            h = hashlib.sha256()
            with open(full_path, "rb") as f:
                while chunk := f.read(buf_size):
                    h.update(chunk)
            actual_hash = h.hexdigest()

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
                "sha256": actual_hash
            }

        return {
            "status": "ok",
            "path": norm_rel,
            "bytes": actual_size
        }
