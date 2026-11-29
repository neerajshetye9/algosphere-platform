import os
import glob
from typing import Dict, List, Tuple, Optional, Any, Set
from datetime import date
from functools import lru_cache
from backend.app.market_data.historical_dataset.manifest import ManifestManager
from backend.app.market_data.historical_dataset.schemas import DatasetSummary, ChildRootSummary
from backend.app.core.logging import logger

class DatasetRoot:
    def __init__(self, root_path: str, name: Optional[str] = None):
        self.root_path = os.path.abspath(root_path)
        self.name = name or os.path.basename(self.root_path)
        self.manifest = ManifestManager(self.root_path)
        self._partitions_cache: Dict[str, List[Tuple[int, int]]] = {}

    def discover_underlyings(self) -> List[str]:
        found = set()
        for p in glob.glob(os.path.join(self.root_path, "options", "underlying=*")):
            found.add(os.path.basename(p).split("=", 1)[-1].upper())
        for p in glob.glob(os.path.join(self.root_path, "spot", "underlying=*")):
            found.add(os.path.basename(p).split("=", 1)[-1].upper())
        for p in glob.glob(os.path.join(self.root_path, "futures", "underlying=*")):
            found.add(os.path.basename(p).split("=", 1)[-1].upper())
        return sorted(found)

    def discover_partitions(self, underlying: str) -> List[Tuple[int, int]]:
        u = underlying.upper()
        if u in self._partitions_cache:
            return self._partitions_cache[u]

        pattern = os.path.join(self.root_path, "options", f"underlying={u}", "year=*", "month=*", "part.parquet")
        partitions = []
        for p in glob.glob(pattern):
            norm = p.replace("\\", "/")
            try:
                year_part = norm.split("year=")[1].split("/")[0]
                month_part = norm.split("month=")[1].split("/")[0]
                partitions.append((int(year_part), int(month_part)))
            except (IndexError, ValueError):
                continue
        res = sorted(partitions)
        self._partitions_cache[u] = res
        return res

    def get_years(self, underlying: str) -> Set[int]:
        return {y for y, _ in self.discover_partitions(underlying)}

    def has_spot(self, underlying: str) -> bool:
        u = underlying.upper()
        return os.path.exists(os.path.join(self.root_path, "spot", f"underlying={u}", "spot_1min.parquet"))

    def has_futures(self, underlying: str) -> bool:
        u = underlying.upper()
        return len(glob.glob(os.path.join(self.root_path, "futures", f"underlying={u}", "futures_1min_*.parquet"))) > 0

    def has_options(self, underlying: str) -> bool:
        return len(self.discover_partitions(underlying)) > 0

    def get_spot_path(self, underlying: str) -> str:
        u = underlying.upper()
        return os.path.join(self.root_path, "spot", f"underlying={u}", "spot_1min.parquet")

    def get_futures_glob(self, underlying: str) -> str:
        u = underlying.upper()
        return os.path.join(self.root_path, "futures", f"underlying={u}", "futures_1min_*.parquet")

    def get_options_glob(self, underlying: str) -> str:
        u = underlying.upper()
        return os.path.join(self.root_path, "options", f"underlying={u}", "year=*", "month=*", "part.parquet")


class DatasetDiscovery:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.discovered_roots: List[DatasetRoot] = []
        self._summary_cache: Dict[str, DatasetSummary] = {}
        self._discover_roots()

    @staticmethod
    def is_valid_dataset_root(path: str) -> bool:
        """
        A directory is a valid dataset root if it has _manifest.json,
        or options/spot/futures underlying directories.
        """
        if not os.path.isdir(path):
            return False
        if os.path.exists(os.path.join(path, "_manifest.json")):
            return True
        for cat in ("options", "spot", "futures"):
            if os.path.isdir(os.path.join(path, cat)):
                return True
        return False

    def _discover_roots(self):
        """
        Discovers either:
        1. Single root layout: self.root itself contains options/futures/spot or manifest.
        2. Parent directory layout: self.root contains subdirectories which are dataset roots.
        """
        if not os.path.isdir(self.root):
            return

        # Check subdirectories first
        found_sub_roots: List[DatasetRoot] = []
        try:
            subdirs = sorted(os.listdir(self.root))
            for name in subdirs:
                sub_path = os.path.join(self.root, name)
                if os.path.isdir(sub_path) and not name.startswith((".", "__")):
                    if self.is_valid_dataset_root(sub_path):
                        found_sub_roots.append(DatasetRoot(sub_path, name=name))
        except Exception as e:
            logger.warning(f"Error inspecting subdirectories in {self.root}: {e}")

        # Check self.root itself
        root_has_data = (
            os.path.exists(os.path.join(self.root, "options"))
            or os.path.exists(os.path.join(self.root, "spot"))
            or os.path.exists(os.path.join(self.root, "futures"))
        )

        if found_sub_roots and not root_has_data:
            # Pure parent-directory layout containing child roots
            self.discovered_roots = found_sub_roots
        elif found_sub_roots and root_has_data:
            # Root itself and subdirectories both qualify
            self.discovered_roots = [DatasetRoot(self.root, name=os.path.basename(self.root))] + found_sub_roots
        elif self.is_valid_dataset_root(self.root):
            # Legacy single-root layout
            self.discovered_roots = [DatasetRoot(self.root, name=os.path.basename(self.root))]
        else:
            self.discovered_roots = []

    @property
    def is_multi_root(self) -> bool:
        return len(self.discovered_roots) > 1

    @property
    def primary_manifest(self) -> Optional[ManifestManager]:
        """Returns the first root with a valid manifest, or None."""
        for r in self.discovered_roots:
            if r.manifest.is_present:
                return r.manifest
        return None

    def discover_underlyings(self) -> List[str]:
        found = set()
        for r in self.discovered_roots:
            found.update(r.discover_underlyings())
        return sorted(found)

    def get_roots_for_underlying(self, underlying: str) -> List[DatasetRoot]:
        u = underlying.upper()
        matching = []
        for r in self.discovered_roots:
            if u in r.discover_underlyings():
                matching.append(r)
        return matching

    def discover_partitions(self, underlying: str) -> List[Tuple[int, int]]:
        u = underlying.upper()
        parts = set()
        for r in self.get_roots_for_underlying(u):
            parts.update(r.discover_partitions(u))
        return sorted(parts)

    def detect_conflicts(self, underlying: str) -> List[str]:
        """Detects if multiple roots claim the exact same (underlying, year, month) partition."""
        u = underlying.upper()
        seen: Dict[Tuple[int, int], str] = {}
        conflicts = []
        for r in self.get_roots_for_underlying(u):
            for p in r.discover_partitions(u):
                if p in seen:
                    conflicts.append(f"Partition {p} present in both '{seen[p]}' and '{r.name}'")
                else:
                    seen[p] = r.name
        return conflicts

    def get_root_for_year(self, underlying: str, year: int) -> Optional[DatasetRoot]:
        """Finds the root that contains partitions for the specified year."""
        u = underlying.upper()
        for r in self.get_roots_for_underlying(u):
            if year in r.get_years(u):
                return r
        # Fallback: check if root has any files for that year
        for r in self.get_roots_for_underlying(u):
            if str(year) in r.name:
                return r
        # Default to first root if any
        roots = self.get_roots_for_underlying(u)
        return roots[0] if roots else None

    def get_roots_for_date_range(
        self,
        underlying: str,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None
    ) -> List[DatasetRoot]:
        """Returns only the roots overlapping with the given date range."""
        roots = self.get_roots_for_underlying(underlying)
        if not start_date and not end_date:
            return roots

        s_year = start_date.year if start_date else None
        e_year = end_date.year if end_date else None

        matched = []
        for r in roots:
            years = r.get_years(underlying)
            if not years:
                # If root has spot/futures but no options, include it
                matched.append(r)
                continue
            if s_year and e_year:
                if any(s_year <= y <= e_year for y in years):
                    matched.append(r)
            elif s_year:
                if any(y >= s_year for y in years):
                    matched.append(r)
            elif e_year:
                if any(y <= e_year for y in years):
                    matched.append(r)
            else:
                matched.append(r)

        return matched if matched else roots

    def get_missing_partitions(self, underlying: str) -> List[Tuple[int, int]]:
        """Returns missing partitions across all discovered manifests."""
        u = underlying.upper()
        present = set(self.discover_partitions(u))
        missing = []
        checked_keys = set()
        for r in self.get_roots_for_underlying(u):
            if not r.manifest.is_present:
                continue
            for p in r.manifest.data.get("partitions", []):
                if p.get("underlying", "").upper() == u:
                    k = (int(p["year"]), int(p["month"]))
                    if k not in present and k not in checked_keys:
                        missing.append(k)
                        checked_keys.add(k)
        return sorted(missing)

    def get_summary(self, underlying: str) -> DatasetSummary:
        u = underlying.upper()
        if u in self._summary_cache:
            return self._summary_cache[u]

        roots = self.get_roots_for_underlying(u)
        parts_here = self.discover_partitions(u)
        has_options = len(parts_here) > 0
        has_spot = any(r.has_spot(u) for r in roots)
        has_futures = any(r.has_futures(u) for r in roots)
        fut_files_count = sum(len(glob.glob(r.get_futures_glob(u))) for r in roots)

        child_summaries: List[ChildRootSummary] = []
        all_recs = []
        months_in_full = None
        full_set_first = None
        full_set_last = None

        for r in roots:
            r_parts = r.discover_partitions(u)
            recs = [r.manifest.get_partition_info(u, y, m) for y, m in r_parts if r.manifest.is_present]
            recs = [rec for rec in recs if rec is not None]
            all_recs.extend(recs)

            r_first = min((rec["first_date"] for rec in recs), default=None) if recs else None
            r_last = max((rec["last_date"] for rec in recs), default=None) if recs else None

            child_summaries.append(
                ChildRootSummary(
                    name=r.name,
                    path=r.root_path,
                    months=len(r_parts),
                    first_date=r_first,
                    last_date=r_last,
                    has_spot=r.has_spot(u),
                    has_futures=r.has_futures(u),
                    has_options=r.has_options(u)
                )
            )

            # Metadata from manifest
            meta = r.manifest.get_underlying_metadata(u)
            if meta:
                months_in_full = meta.get("months")
                full_set_first = meta.get("first_date")
                full_set_last = meta.get("last_date")

        rows_here = sum(rec["rows"] for rec in all_recs) if all_recs else None
        first_date = min((rec["first_date"] for rec in all_recs), default=None) if all_recs else None
        last_date = max((rec["last_date"] for rec in all_recs), default=None) if all_recs else None
        complete = (len(parts_here) == months_in_full) if months_in_full else False

        summary = DatasetSummary(
            underlying=u,
            months_here=len(parts_here),
            months_in_full_set=months_in_full,
            rows_here=rows_here,
            first_date=first_date,
            last_date=last_date,
            full_set_first=full_set_first,
            full_set_last=full_set_last,
            complete=complete,
            has_spot=has_spot,
            has_futures=has_futures,
            has_options=has_options,
            futures_files_count=fut_files_count,
            discovered_roots_count=len(roots),
            child_roots=child_summaries
        )
        self._summary_cache[u] = summary
        return summary
