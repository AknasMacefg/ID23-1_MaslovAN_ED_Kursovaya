import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, TypedDict

from app.models.data import DataSet

VERSION_SUFFIX = re.compile(
    r"(?:[\s._-]+(?:v|ver|version)[\s._-]*\d+|[\s._-]+copy(?:[\s._-]*\d+)?|\s*\(\d+\))$",
    re.IGNORECASE,
)


class InventoryMetadata(TypedDict):
    size_bytes: int
    checksum_sha256: str
    source_created_at: datetime | None
    modified_at: datetime


def metadata_for_bytes(content: bytes, modified_at: datetime | None = None) -> InventoryMetadata:
    return {
        "size_bytes": len(content),
        "checksum_sha256": sha256(content).hexdigest(),
        "source_created_at": None,
        "modified_at": modified_at or datetime.now(timezone.utc),
    }


def metadata_for_file(path: Path) -> InventoryMetadata:
    stat = path.stat()
    birthtime = getattr(stat, "st_birthtime", None)
    digest = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "size_bytes": stat.st_size,
        "checksum_sha256": digest.hexdigest(),
        "source_created_at": (
            datetime.fromtimestamp(birthtime, timezone.utc)
            if isinstance(birthtime, (int, float))
            else None
        ),
        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc),
    }


def version_key(name: str) -> str:
    value = Path(name).stem.casefold().strip()
    previous = None
    while value != previous:
        previous = value
        value = VERSION_SUFFIX.sub("", value).strip()
    return value


def redundancy_report(
    data_sets: list[DataSet],
    inactive_days: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    current_time = now or datetime.now(timezone.utc)
    cutoff = current_time - timedelta(days=inactive_days)
    checksum_groups: dict[str, list[DataSet]] = defaultdict(list)
    version_groups: dict[str, list[DataSet]] = defaultdict(list)
    inactive: list[dict[str, Any]] = []
    for data_set in data_sets:
        if data_set.checksum_sha256:
            checksum_groups[data_set.checksum_sha256].append(data_set)
        key = version_key(data_set.file_name or data_set.name)
        if key:
            version_groups[key].append(data_set)
        last_used = data_set.last_accessed_at or data_set.created_at
        if last_used.tzinfo is None:
            last_used = last_used.replace(tzinfo=timezone.utc)
        if last_used <= cutoff:
            inactive.append(
                {"id": data_set.id, "name": data_set.name, "size_bytes": data_set.size_bytes}
            )

    duplicates = [
        {
            "checksum_sha256": checksum,
            "data_sets": [
                {"id": item.id, "name": item.name, "size_bytes": item.size_bytes}
                for item in rows
            ],
            "reclaimable_bytes": sum(item.size_bytes for item in rows[1:]),
        }
        for checksum, rows in checksum_groups.items()
        if len(rows) > 1
    ]
    versions = [
        {
            "normalized_name": key,
            "data_sets": [
                {"id": item.id, "name": item.name, "size_bytes": item.size_bytes}
                for item in rows
            ],
        }
        for key, rows in version_groups.items()
        if len(rows) > 1
        and len({item.checksum_sha256 for item in rows}) > 1
    ]
    return {
        "inactive_days": inactive_days,
        "duplicate_groups": duplicates,
        "duplicate_bytes": sum(group["reclaimable_bytes"] for group in duplicates),
        "version_groups": versions,
        "inactive_candidates": inactive,
        "inactive_bytes": sum(item["size_bytes"] for item in inactive),
    }
