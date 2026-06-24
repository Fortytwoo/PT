from __future__ import annotations

from dataclasses import dataclass
import math

from .models import TorrentCandidate


@dataclass(frozen=True, slots=True)
class Weights:
    base: float = 0.45
    official: float = 0.30
    rarity: float = 0.05
    age: float = 0.05
    disk: float = 0.05
    download: float = 0.10

    def normalized(self) -> "Weights":
        total = self.base + self.official + self.rarity + self.age + self.disk + self.download
        if total <= 0:
            raise ValueError("At least one weight must be positive")
        return Weights(
            base=self.base / total,
            official=self.official / total,
            rarity=self.rarity / total,
            age=self.age / total,
            disk=self.disk / total,
            download=self.download / total,
        )


@dataclass(slots=True)
class ScoredCandidate:
    candidate: TorrentCandidate
    top50_score: float
    outside_score: float
    base_score: float
    official_score: float
    disk_score: float
    download_score: float
    zone: str = "REJECT"
    rank: int | None = None

    def as_dict(self) -> dict[str, object]:
        c = self.candidate
        return {
            "rank": self.rank,
            "zone": self.zone,
            "id": c.torrent_id,
            "name": c.name,
            "official": c.is_official,
            "size_gb": round(c.size_gb, 3),
            "disk_cost_gb": round(c.disk_cost_gb, 3),
            "download_cost_gb": round(c.download_cost_gb, 3),
            "download_multiplier": round(c.download_multiplier, 3),
            "discount_label": c.discount_label,
            "seeders": c.seeders,
            "age_weeks": round(c.age_weeks, 2),
            "top50_score": round(self.top50_score, 6),
            "outside_score": round(self.outside_score, 6),
            "download_score": round(self.download_score, 6),
            "base_per_gb": round(c.base_per_gb, 6),
            "official_per_gb": round(c.official_per_gb, 6),
            "bonus_per_download_gb": round(c.bonus_per_download_gb, 6),
            "time_factor": round(c.time_factor, 6),
            "rarity_score": round(c.rarity_score, 6),
        }


@dataclass(frozen=True, slots=True)
class BonusEstimate:
    base_a: float
    official_q: float
    official_p: float
    hourly_bonus: float


@dataclass(slots=True)
class Recommendation:
    rows: list[ScoredCandidate]
    top50_rows: list[ScoredCandidate]
    outside_rows: list[ScoredCandidate]
    rejected_rows: list[ScoredCandidate]
    total_disk_gb: float
    total_download_gb: float
    estimate: BonusEstimate


def percentile(values: list[float], q: float) -> float:
    clean = sorted(v for v in values if v > 0)
    if not clean:
        return 0.0
    if len(clean) == 1:
        return clean[0]
    pos = (len(clean) - 1) * q
    lower = math.floor(pos)
    upper = math.ceil(pos)
    if lower == upper:
        return clean[int(pos)]
    ratio = pos - lower
    return clean[lower] * (1 - ratio) + clean[upper] * ratio


def cap_normalize(value: float, scale: float) -> float:
    if scale <= 0:
        return 0.0
    return min(max(value, 0.0) / scale, 1.0)


def score_candidates(candidates: list[TorrentCandidate], weights: Weights | None = None) -> list[ScoredCandidate]:
    weights = (weights or Weights()).normalized()
    base_scale = percentile([c.base_value for c in candidates], 0.95)
    official_scale = percentile([c.official_value for c in candidates], 0.95)
    disk_values = [
        (c.base_value + c.official_value) / max(c.disk_cost_gb, 0.001)
        for c in candidates
    ]
    disk_scale = percentile(disk_values, 0.95)
    download_scale = percentile([c.bonus_per_download_gb for c in candidates], 0.95)

    scored: list[ScoredCandidate] = []
    for c in candidates:
        base_score = cap_normalize(c.base_value, base_scale)
        official_score = cap_normalize(c.official_value, official_scale)
        disk_score = cap_normalize((c.base_value + c.official_value) / max(c.disk_cost_gb, 0.001), disk_scale)
        download_score = cap_normalize(c.bonus_per_download_gb, download_scale)
        top50_score = (
            weights.base * base_score
            + weights.official * official_score
            + weights.rarity * c.rarity_score
            + weights.age * c.time_factor
            + weights.disk * disk_score
            + weights.download * download_score
        )
        outside_score = official_score if c.is_official else 0.0
        scored.append(
            ScoredCandidate(
                candidate=c,
                top50_score=top50_score,
                outside_score=outside_score,
                base_score=base_score,
                official_score=official_score,
                disk_score=disk_score,
                download_score=download_score,
            )
        )
    return scored


def estimate_bonus(top50: list[ScoredCandidate], outside: list[ScoredCandidate] | None = None) -> BonusEstimate:
    outside = outside or []
    base_a = sum(row.candidate.base_value for row in top50)
    official_q = sum(row.candidate.official_value for row in [*top50, *outside])
    official_p = math.sqrt(max(official_q, 0.0))
    hourly = 50 * (2 / math.pi) * math.atan(base_a / 300) * (1 + official_p / 100)
    return BonusEstimate(base_a=base_a, official_q=official_q, official_p=official_p, hourly_bonus=hourly)


def recommend(
    candidates: list[TorrentCandidate],
    *,
    top_n: int = 50,
    disk_limit_gb: float | None = None,
    download_limit_gb: float | None = None,
    outside_limit: int = 0,
    weights: Weights | None = None,
) -> Recommendation:
    scored = score_candidates(candidates, weights)
    top_order = sorted(
        scored,
        key=lambda row: (
            row.top50_score,
            row.candidate.base_per_gb + row.candidate.official_per_gb,
            -row.candidate.disk_cost_gb,
        ),
        reverse=True,
    )

    selected_ids: set[str] = set()
    top50_rows: list[ScoredCandidate] = []
    total_disk = 0.0
    total_download = 0.0
    for row in top_order:
        if len(top50_rows) >= top_n:
            break
        cost = row.candidate.disk_cost_gb
        download_cost = row.candidate.download_cost_gb
        if disk_limit_gb is not None and total_disk + cost > disk_limit_gb:
            continue
        if download_limit_gb is not None and total_download + download_cost > download_limit_gb:
            continue
        row.zone = "TOP50"
        row.rank = len(top50_rows) + 1
        top50_rows.append(row)
        selected_ids.add(row.candidate.torrent_id)
        total_disk += cost
        total_download += download_cost

    outside_rows: list[ScoredCandidate] = []
    if outside_limit > 0:
        outside_order = sorted(
            (
                row
                for row in scored
                if row.candidate.torrent_id not in selected_ids and row.outside_score > 0
            ),
            key=lambda row: (row.outside_score, row.candidate.official_per_gb),
            reverse=True,
        )
        for row in outside_order:
            if len(outside_rows) >= outside_limit:
                break
            cost = row.candidate.disk_cost_gb
            download_cost = row.candidate.download_cost_gb
            if disk_limit_gb is not None and total_disk + cost > disk_limit_gb:
                continue
            if download_limit_gb is not None and total_download + download_cost > download_limit_gb:
                continue
            row.zone = "OUTSIDE"
            row.rank = len(top50_rows) + len(outside_rows) + 1
            outside_rows.append(row)
            selected_ids.add(row.candidate.torrent_id)
            total_disk += cost
            total_download += download_cost

    rejected_rows = [row for row in scored if row.candidate.torrent_id not in selected_ids]
    rows = [*top50_rows, *outside_rows]
    return Recommendation(
        rows=rows,
        top50_rows=top50_rows,
        outside_rows=outside_rows,
        rejected_rows=rejected_rows,
        total_disk_gb=total_disk,
        total_download_gb=total_download,
        estimate=estimate_bonus(top50_rows, outside_rows),
    )
