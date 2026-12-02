import os
import glob
from typing import Dict, List, Tuple, Optional, Any, Set
from datetime import date
from backend.app.market_data.historical_dataset.manifest import ManifestManager
from backend.app.market_data.historical_dataset.schemas import DatasetSummary, ChildRootSummary
from backend.app.market_data.historical_dataset.storage import DatasetStorage
from backend.app.core.logging import logger

class DatasetConflictError(ValueError):
    """Raised when overlapping dataset roots define conflicting ownership of partitions."""
    pass


class DatasetRoot:
    def __init__(self, root_path: str, name: Optional[str] = None, storage: Optional[DatasetStorage] = None):
        self.storage = storage or DatasetStorage(root_path)
        self.root_path = self.storage.root
        self.name = name or self.storage.basename(self.root_path)
        self.manifest = ManifestManager(self.root_path, storage=self.storage)
        self._partitions_cache: Dict[str, List[Tuple[int, int]]] = {}

    def discover_underlyings(self) -> List[str]:
        found = set()
        for category in ("options", "spot", "futures"):
            cat_dir = self.storage.join(self.root_path, category)
            for dname in self.storage.list_subdirs(cat_dir):
                if dname.startswith("underlying="):
                    found.add(dname.split("=", 1)[-1].upper())
        return sorted(found)

    def discover_partitions(self, underlying: str) -> List[Tuple[int, int]]:
        u = underlying.upper()
        if u in self._partitions_cache:
            return self._partitions_cache[u]

        pattern = self.storage.join(self.root_path, "options", f"underlying={u}", "year=*", "month=*", "part.parquet")
        partitions = []
        for p in self.storage.glob_pattern(pattern):
            norm = p.replace("\\", "/")
            try:
                year_part = norm.split("year=")[1].split("/")[0]
                month_part = norm.split("month=")[1].split("/")[0]
                partitions.append((int(year_part), int(month_part)))
            except (IndexError, ValueError):
                continue
        res = sorted(set(partitions))
        self._partitions_cache[u] = res
        return res

    def get_years(self, underlying: str) -> Set[int]:
        return {y for y, _ in self.discover_partitions(underlying)}

    def has_spot(self, underlying: str) -> bool:
        u = underlying.upper()
        return self.storage.exists(self.storage.join(self.root_path, "spot", f"underlying={u}", "spot_1min.parquet"))

    def has_futures(self, underlying: str) -> bool:
        u = underlying.upper()
        return len(self.storage.glob_pattern(self.storage.join(self.root_path, "futures", f"underlying={u}", "futures_1min_*.parquet"))) > 0

    def has_options(self, underlying: str) -> bool:
        return len(self.discover_partitions(underlying)) > 0

    def get_spot_path(self, underlying: str) -> str:
        u = underlying.upper()
        return self.storage.join(self.root_path, "spot", f"underlying={u}", "spot_1min.parquet")

    def get_futures_glob(self, underlying: str) -> str:
        u = underlying.upper()
        return self.storage.join(self.root_path, "futures", f"underlying={u}", "futures_1min_*.parquet")

    def get_options_glob(self, underlying: str) -> str:
        u = underlying.upper()
        return self.storage.join(self.root_path, "options", f"underlying={u}", "year=*", "month=*", "part.parquet")


class DatasetDiscovery:
    def __init__(self, root: str, storage: Optional[DatasetStorage] = None):
        self.storage = storage or DatasetStorage(root)
        self.root = self.storage.root
        self.discovered_roots: List[DatasetRoot] = []
        self._summary_cache: Dict[str, DatasetSummary] = {}
        self._discover_roots()

    @staticmethod
    def is_valid_dataset_root(path: str, storage: Optional[DatasetStorage] = None) -> bool:
        """
        A directory is a valid dataset root if it has a valid _manifest.json,
        or contains actual Parquet data files under options, spot, or futures.
        An empty category directory alone is NOT treated as a valid dataset root.
        """
        st = storage or DatasetStorage(path)
        if not st.is_dir(st.root):
            return False
        if st.exists(st.join(st.root, "_manifest.json")):
            return True

        opt_pattern = st.join(st.root, "options", "underlying=*", "year=*", "month=*", "part.parquet")
        if len(st.glob_pattern(opt_pattern)) > 0:
            return True

        spot_pattern = st.join(st.root, "spot", "underlying=*", "spot_1min.parquet")
        if len(st.glob_pattern(spot_pattern)) > 0:
            return True

        fut_pattern = st.join(st.root, "futures", "underlying=*", "futures_1min_*.parquet")
        if len(st.glob_pattern(fut_pattern)) > 0:
            return True

        return False

    def _discover_roots(self):
        """
        Discovers either:
        1. Single root layout: self.root itself contains options/futures/spot parquet data or manifest.
        2. Parent directory layout: self.root contains subdirectories which are valid dataset roots.
        """
        if not self.storage.is_dir(self.root):
            return

        found_sub_roots: List[DatasetRoot] = []
        try:
            subdirs = self.storage.list_subdirs(self.root)
            for name in subdirs:
                if name.startswith((".", "__")) or name in ("options", "spot", "futures"):
                    continue
                sub_path = self.storage.join(self.root, name)
                sub_storage = DatasetStorage(sub_path, filesystem=self.storage.arrow_fs if self.storage.is_s3 else None)
                if self.is_valid_dataset_root(sub_path, storage=sub_storage):
                    found_sub_roots.append(DatasetRoot(sub_path, name=name, storage=sub_storage))
        except Exception as e:
            logger.warning(f"Error inspecting subdirectories in {self.root}: {e}")

        opt_p = self.storage.join(self.root, "options", "underlying=*", "year=*", "month=*", "part.parquet")
        spot_p = self.storage.join(self.root, "spot", "underlying=*", "spot_1min.parquet")
        fut_p = self.storage.join(self.root, "futures", "underlying=*", "futures_1min_*.parquet")
        root_has_direct_data = (
            len(self.storage.glob_pattern(opt_p)) > 0
            or len(self.storage.glob_pattern(spot_p)) > 0
            or len(self.storage.glob_pattern(fut_p)) > 0
            or self.storage.exists(self.storage.join(self.root, "_manifest.json"))
        )

        if found_sub_roots and not root_has_direct_data:
            self.discovered_roots = found_sub_roots
        elif found_sub_roots and root_has_direct_data:
            self.discovered_roots = [DatasetRoot(self.root, name=self.storage.basename(self.root), storage=self.storage)] + found_sub_roots
        elif root_has_direct_data:
            self.discovered_roots = [DatasetRoot(self.root, name=self.storage.basename(self.root), storage=self.storage)]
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
                    conflicts.append(f"Partition ({p[0]}, {p[1]:02d}) present in both '{seen[p]}' and '{r.name}'")
                else:
                    seen[p] = r.name
        return conflicts

    def get_root_for_year(self, underlying: str, year: int, month: Optional[int] = None) -> Optional[DatasetRoot]:
        """
        Finds the root that contains partitions for the specified year (and optional month).
        Raises DatasetConflictError if multiple roots claim ownership of the requested partition.
        """
        u = underlying.upper()
        matching_roots = []
        for r in self.get_roots_for_underlying(u):
            parts = r.discover_partitions(u)
            if month is not None:
                if (year, month) in parts:
                    matching_roots.append(r)
            else:
                if year in r.get_years(u):
                    matching_roots.append(r)

        if len(matching_roots) > 1:
            if month is not None:
                roots_str = ", ".join(r.name for r in matching_roots)
                raise DatasetConflictError(
                    f"Ambiguous partition: ({year}, {month:02d}) for '{u}' exists in multiple roots: {roots_str}. "
                    f"Conflicting roots must be resolved before querying."
                )
            return matching_roots[0]

        if matching_roots:
            return matching_roots[0]

        # Fallback by year in root directory name
        for r in self.get_roots_for_underlying(u):
            if str(year) in r.name:
                return r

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
        """
        Returns missing partitions across child roots.
        A partition missing from one child root is NOT hidden merely because
        the same partition exists in another child root.
        """
        u = underlying.upper()
        missing = set()

        for r in self.get_roots_for_underlying(u):
            if not r.manifest.is_present:
                continue

            r_present = set(r.discover_partitions(u))
            r_years = r.get_years(u)

            for p in r.manifest.data.get("partitions", []):
                if p.get("underlying", "").upper() == u:
                    year = int(p.get("year", 0))
                    month = int(p.get("month", 0))
                    k = (year, month)

                    # If this root defines or is responsible for this year, check if present on disk
                    if (not r_years) or (year in r_years) or (str(year) in r.name):
                        if k not in r_present:
                            missing.add(k)
                    else:
                        # Global catalog entry: if no root has it, it is missing from catalog
                        all_present = set(self.discover_partitions(u))
                        if k not in all_present:
                            missing.add(k)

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
        fut_files_count = sum(len(r.storage.glob_pattern(r.get_futures_glob(u))) for r in roots)

        child_summaries: List[ChildRootSummary] = []
        all_recs = []
        expected_unique_partitions: Set[Tuple[int, int]] = set()
        declared_first_dates = []
        declared_last_dates = []
        declared_months = []

        for r in roots:
            r_parts = r.discover_partitions(u)
            recs = [r.manifest.get_partition_info(u, y, m) for y, m in r_parts if r.manifest.is_present]
            recs = [rec for rec in recs if rec is not None]
            all_recs.extend(recs)

            r_first = min((rec["first_date"] for rec in recs), default=None) if recs else None
            r_last = max((rec["last_date"] for rec in recs), default=None) if recs else None

            # Collect partition catalog expectation from manifest
            if r.manifest.is_present:
                for p in r.manifest.data.get("partitions", []):
                    if p.get("underlying", "").upper() == u:
                        expected_unique_partitions.add((int(p["year"]), int(p["month"])))

                meta = r.manifest.get_underlying_metadata(u)
                if meta:
                    if "first_date" in meta and meta["first_date"]:
                        declared_first_dates.append(meta["first_date"])
                    if "last_date" in meta and meta["last_date"]:
                        declared_last_dates.append(meta["last_date"])
                    if "months" in meta and isinstance(meta["months"], int):
                        declared_months.append(meta["months"])

            child_summaries.append(
                ChildRootSummary(
                    name=r.name,
                    location=r.name,  # Relative directory identifier, privacy-hardened against absolute server paths
                    months=len(r_parts),
                    first_date=r_first,
                    last_date=r_last,
                    has_spot=r.has_spot(u),
                    has_futures=r.has_futures(u),
                    has_options=r.has_options(u)
                )
            )

        rows_here = sum(rec["rows"] for rec in all_recs) if all_recs else None
        first_date = min((rec["first_date"] for rec in all_recs), default=None) if all_recs else None
        last_date = max((rec["last_date"] for rec in all_recs), default=None) if all_recs else None

        # Determine full set metadata across all manifests
        full_set_first = min(declared_first_dates) if declared_first_dates else None
        full_set_last = max(declared_last_dates) if declared_last_dates else None

        if expected_unique_partitions:
            months_in_full = len(expected_unique_partitions)
        elif declared_months:
            months_in_full = max(declared_months)
        else:
            months_in_full = None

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
