import json
import os
import hashlib
from typing import Dict, List, Optional, Any
from backend.app.core.logging import logger

class ManifestManager:
    def __init__(self, root: str):
        self.root = root
        self.manifest_path = os.path.join(root, "_manifest.json")
        self.data: Dict[str, Any] = {}
        self.partitions_by_key: Dict[tuple, Dict[str, Any]] = {}
        self.files_by_path: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self):
        if not os.path.exists(self.manifest_path):
            logger.warning(f"Manifest not found at {self.manifest_path}")
            return
        try:
            with open(self.manifest_path, "r", encoding="utf-8") as f:
                self.data = json.load(f)
            
            for p in self.data.get("partitions", []):
                key = (p["underlying"].upper(), int(p["year"]), int(p["month"]))
                self.partitions_by_key[key] = p

            for rec in self.data.get("files", []):
                self.files_by_path[rec["path"]] = rec
        except Exception as e:
            logger.error(f"Failed to load dataset manifest from {self.manifest_path}: {e}")

    @property
    def is_present(self) -> bool:
        return bool(self.data)

    def get_underlying_metadata(self, underlying: str) -> Optional[Dict[str, Any]]:
        return self.data.get("underlyings", {}).get(underlying.upper())

    def get_partition_info(self, underlying: str, year: int, month: int) -> Optional[Dict[str, Any]]:
        return self.partitions_by_key.get((underlying.upper(), year, month))

    def verify_file(self, rel_path: str, buf_size: int = 1024 * 1024) -> Dict[str, Any]:
        """
        Verifies a single file against the manifest.
        Returns dict with keys: 'status' ('ok', 'missing', 'size_mismatch', 'checksum_failed', 'untracked'),
        'bytes_expected', 'bytes_actual', 'sha256_expected', 'sha256_actual'.
        """
        full_path = os.path.join(self.root, rel_path.replace("/", os.sep))
        norm_rel = rel_path.replace(os.sep, "/")
        rec = self.files_by_path.get(norm_rel)

        if not os.path.exists(full_path):
            return {"status": "missing", "path": rel_path}

        actual_size = os.path.getsize(full_path)
        if not rec:
            return {"status": "untracked", "path": rel_path, "bytes_actual": actual_size}

        if actual_size != rec["bytes"]:
            return {
                "status": "size_mismatch",
                "path": rel_path,
                "bytes_expected": rec["bytes"],
                "bytes_actual": actual_size
            }

        # Compute sha256
        h = hashlib.sha256()
        with open(full_path, "rb") as f:
            while chunk := f.read(buf_size):
                h.update(chunk)
        actual_hash = h.hexdigest()

        if actual_hash != rec["sha256"]:
            return {
                "status": "checksum_failed",
                "path": rel_path,
                "sha256_expected": rec["sha256"],
                "sha256_actual": actual_hash
            }

        return {
            "status": "ok",
            "path": rel_path,
            "bytes": actual_size,
            "sha256": actual_hash
        }
