"""Regional endpoint profiles and runtime configuration for suuntoium."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RegionProfile:
    code: str
    api_host: str
    telemetry_host: str
    app_id: str
    build_code: str
    locale: str

    @property
    def user_agent(self) -> str:
        return f"{self.app_id}/{self.build_code}"


PROFILES: dict[str, RegionProfile] = {
    "cn": RegionProfile(
        code="cn",
        api_host="https://api.suunto.cn/apiserver/v1/",
        telemetry_host="https://247.suunto-operations.cn/",
        app_id="com.stt.android.suunto.china",
        build_code="6006004",
        locale="zh-CN",
    ),
    "global": RegionProfile(
        code="global",
        api_host="https://api.sports-tracker.com/apiserver/v1/",
        telemetry_host="https://247.sports-tracker.com/",
        app_id="com.stt.android.suunto",
        build_code="6008013",
        locale="en",
    ),
}

DEFAULT_REGION = "cn"
DEFAULT_TIMEOUT = 30.0


def resolve_profile(region: str | None = None) -> RegionProfile:
    """Resolve active region profile, honoring SUUNTOIUM_* environment overrides."""
    code = (region or os.environ.get("SUUNTOIUM_REGION") or DEFAULT_REGION).strip().lower()
    if code not in PROFILES:
        raise ValueError(f"Unsupported region {code!r}. Expected 'cn' or 'global'.")
    base = PROFILES[code]
    api_host = os.environ.get("SUUNTOIUM_API_BASE") or base.api_host
    telemetry_host = os.environ.get("SUUNTOIUM_TELEMETRY_BASE") or base.telemetry_host
    return RegionProfile(
        code=base.code,
        api_host=api_host,
        telemetry_host=telemetry_host,
        app_id=base.app_id,
        build_code=base.build_code,
        locale=base.locale,
    )


def default_session_file() -> Path:
    """Return path to the persisted local credentials file."""
    override = os.environ.get("SUUNTOIUM_SESSION_FILE")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "suuntoium" / "session.json"
    return Path.home() / ".config" / "suuntoium" / "session.json"
