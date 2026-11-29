import os
import glob
from typing import Dict, List, Tuple, Optional, Any
from functools import lru_cache
from backend.app.market_data.historical_dataset.manifest import ManifestManager
from backend.app.market_data.historical_dataset.schemas import DatasetSummary

class DatasetDiscovery:
    def __init__(self, root: str):
        self.root = root
        self.manifest = ManifestManager(root)
        self._summary_cache: Dict[str, DatasetSummary] = {}

    def discover_underlyings(self) -> List[str]:
        """Discovers all underlyings that have at least one partition or data file present."""
        found = set()
        # Check options
        for p in glob.glob(os.path.join(self.root, "options", "underlying=*")):
            name = os.path.basename(p).split("=", 1)[-1].upper()
            found.add(name)
        # Check spot
        for p in glob.glob(os.path.join(self.root, "spot", "underlying=*")):
            name = os.path.basename(p).split("=", 1)[-1].upper()
            found.add(name)
        # Check futures
        for p in glob.glob(os.path.join(self.root, "futures", "underlying=*")):
            name = os.path.basename(p).split("=", 1)[-1].upper()
            found.add(name)
        return sorted(found)

    def discover_partitions(self, underlying: str) -> List[Tuple[int, int]]:
        """Returns sorted list of (year, month) tuples present on disk for the underlying."""
        u = underlying.upper()
        pattern = os.path.join(self.root, "options", f"underlying={u}", "year=*", "month=*", "part.parquet")
        partitions = []
        for p in glob.glob(pattern):
            norm = p.replace("\\", "/")
            try:
                year_part = norm.split("year=")[1].split("/")[0]
                month_part = norm.split("month=")[1].split("/")[0]
                partitions.append((int(year_part), int(month_part)))
            except (IndexError, ValueError):
                continue
        return sorted(partitions)

    def get_missing_partitions(self, underlying: str) -> List[Tuple[int, int]]:
        """Returns (year, month) partitions documented in manifest but not present in this download."""
        if not self.manifest.is_present:
            return []
        present = set(self.discover_partitions(underlying))
        missing = []
        for p in self.manifest.data.get("partitions", []):
            if p.get("underlying", "").upper() == underlying.upper():
                key = (int(p["year"]), int(p["month"]))
                if key not in present:
                    missing.append(key)
        return sorted(missing)

    def get_summary(self, underlying: str) -> DatasetSummary:
        u = underlying.upper()
        if u in self._summary_cache:
            return self._summary_cache[u]

        parts_here = self.discover_partitions(u)
        has_options = len(parts_here) > 0
        
        spot_path = os.path.join(self.root, "spot", f"underlying={u}", "spot_1min.parquet")
        has_spot = os.path.exists(spot_path)

        fut_glob = glob.glob(os.path.join(self.root, "futures", f"underlying={u}", "futures_1min_*.parquet"))
        has_futures = len(fut_glob) > 0

        # Query manifest if available
        und_meta = self.manifest.get_underlying_metadata(u)
        recs = [self.manifest.get_partition_info(u, y, m) for y, m in parts_here]
        recs = [r for r in recs if r is not None]

        rows_here = sum(r["rows"] for r in recs) if recs else None
        first_date = min((r["first_date"] for r in recs), default=None) if recs else None
        last_date = max((r["last_date"] for r in recs), default=None) if recs else None

        months_in_full = und_meta.get("months") if und_meta else None
        full_set_first = und_meta.get("first_date") if und_meta else None
        full_set_last = und_meta.get("last_date") if und_meta else None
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
            futures_files_count=len(fut_glob)
        )
        self._summary_cache[u] = summary
        return summary
