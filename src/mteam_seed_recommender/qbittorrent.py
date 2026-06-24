from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import uuid
from http.cookiejar import CookieJar
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener


class QbittorrentError(RuntimeError):
    pass


@dataclass(slots=True)
class QbittorrentClient:
    base_url: str
    username: str | None = None
    password: str | None = None
    timeout: float = 3.0
    _opener: Any = field(init=False, repr=False)
    _logged_in: bool = field(init=False, default=False, repr=False)

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        self._opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self._logged_in = False

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    @classmethod
    def from_env(cls) -> "QbittorrentClient":
        base_url = _first_env("QBITTORRENT_URL", "QB_URL")
        if not base_url:
            raise QbittorrentError("未配置 qB Web API。")
        return cls(
            base_url=base_url,
            username=_first_env("QBITTORRENT_USERNAME", "QB_USERNAME"),
            password=_first_env("QBITTORRENT_PASSWORD", "QB_PASSWORD"),
            timeout=_env_float("QBITTORRENT_TIMEOUT", _env_float("QB_TIMEOUT", 3.0)) or 3.0,
        )

    def read_server_state(self) -> dict[str, Any]:
        self._ensure_logged_in()
        payload = self._request_json(f"{self.base_url}/api/v2/sync/maindata", method="GET")
        server_state = payload.get("server_state", payload)
        if not isinstance(server_state, dict):
            raise QbittorrentError("qB server_state response must be an object")
        return server_state

    def add_urls(
        self,
        urls: list[str],
        *,
        paused: bool = True,
        category: str | None = None,
        tags: str | None = None,
        save_path: str | None = None,
    ) -> str:
        clean_urls = [url.strip() for url in urls if url and url.strip()]
        if not clean_urls:
            raise QbittorrentError("没有可推送的下载链接。")

        self._ensure_logged_in()
        fields: list[tuple[str, str]] = [
            ("urls", "\n".join(clean_urls)),
            ("paused", _bool_text(paused)),
            ("stopped", _bool_text(paused)),
        ]
        if category:
            fields.append(("category", category))
        if tags:
            fields.append(("tags", tags))
        if save_path:
            fields.append(("savepath", save_path))

        body, content_type = _multipart_form_data(fields)
        text = self._request_text(
            f"{self.base_url}/api/v2/torrents/add",
            data=body,
            headers={"Content-Type": content_type},
            method="POST",
        ).strip()
        return _parse_add_response(text)

    def _ensure_logged_in(self) -> None:
        if self._logged_in:
            return
        if self.username is None or self.password is None:
            self._logged_in = True
            return

        body = urlencode({"username": self.username, "password": self.password}).encode("utf-8")
        text = self._request_text(
            f"{self.base_url}/api/v2/auth/login",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        ).strip()
        if text and text != "Ok.":
            raise QbittorrentError(f"qB 登录失败：{text}")
        self._logged_in = True

    def _request_json(self, url: str, *, method: str, data: bytes | None = None) -> dict[str, Any]:
        text = self._request_text(url, method=method, data=data)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise QbittorrentError(f"qB 返回非 JSON：{text[:160]}") from exc
        if not isinstance(payload, dict):
            raise QbittorrentError("qB response must be an object")
        return payload

    def _request_text(
        self,
        url: str,
        *,
        method: str,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> str:
        request_headers = {"User-Agent": "mteam-seed-recommender/0.1", **(headers or {})}
        request = Request(url, data=data, headers=request_headers, method=method)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise QbittorrentError(f"qB HTTP {exc.code}: {detail[:200]}") from exc
        except URLError as exc:
            raise QbittorrentError(f"qB 请求失败：{exc.reason}") from exc


def _multipart_form_data(fields: list[tuple[str, str]]) -> tuple[bytes, str]:
    boundary = f"----mteam-seed-{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _parse_add_response(text: str) -> str:
    if not text:
        return "Ok."
    if text.lower() in {"ok.", "ok"}:
        return text

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise QbittorrentError(f"qB 添加任务失败：{text}") from exc
    if not isinstance(payload, dict):
        raise QbittorrentError(f"qB 添加任务失败：{text}")

    success_count = _int_value(payload.get("success_count"))
    pending_count = _int_value(payload.get("pending_count"))
    failure_count = _int_value(payload.get("failure_count"))
    if failure_count > 0:
        raise QbittorrentError(f"qB 添加任务失败：{text}")
    if success_count > 0 or pending_count > 0:
        return f"accepted={success_count + pending_count}, success={success_count}, pending={pending_count}"
    raise QbittorrentError(f"qB 未接收任务：{text}")


def _int_value(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def _first_env(*names: str) -> str | None:
    for name in names:
        value = os.getenv(name)
        if value:
            return value
    return None


def _env_float(name: str, default: float | None = None) -> float | None:
    value = os.getenv(name)
    if value in (None, ""):
        return default
    try:
        return float(value)
    except ValueError:
        return default
