from __future__ import annotations

from dataclasses import dataclass
import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


class ApiError(RuntimeError):
    pass


@dataclass(slots=True)
class SearchStrategy:
    sort_field: str
    sort_direction: str

    @classmethod
    def parse(cls, value: str) -> "SearchStrategy":
        parts = value.split(":", 1)
        field = parts[0].strip().upper()
        direction = parts[1].strip().upper() if len(parts) == 2 else "DESC"
        if direction not in {"ASC", "DESC"}:
            raise ValueError(f"Invalid sort direction: {direction}")
        return cls(field, direction)


DEFAULT_STRATEGIES = (
    SearchStrategy("SEEDERS", "ASC"),
    SearchStrategy("SIZE", "DESC"),
    SearchStrategy("CREATED_DATE", "ASC"),
)


class MTeamApiClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
        cookie: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.api_key = api_key
        self.cookie = cookie
        self.timeout = timeout

    def post_json(self, endpoint: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = urljoin(self.base_url, endpoint.lstrip("/"))
        body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 mteam-seed-recommender/0.1",
        }
        if self.api_key:
            headers["x-api-key"] = self.api_key
        if self.cookie:
            headers["Cookie"] = self.cookie

        request = Request(url, data=body, headers=headers, method="POST")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                data = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise ApiError(f"HTTP {exc.code} from {url}: {detail}") from exc
        except URLError as exc:
            raise ApiError(f"Request failed for {url}: {exc.reason}") from exc

        try:
            result = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ApiError(f"Non-JSON response from {url}: {data[:200]}") from exc

        code = result.get("code")
        message = str(result.get("message", ""))
        if code not in (None, 0) and message.upper() != "SUCCESS":
            raise ApiError(f"API error from {endpoint}: code={code}, message={message}")
        return result

    def search_torrents(
        self,
        *,
        page_number: int,
        page_size: int,
        mode: str,
        strategy: SearchStrategy,
        extra_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "pageNumber": page_number,
            "pageSize": page_size,
            "mode": mode,
            "sortField": strategy.sort_field,
            "sortDirection": strategy.sort_direction,
        }
        if extra_payload:
            payload.update(extra_payload)
        return self.post_json("/torrent/search", payload)

    def fetch_candidate_payloads(
        self,
        *,
        pages: int,
        page_size: int,
        mode: str,
        strategies: list[SearchStrategy],
        extra_payload: dict[str, Any] | None = None,
        delay_seconds: float = 0.2,
    ) -> list[dict[str, Any]]:
        payloads: list[dict[str, Any]] = []
        for strategy in strategies:
            for page_number in range(1, pages + 1):
                payloads.append(
                    self.search_torrents(
                        page_number=page_number,
                        page_size=page_size,
                        mode=mode,
                        strategy=strategy,
                        extra_payload=extra_payload,
                    )
                )
                if delay_seconds > 0:
                    time.sleep(delay_seconds)
        return payloads
