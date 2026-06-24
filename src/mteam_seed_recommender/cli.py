from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import sys
from typing import Any

from .api import DEFAULT_STRATEGIES, ApiError, MTeamApiClient, SearchStrategy
from .config import DEFAULT_MTEAM_BASE_URL, load_dotenv
from .models import TorrentCandidate, normalize_candidates
from .scoring import Recommendation, Weights, recommend
from .service import filter_candidates as filter_candidates_for_options
from .service import merge_candidates, RecommendationOptions


def load_json_arg(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    if value.startswith("@"):
        with Path(value[1:]).open("r", encoding="utf-8") as handle:
            loaded = json.load(handle)
    else:
        loaded = json.loads(value)
    if not isinstance(loaded, dict):
        raise ValueError("extra search JSON must be an object")
    return loaded


def load_payload_file(path: str) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def truncate(value: str, width: int) -> str:
    text = value.replace("\n", " ").replace("\r", " ")
    return text if len(text) <= width else text[: max(width - 3, 0)] + "..."


def render_table(rec: Recommendation, *, limit: int) -> None:
    headers = [
        "rank",
        "zone",
        "id",
        "off",
        "GB",
        "seed",
        "ageW",
        "top50",
        "out",
        "name",
    ]
    widths = [4, 7, 10, 3, 8, 5, 6, 7, 7, 48]
    print(" ".join(header.ljust(width) for header, width in zip(headers, widths, strict=True)))
    print(" ".join("-" * width for width in widths))

    for row in rec.rows[:limit]:
        c = row.candidate
        values = [
            str(row.rank or ""),
            row.zone,
            truncate(c.torrent_id, 10),
            "Y" if c.is_official else "N",
            f"{c.size_gb:.2f}",
            str(c.seeders),
            f"{c.age_weeks:.1f}",
            f"{row.top50_score:.4f}",
            f"{row.outside_score:.4f}",
            truncate(c.name, 48),
        ]
        print(" ".join(value.ljust(width) for value, width in zip(values, widths, strict=True)))


def write_json(path: str, rec: Recommendation, *, include_rejected: bool) -> None:
    payload: dict[str, Any] = {
        "summary": {
            "selected": len(rec.rows),
            "top50": len(rec.top50_rows),
            "outside": len(rec.outside_rows),
            "rejected": len(rec.rejected_rows),
            "disk_gb": round(rec.total_disk_gb, 3),
            "download_gb": round(rec.total_download_gb, 3),
            "base_a": round(rec.estimate.base_a, 6),
            "official_q": round(rec.estimate.official_q, 6),
            "official_p_percent": round(rec.estimate.official_p, 6),
            "hourly_bonus": round(rec.estimate.hourly_bonus, 6),
        },
        "recommendations": [row.as_dict() for row in rec.rows],
    }
    if include_rejected:
        payload["rejected"] = [row.as_dict() for row in rec.rejected_rows]
    with Path(path).open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_csv(path: str, rec: Recommendation) -> None:
    rows = [row.as_dict() for row in rec.rows]
    if not rows:
        return
    with Path(path).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Recommend M-Team seed candidates with TOP50-aware bonus scoring."
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("MTEAM_BASE_URL", DEFAULT_MTEAM_BASE_URL),
        help="M-Team API base URL. Defaults to MTEAM_BASE_URL or official API host.",
    )
    parser.add_argument("--api-key", default=os.getenv("MTEAM_API_KEY"), help="API key for x-api-key.")
    parser.add_argument("--cookie", default=os.getenv("MTEAM_COOKIE"), help="Optional Cookie header.")
    parser.add_argument("--input-json", help="Score an existing API JSON response instead of calling API.")
    parser.add_argument("--raw-output-json", help="Save raw API responses for inspection.")
    parser.add_argument("--output-json", help="Write recommendation JSON.")
    parser.add_argument("--output-csv", help="Write recommendation CSV.")
    parser.add_argument("--show-rejected", action="store_true", help="Include rejected rows in JSON output.")

    parser.add_argument("--mode", default="all", help="Torrent search mode. Swagger enum includes all/rss/movie.")
    parser.add_argument("--keyword", help="Optional keyword filter for /torrent/search.")
    parser.add_argument("--extra-search-json", help="Extra /torrent/search payload JSON or @file.json.")
    parser.add_argument(
        "--strategy",
        action="append",
        help="Search sort strategy FIELD:DIRECTION. Can repeat. Defaults: SEEDERS:ASC, SIZE:DESC, CREATED_DATE:ASC.",
    )
    parser.add_argument("--pages", type=int, default=2, help="Pages to fetch per strategy.")
    parser.add_argument("--page-size", type=int, default=200, help="API page size, max 200 in Swagger.")
    parser.add_argument("--delay-seconds", type=float, default=0.2, help="Delay between API requests.")

    parser.add_argument("--top-n", type=int, default=50, help="TOP slot count for base bonus.")
    parser.add_argument("--outside-limit", type=int, default=0, help="Extra official seeds outside TOP slots.")
    parser.add_argument("--disk-limit-gb", type=float, help="Total disk budget for selected seeds.")
    parser.add_argument("--min-size-gb", type=float, default=0.0, help="Drop smaller candidates.")
    parser.add_argument("--max-seeders", type=int, help="Drop candidates with more seeders.")
    parser.add_argument("--official-only", action="store_true", help="Only keep official candidates.")
    parser.add_argument(
        "--numeric-size-unit",
        choices=("auto", "bytes", "gb"),
        default="auto",
        help="How to read numeric size fields. API usually uses bytes; auto detects large numbers as bytes.",
    )

    parser.add_argument("--base-weight", type=float, default=0.50)
    parser.add_argument("--official-weight", type=float, default=0.35)
    parser.add_argument("--rarity-weight", type=float, default=0.05)
    parser.add_argument("--age-weight", type=float, default=0.05)
    parser.add_argument("--disk-weight", type=float, default=0.05)
    parser.add_argument("--print-limit", type=int, default=80, help="Rows to print.")
    return parser


def load_candidates(args: argparse.Namespace) -> list[TorrentCandidate]:
    if args.input_json:
        return normalize_candidates(load_payload_file(args.input_json), numeric_size_unit=args.numeric_size_unit)

    if not args.api_key and not args.cookie:
        raise SystemExit("Set MTEAM_API_KEY, pass --api-key, set MTEAM_COOKIE, or use --input-json.")

    extra_payload = load_json_arg(args.extra_search_json)
    if args.keyword:
        extra_payload["keyword"] = args.keyword

    strategies = (
        [SearchStrategy.parse(value) for value in args.strategy]
        if args.strategy
        else list(DEFAULT_STRATEGIES)
    )
    client = MTeamApiClient(base_url=args.base_url, api_key=args.api_key, cookie=args.cookie)
    payloads = client.fetch_candidate_payloads(
        pages=args.pages,
        page_size=args.page_size,
        mode=args.mode,
        strategies=strategies,
        extra_payload=extra_payload,
        delay_seconds=args.delay_seconds,
    )
    if args.raw_output_json:
        with Path(args.raw_output_json).open("w", encoding="utf-8") as handle:
            json.dump(payloads, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    return merge_candidates(
        [
            normalize_candidates(payload, numeric_size_unit=args.numeric_size_unit)
            for payload in payloads
        ]
    )


def filter_candidates(candidates: list[TorrentCandidate], args: argparse.Namespace) -> list[TorrentCandidate]:
    return filter_candidates_for_options(
        candidates,
        RecommendationOptions(
            min_size_gb=args.min_size_gb,
            max_seeders=args.max_seeders,
            official_only=args.official_only,
        ),
    )


def main(argv: list[str] | None = None) -> int:
    load_dotenv(Path.cwd() / ".env")
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        candidates = filter_candidates(load_candidates(args), args)
        weights = Weights(
            base=args.base_weight,
            official=args.official_weight,
            rarity=args.rarity_weight,
            age=args.age_weight,
            disk=args.disk_weight,
        )
        rec = recommend(
            candidates,
            top_n=args.top_n,
            outside_limit=args.outside_limit,
            disk_limit_gb=args.disk_limit_gb,
            weights=weights,
        )
    except (ApiError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(
        "summary: "
        f"candidates={len(candidates)} selected={len(rec.rows)} "
        f"top50={len(rec.top50_rows)} outside={len(rec.outside_rows)} "
        f"disk={rec.total_disk_gb:.2f}GB "
        f"download={rec.total_download_gb:.2f}GB "
        f"A={rec.estimate.base_a:.2f} P={rec.estimate.official_p:.2f}% "
        f"hourly={rec.estimate.hourly_bonus:.4f}"
    )
    render_table(rec, limit=args.print_limit)

    if args.output_json:
        write_json(args.output_json, rec, include_rejected=args.show_rejected)
    if args.output_csv:
        write_csv(args.output_csv, rec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
