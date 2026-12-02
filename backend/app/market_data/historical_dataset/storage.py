"""Unified local + S3 PyArrow/Polars storage backend for partitioned historical Parquet archives."""
from __future__ import annotations

import hashlib
import os
import posixpath
import re
from typing import Dict, List, Optional, Tuple, Union

import polars as pl
import pyarrow.dataset as ds
import pyarrow.fs as pafs
import pyarrow.parquet as pq

from backend.app.config import settings
from backend.app.core.logging import logger

_TEST_S3_FS_OVERRIDE: Optional[pafs.FileSystem] = None
_S3_FS_CACHE: Dict[Tuple[str, str], pafs.S3FileSystem] = {}


def set_test_s3_filesystem(filesystem: Optional[pafs.FileSystem]) -> None:
    """Allows tests to inject a mock/local-backed PyArrow FileSystem for s3:// URIs."""
    global _TEST_S3_FS_OVERRIDE
    _TEST_S3_FS_OVERRIDE = filesystem


def is_s3_uri(path: Optional[str]) -> bool:
    return bool(path and str(path).strip().lower().startswith("s3://"))


def strip_s3_scheme(uri: str) -> str:
    clean = str(uri).strip()
    if clean.lower().startswith("s3://"):
        return clean[5:].strip("/")
    return clean


def _get_s3_fs(region: Optional[str] = None) -> pafs.FileSystem:
    if _TEST_S3_FS_OVERRIDE is not None:
        return _TEST_S3_FS_OVERRIDE
    target_region = region or settings.AWS_REGION or "ap-south-1"
    endpoint = os.environ.get("AWS_ENDPOINT_URL", "")
    key = (target_region, endpoint)
    if key not in _S3_FS_CACHE:
        kwargs: Dict[str, str] = {"region": target_region}
        if endpoint:
            kwargs["endpoint_override"] = endpoint
        _S3_FS_CACHE[key] = pafs.S3FileSystem(**kwargs)
    return _S3_FS_CACHE[key]


class DatasetStorage:
    """Preserves exact Hive/multi-root Parquet layout seamlessly across local disk and Amazon S3."""

    def __init__(self, root: str, filesystem: Optional[pafs.FileSystem] = None):
        raw = str(root).strip()
        self.is_s3 = is_s3_uri(raw)
        if self.is_s3:
            self.root = "s3://" + strip_s3_scheme(raw)
            self._fs: pafs.FileSystem = filesystem or _get_s3_fs()
            self._base_key = strip_s3_scheme(self.root)
        else:
            self.root = os.path.abspath(raw)
            self._fs = filesystem or pafs.LocalFileSystem()
            self._base_key = self.root

    @property
    def arrow_fs(self) -> pafs.FileSystem:
        return self._fs

    def _to_fs_path(self, path_or_uri: str) -> str:
        if self.is_s3:
            if _TEST_S3_FS_OVERRIDE is not None and is_s3_uri(path_or_uri):
                # SubTreeFileSystem or LocalFileSystem in test expects relative key or mapped path
                rel = strip_s3_scheme(path_or_uri)
                return rel
            return strip_s3_scheme(path_or_uri)
        return os.path.abspath(path_or_uri)

    def join(self, base: str, *parts: str) -> str:
        clean_parts = [str(p).strip("/\\") for p in parts if str(p).strip("/\\")]
        if self.is_s3 or is_s3_uri(base):
            b = base.rstrip("/")
            return "/".join([b] + clean_parts) if clean_parts else b
        return os.path.join(base, *clean_parts)

    def basename(self, path_or_uri: str) -> str:
        return posixpath.basename(path_or_uri.replace("\\", "/").rstrip("/"))

    def exists(self, path_or_uri: str) -> bool:
        if not self.is_s3:
            return os.path.exists(path_or_uri)
        try:
            info = self._fs.get_file_info(self._to_fs_path(path_or_uri))
            return info.type != pafs.FileType.NotFound
        except Exception:
            return False

    def is_dir(self, path_or_uri: str) -> bool:
        if not self.is_s3:
            return os.path.isdir(path_or_uri)
        try:
            selector = pafs.FileSelector(self._to_fs_path(path_or_uri), allow_not_found=True, recursive=False)
            infos = self._fs.get_file_info(selector)
            if infos:
                return True
            info = self._fs.get_file_info(self._to_fs_path(path_or_uri))
            return info.type == pafs.FileType.Directory
        except Exception:
            return False

    def list_subdirs(self, dir_path: str) -> List[str]:
        if not self.is_s3:
            if not os.path.isdir(dir_path):
                return []
            return sorted(
                d for d in os.listdir(dir_path)
                if os.path.isdir(os.path.join(dir_path, d))
            )
        try:
            prefix = self._to_fs_path(dir_path).rstrip("/")
            selector = pafs.FileSelector(prefix, allow_not_found=True, recursive=False)
            infos = self._fs.get_file_info(selector)
            dirs = set()
            for info in infos:
                if info.type == pafs.FileType.Directory:
                    dirs.add(posixpath.basename(info.path.rstrip("/")))
            return sorted(dirs)
        except Exception as exc:
            logger.debug("S3 list_subdirs failed for %s: %s", dir_path, exc)
            return []

    def list_files_recursive(self, base_dir: str) -> List[Tuple[str, int]]:
        """Returns sorted (full_uri_or_path, byte_size) recursively under base_dir."""
        if not self.is_s3:
            results: List[Tuple[str, int]] = []
            if not os.path.isdir(base_dir):
                return results
            for cur_root, _, files in os.walk(base_dir):
                for fname in files:
                    full = os.path.join(cur_root, fname)
                    try:
                        sz = os.path.getsize(full)
                    except OSError:
                        sz = 0
                    results.append((full, sz))
            results.sort(key=lambda item: item[0])
            return results

        prefix = self._to_fs_path(base_dir).rstrip("/")
        try:
            selector = pafs.FileSelector(prefix, allow_not_found=True, recursive=True)
            infos = self._fs.get_file_info(selector)
        except Exception as exc:
            logger.warning("S3 recursive listing failed for %s: %s", base_dir, exc)
            return []

        results = []
        for info in infos:
            if info.type == pafs.FileType.File:
                full_uri = f"s3://{info.path.lstrip('/')}"
                results.append((full_uri, int(info.size or 0)))
        results.sort(key=lambda item: item[0])
        return results

    def glob_pattern(self, pattern: str) -> List[str]:
        """Supports '*' wildcards transparently on local paths and S3 URIs."""
        if not self.is_s3:
            import glob
            return sorted(glob.glob(pattern))

        norm_pat = strip_s3_scheme(pattern).replace("\\", "/")
        prefix_parts = []
        for seg in norm_pat.split("/"):
            if "*" in seg or "?" in seg:
                break
            prefix_parts.append(seg)
        base_prefix = "/".join(prefix_parts)
        regex_str = "^" + re.escape(norm_pat).replace(r"\*", "[^/]+").replace(r"\?", "[^/]") + "$"
        matcher = re.compile(regex_str)
        try:
            selector = pafs.FileSelector(base_prefix, allow_not_found=True, recursive=True)
            infos = self._fs.get_file_info(selector)
        except Exception:
            return []

        matched = []
        for info in infos:
            if info.type == pafs.FileType.File and matcher.match(info.path.lstrip("/")):
                matched.append(f"s3://{info.path.lstrip('/')}")
        return sorted(matched)

    def read_text(self, path_or_uri: str) -> str:
        if not self.is_s3:
            with open(path_or_uri, "r", encoding="utf-8") as f:
                return f.read()
        with self._fs.open_input_stream(self._to_fs_path(path_or_uri)) as stream:
            return stream.readall().decode("utf-8")

    def file_size(self, path_or_uri: str) -> int:
        if not self.is_s3:
            return os.path.getsize(path_or_uri)
        info = self._fs.get_file_info(self._to_fs_path(path_or_uri))
        return int(info.size or 0)

    def stream_sha256(self, path_or_uri: str, buf_size: int = 1024 * 1024) -> str:
        h = hashlib.sha256()
        if not self.is_s3:
            with open(path_or_uri, "rb") as f:
                while chunk := f.read(buf_size):
                    h.update(chunk)
            return h.hexdigest()

        with self._fs.open_input_stream(self._to_fs_path(path_or_uri)) as stream:
            while True:
                chunk = stream.read(buf_size)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()

    def open_parquet(self, path_or_uri: str) -> pq.ParquetFile:
        """Opens only Parquet footer metadata + requested row-groups via S3 range reads."""
        if not self.is_s3:
            return pq.ParquetFile(path_or_uri)
        return pq.ParquetFile(self._to_fs_path(path_or_uri), filesystem=self._fs)

    def scan_parquet(
        self,
        paths: Union[str, List[str]],
        *,
        hive_partitioning: bool = False,
    ) -> pl.LazyFrame:
        file_list = [paths] if isinstance(paths, str) else list(paths)
        if not file_list:
            return pl.LazyFrame()
        if not self.is_s3 and not is_s3_uri(file_list[0]):
            return pl.scan_parquet(file_list, hive_partitioning=hive_partitioning)

        fs_paths = [self._to_fs_path(p) for p in file_list]
        partitioning = "hive" if hive_partitioning else None
        arrow_ds = ds.dataset(fs_paths, filesystem=self._fs, format="parquet", partitioning=partitioning)
        return pl.scan_pyarrow_dataset(arrow_ds)
