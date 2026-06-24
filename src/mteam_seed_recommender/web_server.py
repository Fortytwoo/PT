from __future__ import annotations

import argparse
import json
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .api import ApiError, SearchStrategy
from .config import get_backend_config
from .push import normalize_push_items, push_options_from_payload, push_torrents_to_qb
from .qbittorrent import QbittorrentError
from .scoring import Weights
from .service import PROJECT_ROOT, RecommendationOptions, run_recommendation


DEFAULT_STATIC_DIR = PROJECT_ROOT / "web" / "dist"


def as_int(value: Any, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    if minimum is not None:
        parsed = max(parsed, minimum)
    if maximum is not None:
        parsed = min(parsed, maximum)
    return parsed


def as_float(value: Any, default: float | None, *, minimum: float | None = None) -> float | None:
    if value in (None, ""):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if minimum is not None:
        parsed = max(parsed, minimum)
    return parsed


def as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    return default


def options_from_payload(payload: dict[str, Any]) -> RecommendationOptions:
    weights_payload = payload.get("weights") if isinstance(payload.get("weights"), dict) else {}
    weights = Weights(
        base=as_float(weights_payload.get("base"), 0.50, minimum=0.0) or 0.0,
        official=as_float(weights_payload.get("official"), 0.35, minimum=0.0) or 0.0,
        rarity=as_float(weights_payload.get("rarity"), 0.05, minimum=0.0) or 0.0,
        age=as_float(weights_payload.get("age"), 0.05, minimum=0.0) or 0.0,
        disk=as_float(weights_payload.get("disk"), 0.05, minimum=0.0) or 0.0,
        download=as_float(weights_payload.get("download"), 0.10, minimum=0.0) or 0.0,
    )

    strategies_value = payload.get("strategies")
    strategies: list[SearchStrategy] | None = None
    if isinstance(strategies_value, list):
        strategies = [SearchStrategy.parse(str(value)) for value in strategies_value if str(value).strip()]

    extra_payload = payload.get("extraPayload")
    if not isinstance(extra_payload, dict):
        extra_payload = None

    return RecommendationOptions(
        mode=str(payload.get("mode") or "all"),
        keyword=str(payload.get("keyword") or "") or None,
        pages=as_int(payload.get("pages"), 2, minimum=1, maximum=20),
        page_size=as_int(payload.get("pageSize"), 200, minimum=1, maximum=200),
        delay_seconds=as_float(payload.get("delaySeconds"), 0.2, minimum=0.0) or 0.0,
        strategies=strategies,
        extra_payload=extra_payload,
        use_sample=as_bool(payload.get("useSample"), False),
        top_n=as_int(payload.get("topN"), 50, minimum=1, maximum=200),
        outside_limit=as_int(payload.get("outsideLimit"), 0, minimum=0, maximum=1000),
        disk_limit_gb=as_float(payload.get("diskLimitGb"), None, minimum=0.0),
        max_download_gb=as_float(payload.get("maxDownloadGb"), None, minimum=0.0),
        min_share_rate=as_float(payload.get("minShareRate"), None, minimum=0.0),
        use_qb_disk=as_bool(payload.get("useQbDisk"), True),
        reserve_space_gb=as_float(payload.get("reserveSpaceGb"), 0.0, minimum=0.0) or 0.0,
        min_size_gb=as_float(payload.get("minSizeGb"), 0.0, minimum=0.0) or 0.0,
        max_seeders=(
            as_int(payload.get("maxSeeders"), 0, minimum=0)
            if payload.get("maxSeeders") not in (None, "")
            else None
        ),
        official_only=as_bool(payload.get("officialOnly"), False),
        numeric_size_unit=str(payload.get("numericSizeUnit") or "auto"),
        weights=weights,
    )


class AppHandler(BaseHTTPRequestHandler):
    server_version = "MTeamSeedRecommender/0.1"

    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        super().end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        safe_args = tuple("<redacted>" if "api" in str(arg).lower() and "key" in str(arg).lower() else arg for arg in args)
        super().log_message(format, *safe_args)

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self.write_json({"ok": True})
            return
        if parsed.path == "/api/config":
            self.write_json(get_backend_config(PROJECT_ROOT).as_dict())
            return
        self.serve_static(parsed.path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            payload = self.read_json_body()
            if parsed.path == "/api/recommend":
                result = run_recommendation(options_from_payload(payload))
            elif parsed.path == "/api/qb/push":
                items = normalize_push_items(payload)
                result = push_torrents_to_qb(items, options=push_options_from_payload(payload))
            else:
                self.write_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
                return
        except (ApiError, QbittorrentError, ValueError) as exc:
            self.write_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        except Exception as exc:  # pragma: no cover - final guard for HTTP boundary
            self.write_json({"error": f"Unexpected server error: {exc}"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self.write_json(result)

    def read_json_body(self) -> dict[str, Any]:
        length = as_int(self.headers.get("Content-Length"), 0, minimum=0)
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object.")
        return payload

    def write_json(self, payload: dict[str, Any], *, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def serve_static(self, request_path: str) -> None:
        static_dir: Path = self.server.static_dir  # type: ignore[attr-defined]
        if not static_dir.exists():
            self.write_static_missing()
            return

        relative = unquote(request_path.lstrip("/") or "index.html")
        target = (static_dir / relative).resolve()
        if not str(target).startswith(str(static_dir.resolve())) or target.is_dir():
            target = static_dir / "index.html"
        if not target.exists():
            target = static_dir / "index.html"
        if not target.exists():
            self.write_static_missing()
            return

        body = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_static_missing(self) -> None:
        body = (
            "<!doctype html><meta charset='utf-8'>"
            "<title>M-Team Seed Recommender</title>"
            "<body style='font-family:system-ui;margin:32px'>"
            "<h1>Frontend build not found</h1>"
            "<p>Run <code>cd web; npm install; npm run build</code>, "
            "or use <code>npm run dev</code> with the Python server running.</p>"
            "</body>"
        ).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Serve the M-Team Seed Recommender web app.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--static-dir", default=str(DEFAULT_STATIC_DIR))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port), AppHandler)
    server.static_dir = Path(args.static_dir).resolve()  # type: ignore[attr-defined]
    print(f"Serving M-Team Seed Recommender at http://{args.host}:{args.port}")
    print(f"Static directory: {server.static_dir}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
