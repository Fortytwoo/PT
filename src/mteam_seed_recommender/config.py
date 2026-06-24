from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

from .qbittorrent import QbittorrentClient, QbittorrentError


DEFAULT_MTEAM_BASE_URL = "https://api.m-team.cc/api"
BYTES_PER_GIB = 1024 ** 3
_USER_STATS_CACHE: MTeamUserStats | None = None


@dataclass(frozen=True, slots=True)
class QbDiskInfo:
    configured: bool
    ok: bool
    free_gb: float | None = None
    total_gb: float | None = None
    used_gb: float | None = None
    message: str = ""
    source: str = "unavailable"

    def as_dict(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "ok": self.ok,
            "freeGb": round(self.free_gb, 3) if self.free_gb is not None else None,
            "totalGb": round(self.total_gb, 3) if self.total_gb is not None else None,
            "usedGb": round(self.used_gb, 3) if self.used_gb is not None else None,
            "message": self.message,
            "source": self.source,
        }


@dataclass(frozen=True, slots=True)
class MTeamUserStats:
    configured: bool
    ok: bool
    uid: str | None = None
    username: str | None = None
    bonus_points: float | None = None
    hourly_bonus: float | None = None
    current_base_a: float | None = None
    current_official_p: float | None = None
    seeding_count: int | None = None
    seeding_size_gb: float | None = None
    leecher_count: int | None = None
    uploaded_gb: float | None = None
    downloaded_gb: float | None = None
    share_rate: float | None = None
    updated_at: str | None = None
    message: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "ok": self.ok,
            "uid": self.uid,
            "username": self.username,
            "bonusPoints": round(self.bonus_points, 3) if self.bonus_points is not None else None,
            "hourlyBonus": round(self.hourly_bonus, 6) if self.hourly_bonus is not None else None,
            "currentBaseA": round(self.current_base_a, 6) if self.current_base_a is not None else None,
            "currentOfficialP": round(self.current_official_p, 6) if self.current_official_p is not None else None,
            "seedingCount": self.seeding_count,
            "seedingSizeGb": round(self.seeding_size_gb, 3) if self.seeding_size_gb is not None else None,
            "leecherCount": self.leecher_count,
            "uploadedGb": round(self.uploaded_gb, 3) if self.uploaded_gb is not None else None,
            "downloadedGb": round(self.downloaded_gb, 3) if self.downloaded_gb is not None else None,
            "shareRate": round(self.share_rate, 6) if self.share_rate is not None else None,
            "updatedAt": self.updated_at,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class BackendConfig:
    base_url: str
    api_key_configured: bool
    cookie_configured: bool
    current_hourly_bonus: float
    default_disk_limit_gb: float | None
    default_reserve_space_gb: float
    qb_disk: QbDiskInfo
    user_stats: MTeamUserStats

    @property
    def auth_configured(self) -> bool:
        return self.api_key_configured or self.cookie_configured

    def as_dict(self) -> dict[str, Any]:
        return {
            "baseUrl": self.base_url,
            "authConfigured": self.auth_configured,
            "apiKeyConfigured": self.api_key_configured,
            "cookieConfigured": self.cookie_configured,
            "currentHourlyBonus": round(self.current_hourly_bonus, 6),
            "defaultDiskLimitGb": round(self.default_disk_limit_gb, 3)
            if self.default_disk_limit_gb is not None
            else None,
            "defaultReserveSpaceGb": round(self.default_reserve_space_gb, 3),
            "qbDisk": self.qb_disk.as_dict(),
            "userStats": self.user_stats.as_dict(),
        }


def load_dotenv(path: Path | None = None) -> None:
    env_path = path or Path.cwd() / ".env"
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or key in os.environ:
            continue
        os.environ[key] = _strip_env_value(value.strip())


def _strip_env_value(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def env_float(name: str, default: float | None = None) -> float | None:
    value = os.getenv(name)
    if value in (None, ""):
        return default
    try:
        return float(value)
    except ValueError:
        return default


def first_env(*names: str) -> str | None:
    for name in names:
        value = os.getenv(name)
        if value:
            return value
    return None


def get_backend_config(project_root: Path) -> BackendConfig:
    load_dotenv(project_root / ".env")
    base_url = os.getenv("MTEAM_BASE_URL", DEFAULT_MTEAM_BASE_URL)
    qb_disk = fetch_qb_disk_info()
    user_stats = fetch_mteam_user_stats(base_url)
    default_disk_limit = (
        qb_disk.free_gb
        if qb_disk.ok and qb_disk.free_gb is not None
        else env_float("DISK_FREE_GB", env_float("DEFAULT_DISK_LIMIT_GB", 5000.0))
    )
    current_hourly_bonus = (
        user_stats.hourly_bonus
        if user_stats.ok and user_stats.hourly_bonus is not None
        else env_float("CURRENT_HOURLY_BONUS", 0.0) or 0.0
    )
    return BackendConfig(
        base_url=base_url,
        api_key_configured=bool(os.getenv("MTEAM_API_KEY")),
        cookie_configured=bool(os.getenv("MTEAM_COOKIE")),
        current_hourly_bonus=current_hourly_bonus,
        default_disk_limit_gb=default_disk_limit,
        default_reserve_space_gb=env_float("DISK_RESERVE_GB", 0.0) or 0.0,
        qb_disk=qb_disk,
        user_stats=user_stats,
    )


def fetch_mteam_user_stats(base_url: str) -> MTeamUserStats:
    global _USER_STATS_CACHE
    api_key = os.getenv("MTEAM_API_KEY")
    cookie = os.getenv("MTEAM_COOKIE")
    if not api_key and not cookie:
        return MTeamUserStats(configured=False, ok=False, message="未配置 M-Team 授权。")

    try:
        from .api import MTeamApiClient

        client = MTeamApiClient(base_url=base_url, api_key=api_key, cookie=cookie, timeout=12.0)
        profile = _result_data(client.post_json("/member/profile", {}))
        bonus = _result_data(client.post_json("/tracker/mybonus", {}))
        peer_stats = _result_data(client.post_json("/tracker/myPeerStatistics", {}))
    except Exception as exc:
        if _USER_STATS_CACHE is not None:
            return _USER_STATS_CACHE
        return MTeamUserStats(
            configured=True,
            ok=False,
            message=f"M-Team 用户状态读取失败：{exc}",
            updated_at=_utc_now(),
        )

    member_count = profile.get("memberCount") if isinstance(profile, dict) else {}
    member_count = member_count if isinstance(member_count, dict) else {}
    formula_params = bonus.get("formulaParams") if isinstance(bonus, dict) else {}
    formula_params = formula_params if isinstance(formula_params, dict) else {}
    peer_stats = peer_stats if isinstance(peer_stats, dict) else {}
    stats = MTeamUserStats(
        configured=True,
        ok=True,
        uid=str(profile.get("id") or peer_stats.get("uid") or "") or None,
        username=str(profile.get("username") or "") or None,
        bonus_points=_to_float(member_count.get("bonus")),
        hourly_bonus=_to_float(formula_params.get("allBonus")),
        current_base_a=_to_float(formula_params.get("a")),
        current_official_p=_to_float(formula_params.get("msUp2")),
        seeding_count=_to_int(peer_stats.get("seederCount") or formula_params.get("count")),
        seeding_size_gb=_bytes_to_gib(_to_float(peer_stats.get("seederSize"))),
        leecher_count=_to_int(peer_stats.get("leecherCount")),
        uploaded_gb=_bytes_to_gib(_to_float(member_count.get("uploaded"))),
        downloaded_gb=_bytes_to_gib(_to_float(member_count.get("downloaded"))),
        share_rate=_to_float(member_count.get("shareRate")),
        updated_at=_utc_now(),
        message="来自 M-Team 用户与 tracker 接口。",
    )
    _USER_STATS_CACHE = stats
    return stats


def fetch_qb_disk_info() -> QbDiskInfo:
    url = first_env("QBITTORRENT_URL", "QB_URL")
    fallback_free = env_float("DISK_FREE_GB")
    fallback_total = env_float("DISK_TOTAL_GB")
    if not url:
        if fallback_free is not None or fallback_total is not None:
            used = _used_gb(fallback_free, fallback_total)
            return QbDiskInfo(
                configured=False,
                ok=True,
                free_gb=fallback_free,
                total_gb=fallback_total,
                used_gb=used,
                message="使用环境变量 DISK_FREE_GB / DISK_TOTAL_GB。",
                source="env",
            )
        return QbDiskInfo(configured=False, ok=False, message="未配置 qB Web API。")

    try:
        state = _read_qb_server_state(url)
    except (QbittorrentError, TimeoutError, OSError, ValueError) as exc:
        return QbDiskInfo(
            configured=True,
            ok=False,
            message=f"qB 磁盘读取失败：{exc}",
            source="qb",
        )

    free_gb = _bytes_to_gib(_first_number(state, "free_space_on_disk", "freeSpaceOnDisk", "free_space"))
    total_gb = _bytes_to_gib(_first_number(state, "total_space", "totalSpace", "total_space_on_disk"))
    used_gb = _used_gb(free_gb, total_gb)
    if free_gb is None:
        return QbDiskInfo(
            configured=True,
            ok=False,
            message="qB 返回中没有 free_space_on_disk。",
            source="qb",
        )
    return QbDiskInfo(
        configured=True,
        ok=True,
        free_gb=free_gb,
        total_gb=total_gb,
        used_gb=used_gb,
        message="来自 qB Web API。",
        source="qb",
    )


def _read_qb_server_state(url: str) -> dict[str, Any]:
    timeout = env_float("QBITTORRENT_TIMEOUT", env_float("QB_TIMEOUT", 3.0)) or 3.0
    client = QbittorrentClient(
        base_url=url,
        username=first_env("QBITTORRENT_USERNAME", "QB_USERNAME"),
        password=first_env("QBITTORRENT_PASSWORD", "QB_PASSWORD"),
        timeout=timeout,
    )
    return client.read_server_state()


def _first_number(data: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = data.get(key)
        if value in (None, ""):
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _result_data(payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def _to_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    parsed = _to_float(value)
    return int(parsed) if parsed is not None else None


def _bytes_to_gib(value: float | None) -> float | None:
    if value is None:
        return None
    return value / BYTES_PER_GIB if value > 1_000_000 else value


def _used_gb(free_gb: float | None, total_gb: float | None) -> float | None:
    if free_gb is None or total_gb is None:
        return None
    return max(total_gb - free_gb, 0.0)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
