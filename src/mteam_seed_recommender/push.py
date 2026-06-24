from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any, Protocol
from urllib.parse import urlencode

from .api import ApiError, MTeamApiClient
from .config import DEFAULT_MTEAM_BASE_URL, load_dotenv
from .qbittorrent import QbittorrentClient
from .service import PROJECT_ROOT


MAX_PUSH_ITEMS = 200


class MTeamDownloadClient(Protocol):
    def post_json(self, endpoint: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        ...


class QbAddClient(Protocol):
    def add_urls(
        self,
        urls: list[str],
        *,
        paused: bool = True,
        category: str | None = None,
        tags: str | None = None,
        save_path: str | None = None,
    ) -> str:
        ...


@dataclass(frozen=True, slots=True)
class TorrentPushItem:
    torrent_id: str
    name: str | None = None


@dataclass(frozen=True, slots=True)
class PushOptions:
    paused: bool = True
    category: str | None = None
    tags: str | None = None
    save_path: str | None = None


def normalize_push_items(payload: dict[str, Any]) -> list[TorrentPushItem]:
    raw_items = payload.get("torrents")
    if raw_items is None:
        raw_items = payload.get("ids")
    if not isinstance(raw_items, list):
        raise ValueError("torrents must be a list.")
    if len(raw_items) > MAX_PUSH_ITEMS:
        raise ValueError(f"单次最多推送 {MAX_PUSH_ITEMS} 个种子。")

    items: list[TorrentPushItem] = []
    seen: set[str] = set()
    for raw_item in raw_items:
        torrent_id: str
        name: str | None = None
        if isinstance(raw_item, dict):
            torrent_id = str(raw_item.get("id") or raw_item.get("torrentId") or "").strip()
            raw_name = raw_item.get("name")
            name = str(raw_name).strip() if raw_name not in (None, "") else None
        else:
            torrent_id = str(raw_item).strip()
        if not torrent_id or torrent_id in seen:
            continue
        seen.add(torrent_id)
        items.append(TorrentPushItem(torrent_id=torrent_id, name=name))

    if not items:
        raise ValueError("没有可推送的种子 ID。")
    return items


def push_options_from_payload(payload: dict[str, Any]) -> PushOptions:
    paused = _as_bool(payload.get("paused"), default=_env_bool("QBITTORRENT_ADD_PAUSED", True))
    category = _str_or_none(payload.get("category"), os.getenv("QBITTORRENT_CATEGORY"))
    tags = _str_or_none(payload.get("tags"), os.getenv("QBITTORRENT_TAGS"))
    save_path = _str_or_none(payload.get("savePath"), os.getenv("QBITTORRENT_SAVE_PATH"))
    return PushOptions(paused=paused, category=category, tags=tags, save_path=save_path)


def push_torrents_to_qb(
    items: list[TorrentPushItem],
    *,
    options: PushOptions,
    mteam_client: MTeamDownloadClient | None = None,
    qb_client: QbAddClient | None = None,
) -> dict[str, Any]:
    load_dotenv(PROJECT_ROOT / ".env")
    mteam_client = mteam_client or _build_mteam_client()
    qb_client = qb_client or QbittorrentClient.from_env()

    results: list[dict[str, Any]] = []
    for item in items:
        row = {
            "id": item.torrent_id,
            "name": item.name,
            "ok": False,
            "message": "",
        }
        try:
            download_url = generate_download_url(mteam_client, item.torrent_id)
            qb_message = qb_client.add_urls(
                [download_url],
                paused=options.paused,
                category=options.category,
                tags=options.tags,
                save_path=options.save_path,
            )
        except Exception as exc:
            row["message"] = str(exc)
        else:
            row["ok"] = True
            row["message"] = f"已推送到 qB：{qb_message}"
        results.append(row)

    succeeded = sum(1 for row in results if row["ok"])
    failed = len(results) - succeeded
    return {
        "ok": failed == 0,
        "requested": len(items),
        "succeeded": succeeded,
        "failed": failed,
        "paused": options.paused,
        "category": options.category,
        "tags": options.tags,
        "results": results,
    }


def generate_download_url(client: MTeamDownloadClient, torrent_id: str) -> str:
    endpoint = f"/torrent/genDlToken?{urlencode({'id': torrent_id})}"
    payload = client.post_json(endpoint, {})
    return extract_download_url(payload)


def extract_download_url(payload: dict[str, Any]) -> str:
    data = payload.get("data")
    if isinstance(data, str):
        url = data.strip()
    elif isinstance(data, dict):
        url = str(
            data.get("url")
            or data.get("downloadUrl")
            or data.get("download_url")
            or data.get("link")
            or ""
        ).strip()
    else:
        url = ""
    if not url.startswith(("http://", "https://")):
        raise ApiError("M-Team 下载 token 响应中没有有效下载 URL。")
    return url


def _build_mteam_client() -> MTeamApiClient:
    api_key = os.getenv("MTEAM_API_KEY")
    cookie = os.getenv("MTEAM_COOKIE")
    if not api_key and not cookie:
        raise ValueError("未配置 M-Team 授权。")
    return MTeamApiClient(
        base_url=os.getenv("MTEAM_BASE_URL", DEFAULT_MTEAM_BASE_URL),
        api_key=api_key,
        cookie=cookie,
        timeout=30.0,
    )


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    return default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return _as_bool(value, default=default) if value not in (None, "") else default


def _str_or_none(value: Any, fallback: str | None = None) -> str | None:
    selected = value if value not in (None, "") else fallback
    if selected in (None, ""):
        return None
    text = str(selected).strip()
    return text or None
