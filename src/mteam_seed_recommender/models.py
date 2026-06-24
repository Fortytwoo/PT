from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import re
from typing import Any, Iterable


BYTES_PER_GIB = 1024 ** 3
SIZE_RE = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>tib|tb|gib|gb|mib|mb|kib|kb|b)?",
    re.IGNORECASE,
)


def extract_items(payload: Any) -> list[dict[str, Any]]:
    """Extract torrent dictionaries from common API pagination shapes."""
    if isinstance(payload, list):
        out: list[dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            nested = extract_items(item)
            out.extend(nested or [item])
        return out

    if not isinstance(payload, dict):
        return []

    for key in ("data", "records", "rows", "items", "list", "content", "torrents"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            nested = extract_items(value)
            if nested:
                return nested

    return []


def get_path(data: dict[str, Any], path: str) -> Any:
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def first_value(data: dict[str, Any], paths: Iterable[str]) -> Any:
    for path in paths:
        value = get_path(data, path)
        if value is not None and value != "":
            return value
    return None


def flatten_text(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, int, float, bool)):
        return [str(value)]
    if isinstance(value, dict):
        out: list[str] = []
        for item in value.values():
            out.extend(flatten_text(item))
        return out
    if isinstance(value, list | tuple | set):
        out: list[str] = []
        for item in value:
            out.extend(flatten_text(item))
        return out
    return [str(value)]


def parse_int(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip().replace(",", "")
    match = re.search(r"-?\d+", text)
    return int(match.group(0)) if match else default


def parse_size_gb(value: Any, numeric_unit: str = "auto") -> float:
    if value is None:
        return 0.0

    if isinstance(value, bool):
        return 0.0

    if isinstance(value, int | float):
        number = float(value)
        if numeric_unit == "bytes":
            return number / BYTES_PER_GIB
        if numeric_unit == "gb":
            return number
        return number / BYTES_PER_GIB if number >= 1_000_000 else number

    text = str(value).strip().replace(",", "")
    match = SIZE_RE.search(text)
    if not match:
        return 0.0

    number = float(match.group("value"))
    parsed_unit = match.group("unit")
    if parsed_unit is None:
        if numeric_unit == "bytes" or (numeric_unit == "auto" and number >= 1_000_000):
            return number / BYTES_PER_GIB
        return number

    unit = parsed_unit.lower()
    if unit in ("tb", "tib"):
        return number * 1024
    if unit in ("gb", "gib"):
        return number
    if unit in ("mb", "mib"):
        return number / 1024
    if unit in ("kb", "kib"):
        return number / (1024 ** 2)
    if unit == "b":
        return number / BYTES_PER_GIB
    return number


def parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, int | float):
        timestamp = float(value)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        return datetime.fromtimestamp(timestamp, tz=timezone.utc)

    text = str(value).strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    for candidate in (text, text.replace(" ", "T")):
        try:
            parsed = datetime.fromisoformat(candidate)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


@dataclass(slots=True)
class TorrentCandidate:
    torrent_id: str
    name: str
    size_gb: float
    disk_cost_gb: float
    download_cost_gb: float
    download_multiplier: float
    discount_label: str
    age_weeks: float
    seeders: int
    is_official: bool
    raw: dict[str, Any] = field(repr=False)

    @property
    def time_factor(self) -> float:
        return max(0.0, 1 - 10 ** (-max(self.age_weeks, 0.0) / 4))

    @property
    def scarcity_factor(self) -> float:
        seeders = max(self.seeders, 1)
        return 1 + math.sqrt(2) * 10 ** (-(seeders - 1) / 6)

    @property
    def rarity_score(self) -> float:
        return (self.scarcity_factor - 1) / math.sqrt(2)

    @property
    def base_value(self) -> float:
        return self.time_factor * self.scarcity_factor * self.size_gb

    @property
    def official_value(self) -> float:
        if not self.is_official:
            return 0.0
        return self.time_factor * self.scarcity_factor * (self.size_gb ** 1.5)

    @property
    def base_per_gb(self) -> float:
        return self.base_value / max(self.disk_cost_gb, 0.001)

    @property
    def official_per_gb(self) -> float:
        return self.official_value / max(self.disk_cost_gb, 0.001)

    @property
    def bonus_per_download_gb(self) -> float:
        return (self.base_value + self.official_value) / max(self.download_cost_gb, 0.001)


ID_PATHS = ("id", "tid", "torrentId", "torrent.id")
NAME_PATHS = ("name", "title", "smallDescr", "subtitle", "subject", "torrent.name")
SIZE_PATHS = ("size", "sizeBytes", "torrentSize", "fileSize", "torrent.size")
SEEDER_PATHS = (
    "seeders",
    "seeder",
    "seedCount",
    "status.seeders",
    "status.seedCount",
    "torrentStatus.seeders",
    "peers.seeders",
)
CREATED_PATHS = (
    "createdDate",
    "createdAt",
    "created",
    "uploadTime",
    "time",
    "added",
    "publishedAt",
    "torrent.createdDate",
)
OFFICIAL_BOOL_PATHS = (
    "official",
    "isOfficial",
    "promotion.official",
    "status.promotionRule.official",
    "torrent.official",
)
OFFICIAL_TEXT_PATHS = (
    "type",
    "promotion.type",
    "status.pickType",
    "status.promotionRule.type",
    "status.promotionRule.name",
    "labels",
    "labelsNew",
    "tags",
    "tag",
    "badge",
    "badges",
    "discount",
)
OFFICIAL_KEYWORDS = ("official", "官方", "官種", "官种")
DISCOUNT_PATHS = (
    "status.discount",
    "discount",
    "promotion.discount",
    "status.promotionRule.discount",
    "torrent.status.discount",
)


def detect_download_multiplier(raw: dict[str, Any]) -> tuple[float, str]:
    value = first_value(raw, DISCOUNT_PATHS)
    label = str(value or "NORMAL").strip().upper()
    if not label:
        label = "NORMAL"
    if "FREE" in label:
        return 0.0, label
    if "PERCENT_50" in label or label == "P50" or "50" in label:
        return 0.5, label
    if "PERCENT_70" in label or label == "P70" or "70" in label:
        return 0.7, label
    if label == "P30" or "PERCENT_30" in label:
        return 0.3, label
    return 1.0, label


def detect_official(raw: dict[str, Any]) -> bool:
    for path in OFFICIAL_BOOL_PATHS:
        value = get_path(raw, path)
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "yes", "1"):
            return True

    for path in OFFICIAL_TEXT_PATHS:
        value = get_path(raw, path)
        for text in flatten_text(value):
            normalized = text.strip().lower()
            if any(keyword in normalized for keyword in OFFICIAL_KEYWORDS):
                return True
    return False


def normalize_candidate(
    raw: dict[str, Any],
    *,
    now: datetime | None = None,
    numeric_size_unit: str = "auto",
) -> TorrentCandidate | None:
    now = now or datetime.now(timezone.utc)
    size_gb = parse_size_gb(first_value(raw, SIZE_PATHS), numeric_size_unit)
    if size_gb <= 0:
        return None

    created = parse_datetime(first_value(raw, CREATED_PATHS))
    age_weeks = max((now - created).total_seconds() / 604800, 0.0) if created else 0.0
    torrent_id = str(first_value(raw, ID_PATHS) or "")
    if not torrent_id:
        torrent_id = str(abs(hash(str(sorted(raw.items())))))

    name = str(first_value(raw, NAME_PATHS) or torrent_id)
    seeders = max(parse_int(first_value(raw, SEEDER_PATHS), default=999999), 1)
    download_multiplier, discount_label = detect_download_multiplier(raw)
    return TorrentCandidate(
        torrent_id=torrent_id,
        name=name,
        size_gb=size_gb,
        disk_cost_gb=size_gb,
        download_cost_gb=size_gb * download_multiplier,
        download_multiplier=download_multiplier,
        discount_label=discount_label,
        age_weeks=age_weeks,
        seeders=seeders,
        is_official=detect_official(raw),
        raw=raw,
    )


def normalize_candidates(
    payload: Any,
    *,
    now: datetime | None = None,
    numeric_size_unit: str = "auto",
) -> list[TorrentCandidate]:
    candidates: list[TorrentCandidate] = []
    seen: set[str] = set()
    for raw in extract_items(payload):
        candidate = normalize_candidate(raw, now=now, numeric_size_unit=numeric_size_unit)
        if candidate is None or candidate.torrent_id in seen:
            continue
        seen.add(candidate.torrent_id)
        candidates.append(candidate)
    return candidates
