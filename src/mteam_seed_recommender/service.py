from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
from typing import Any

from .api import DEFAULT_STRATEGIES, MTeamApiClient, SearchStrategy
from .config import DEFAULT_MTEAM_BASE_URL, get_backend_config, load_dotenv
from .models import TorrentCandidate, normalize_candidates
from .scoring import Recommendation, ScoredCandidate, Weights, estimate_bonus, recommend


PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(slots=True)
class RecommendationOptions:
    base_url: str = DEFAULT_MTEAM_BASE_URL
    api_key: str | None = None
    cookie: str | None = None
    mode: str = "all"
    keyword: str | None = None
    pages: int = 2
    page_size: int = 200
    delay_seconds: float = 0.2
    strategies: list[SearchStrategy] | None = None
    extra_payload: dict[str, Any] | None = None
    use_sample: bool = False
    top_n: int = 50
    outside_limit: int = 0
    disk_limit_gb: float | None = None
    max_download_gb: float | None = None
    min_share_rate: float | None = None
    use_qb_disk: bool = False
    reserve_space_gb: float = 0.0
    current_hourly_bonus: float | None = None
    min_size_gb: float = 0.0
    max_seeders: int | None = None
    official_only: bool = False
    numeric_size_unit: str = "auto"
    weights: Weights | None = None


def merge_candidates(candidate_batches: list[list[TorrentCandidate]]) -> list[TorrentCandidate]:
    merged: dict[str, TorrentCandidate] = {}
    for batch in candidate_batches:
        for candidate in batch:
            merged.setdefault(candidate.torrent_id, candidate)
    return list(merged.values())


def filter_candidates(candidates: list[TorrentCandidate], options: RecommendationOptions) -> list[TorrentCandidate]:
    filtered: list[TorrentCandidate] = []
    for candidate in candidates:
        if candidate.size_gb < options.min_size_gb:
            continue
        if options.max_seeders is not None and candidate.seeders > options.max_seeders:
            continue
        if options.official_only and not candidate.is_official:
            continue
        filtered.append(candidate)
    return filtered


def load_sample_candidates(numeric_size_unit: str = "auto") -> list[TorrentCandidate]:
    fixture = PROJECT_ROOT / "tests" / "fixtures" / "sample_torrents.json"
    with fixture.open("r", encoding="utf-8") as handle:
        return normalize_candidates(json.load(handle), numeric_size_unit=numeric_size_unit)


def fetch_candidates(options: RecommendationOptions) -> tuple[list[TorrentCandidate], int]:
    load_dotenv(PROJECT_ROOT / ".env")
    if options.use_sample:
        return load_sample_candidates(options.numeric_size_unit), 1

    api_key = options.api_key or os.getenv("MTEAM_API_KEY")
    cookie = options.cookie or os.getenv("MTEAM_COOKIE")
    if not api_key and not cookie:
        raise ValueError("API key or cookie is required unless use_sample is true.")

    extra_payload = dict(options.extra_payload or {})
    if options.keyword:
        extra_payload["keyword"] = options.keyword

    strategies = options.strategies or list(DEFAULT_STRATEGIES)
    base_url = options.base_url
    if base_url == DEFAULT_MTEAM_BASE_URL:
        base_url = os.getenv("MTEAM_BASE_URL", base_url)
    client = MTeamApiClient(base_url=base_url, api_key=api_key, cookie=cookie)
    payloads = client.fetch_candidate_payloads(
        pages=options.pages,
        page_size=options.page_size,
        mode=options.mode,
        strategies=strategies,
        extra_payload=extra_payload,
        delay_seconds=options.delay_seconds,
    )
    candidates = merge_candidates(
        [
            normalize_candidates(payload, numeric_size_unit=options.numeric_size_unit)
            for payload in payloads
        ]
    )
    return candidates, len(payloads)


def resolve_disk_budget(options: RecommendationOptions) -> tuple[float | None, dict[str, Any]]:
    backend_config = get_backend_config(PROJECT_ROOT)
    reserve_space_gb = max(options.reserve_space_gb, 0.0)
    source = "unlimited"
    raw_limit = options.disk_limit_gb

    if options.use_qb_disk and backend_config.qb_disk.ok and backend_config.qb_disk.free_gb is not None:
        raw_limit = backend_config.qb_disk.free_gb
        source = "qb"
    elif raw_limit is not None:
        source = "request"
    elif backend_config.default_disk_limit_gb is not None:
        raw_limit = backend_config.default_disk_limit_gb
        source = backend_config.qb_disk.source if backend_config.qb_disk.ok else "env-default"

    disk_limit_gb = max(raw_limit - reserve_space_gb, 0.0) if raw_limit is not None else None
    user_stats = backend_config.user_stats.as_dict()
    download_limit_gb, download_limit_source = resolve_download_budget(
        options,
        user_stats=user_stats,
    )
    return disk_limit_gb, {
        "qbDisk": backend_config.qb_disk.as_dict(),
        "diskLimitGb": round(disk_limit_gb, 3) if disk_limit_gb is not None else None,
        "rawDiskLimitGb": round(raw_limit, 3) if raw_limit is not None else None,
        "reserveSpaceGb": round(reserve_space_gb, 3),
        "diskLimitSource": source,
        "downloadLimitGb": round(download_limit_gb, 3) if download_limit_gb is not None else None,
        "downloadLimitSource": download_limit_source,
        "minShareRate": round(options.min_share_rate, 6) if options.min_share_rate is not None else None,
        "currentHourlyBonus": round(
            options.current_hourly_bonus
            if options.current_hourly_bonus is not None
            else backend_config.current_hourly_bonus,
            6,
        ),
        "userStats": user_stats,
    }


def resolve_download_budget(
    options: RecommendationOptions,
    *,
    user_stats: dict[str, Any],
) -> tuple[float | None, str]:
    explicit_limit = options.max_download_gb
    ratio_limit: float | None = None
    uploaded_gb = _optional_float(user_stats.get("uploadedGb"))
    downloaded_gb = _optional_float(user_stats.get("downloadedGb"))
    if (
        options.min_share_rate is not None
        and options.min_share_rate > 0
        and uploaded_gb is not None
        and downloaded_gb is not None
    ):
        ratio_limit = max(uploaded_gb / options.min_share_rate - downloaded_gb, 0.0)

    limits = [value for value in (explicit_limit, ratio_limit) if value is not None]
    if not limits:
        return None, "unlimited"
    if explicit_limit is not None and ratio_limit is not None:
        return min(limits), "request+ratio"
    if explicit_limit is not None:
        return explicit_limit, "request"
    return ratio_limit, "ratio"


def hourly_from_components(base_a: float, official_p: float) -> float:
    return 50 * (2 / math.pi) * math.atan(max(base_a, 0.0) / 300) * (1 + max(official_p, 0.0) / 100)


def official_p_after_add(current_official_p: float, added_official_q: float) -> float:
    return math.sqrt(max(current_official_p, 0.0) ** 2 + max(added_official_q, 0.0))


def combined_hourly_gain(
    rec: Recommendation,
    *,
    top50_rows: list[ScoredCandidate] | None = None,
    outside_rows: list[ScoredCandidate] | None = None,
    current_base_a: float | None = None,
    current_official_p: float | None = None,
) -> float:
    if current_base_a is None or current_official_p is None:
        estimate = estimate_bonus(top50_rows or rec.top50_rows, outside_rows or rec.outside_rows)
        return estimate.hourly_bonus

    top50_rows = top50_rows or rec.top50_rows
    outside_rows = outside_rows or rec.outside_rows
    added_base_a = sum(row.candidate.base_value for row in top50_rows)
    added_official_q = sum(row.candidate.official_value for row in [*top50_rows, *outside_rows])
    before = hourly_from_components(current_base_a, current_official_p)
    after = hourly_from_components(
        current_base_a + added_base_a,
        official_p_after_add(current_official_p, added_official_q),
    )
    return max(after - before, 0.0)


def marginal_hourly_gain(
    rec: Recommendation,
    row: ScoredCandidate,
    *,
    current_base_a: float | None = None,
    current_official_p: float | None = None,
) -> float:
    row_id = row.candidate.torrent_id
    top50_rows = [item for item in rec.top50_rows if item.candidate.torrent_id != row_id]
    outside_rows = [item for item in rec.outside_rows if item.candidate.torrent_id != row_id]
    full = combined_hourly_gain(
        rec,
        current_base_a=current_base_a,
        current_official_p=current_official_p,
    )
    without = combined_hourly_gain(
        rec,
        top50_rows=top50_rows,
        outside_rows=outside_rows,
        current_base_a=current_base_a,
        current_official_p=current_official_p,
    )
    return max(full - without, 0.0)


def recommendation_type(row: ScoredCandidate) -> str:
    if row.zone == "TOP50":
        return "TOP50 核心位"
    if row.zone == "OUTSIDE":
        return "外部官方加成"
    return "未选"


def recommendation_reason(row: ScoredCandidate) -> str:
    c = row.candidate
    if row.zone == "TOP50":
        if c.is_official:
            return "进入 TOP50 后同时增加基础 A 和官方 P，适合作为核心保种位。"
        return "单位磁盘基础收益较高，适合占用 TOP50 名额。"
    if row.zone == "OUTSIDE":
        return "TOP50 外只推荐官方种，用来继续累积官方 P 加成。"
    return "未进入当前磁盘预算或名额。"


def row_to_dict(
    row: ScoredCandidate,
    rec: Recommendation,
    *,
    disk_limit_gb: float | None,
    current_base_a: float | None = None,
    current_official_p: float | None = None,
    display_rank: int = 0,
) -> dict[str, Any]:
    payload = row.as_dict()
    gain = marginal_hourly_gain(
        rec,
        row,
        current_base_a=current_base_a,
        current_official_p=current_official_p,
    )
    disk_cost = row.candidate.disk_cost_gb
    share = (disk_cost / disk_limit_gb * 100) if disk_limit_gb and disk_limit_gb > 0 else None
    payload.update(
        {
            "rank": display_rank or row.rank,
            "selection_rank": row.rank,
            "recommendation_type": recommendation_type(row),
            "estimated_hourly_gain": round(gain, 6),
            "resource_share_percent": round(share, 3) if share is not None else None,
            "resource_impact": (
                f"占用 {disk_cost:.2f} GB"
                + (f"，约 {share:.2f}% 可用预算" if share is not None else "")
            ),
            "download_impact": f"预计计入下载 {row.candidate.download_cost_gb:.2f} GB（{row.candidate.discount_label}）",
            "reason": recommendation_reason(row),
        }
    )
    return payload


def recommendation_to_dict(
    rec: Recommendation,
    *,
    candidate_count: int,
    source_pages: int,
    disk_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    disk_context = disk_context or {}
    current_hourly_bonus = float(disk_context.get("currentHourlyBonus") or 0.0)
    user_stats = disk_context.get("userStats") if isinstance(disk_context.get("userStats"), dict) else {}
    current_base_a = _optional_float(user_stats.get("currentBaseA")) if isinstance(user_stats, dict) else None
    current_official_p = _optional_float(user_stats.get("currentOfficialP")) if isinstance(user_stats, dict) else None
    estimated_hourly_gain = combined_hourly_gain(
        rec,
        current_base_a=current_base_a,
        current_official_p=current_official_p,
    )
    disk_limit_gb = disk_context.get("diskLimitGb")
    download_limit_gb = disk_context.get("downloadLimitGb")
    disk_remaining = (
        max(float(disk_limit_gb) - rec.total_disk_gb, 0.0)
        if isinstance(disk_limit_gb, int | float)
        else None
    )
    download_remaining = (
        max(float(download_limit_gb) - rec.total_download_gb, 0.0)
        if isinstance(download_limit_gb, int | float)
        else None
    )
    uploaded_gb = _optional_float(user_stats.get("uploadedGb")) if isinstance(user_stats, dict) else None
    downloaded_gb = _optional_float(user_stats.get("downloadedGb")) if isinstance(user_stats, dict) else None
    projected_downloaded_gb = downloaded_gb + rec.total_download_gb if downloaded_gb is not None else None
    projected_share_rate = (
        uploaded_gb / projected_downloaded_gb
        if uploaded_gb is not None and projected_downloaded_gb and projected_downloaded_gb > 0
        else None
    )
    recommendation_rows = [
        row_to_dict(
            row,
            rec,
            disk_limit_gb=float(disk_limit_gb) if isinstance(disk_limit_gb, int | float) else None,
            current_base_a=current_base_a,
            current_official_p=current_official_p,
        )
        for row in rec.rows
    ]
    recommendation_rows.sort(
        key=lambda row: (
            float(row["estimated_hourly_gain"]),
            float(row["top50_score"]),
            -float(row["disk_cost_gb"]),
        ),
        reverse=True,
    )
    for index, row in enumerate(recommendation_rows, start=1):
        row["rank"] = index

    return {
        "summary": {
            "candidates": candidate_count,
            "selected": len(rec.rows),
            "top50": len(rec.top50_rows),
            "outside": len(rec.outside_rows),
            "rejected": len(rec.rejected_rows),
            "sourcePages": source_pages,
            "diskGb": round(rec.total_disk_gb, 3),
            "diskLimitGb": disk_context.get("diskLimitGb"),
            "rawDiskLimitGb": disk_context.get("rawDiskLimitGb"),
            "reserveSpaceGb": disk_context.get("reserveSpaceGb", 0.0),
            "diskLimitSource": disk_context.get("diskLimitSource", "unlimited"),
            "diskFit": disk_limit_gb is None or rec.total_disk_gb <= float(disk_limit_gb),
            "diskRemainingAfterPlan": round(disk_remaining, 3) if disk_remaining is not None else None,
            "downloadGb": round(rec.total_download_gb, 3),
            "downloadLimitGb": disk_context.get("downloadLimitGb"),
            "downloadLimitSource": disk_context.get("downloadLimitSource", "unlimited"),
            "downloadFit": download_limit_gb is None or rec.total_download_gb <= float(download_limit_gb),
            "downloadRemainingAfterPlan": round(download_remaining, 3) if download_remaining is not None else None,
            "minShareRate": disk_context.get("minShareRate"),
            "projectedDownloadedGb": round(projected_downloaded_gb, 3) if projected_downloaded_gb is not None else None,
            "projectedShareRate": round(projected_share_rate, 6) if projected_share_rate is not None else None,
            "qbDisk": disk_context.get("qbDisk"),
            "userStats": user_stats,
            "baseA": round(rec.estimate.base_a, 6),
            "officialQ": round(rec.estimate.official_q, 6),
            "officialPPercent": round(rec.estimate.official_p, 6),
            "hourlyBonus": round(rec.estimate.hourly_bonus, 6),
            "currentBaseA": round(current_base_a, 6) if current_base_a is not None else None,
            "currentOfficialP": round(current_official_p, 6) if current_official_p is not None else None,
            "currentHourlyBonus": round(current_hourly_bonus, 6),
            "estimatedHourlyGain": round(estimated_hourly_gain, 6),
            "projectedHourlyBonus": round(current_hourly_bonus + estimated_hourly_gain, 6),
        },
        "recommendations": recommendation_rows,
    }


def run_recommendation(options: RecommendationOptions) -> dict[str, Any]:
    candidates, source_pages = fetch_candidates(options)
    filtered = filter_candidates(candidates, options)
    disk_limit_gb, disk_context = resolve_disk_budget(options)
    rec = recommend(
        filtered,
        top_n=options.top_n,
        outside_limit=options.outside_limit,
        disk_limit_gb=disk_limit_gb,
        download_limit_gb=disk_context.get("downloadLimitGb"),
        weights=options.weights,
    )
    return recommendation_to_dict(
        rec,
        candidate_count=len(filtered),
        source_pages=source_pages,
        disk_context=disk_context,
    )


def _optional_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
