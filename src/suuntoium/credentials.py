"""Local credential storage for persistent suuntoium sessions."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import PROFILES, RegionProfile, default_session_file


class SessionNotFoundError(RuntimeError):
    """Raised when no local session file exists yet."""


@dataclass
class StoredSession:
    session_token: str
    username: str = ""
    email: str = ""
    phone: str = ""
    user_key: str = ""
    country: str = ""
    region: str = "cn"
    api_host: str = ""
    telemetry_host: str = ""
    clock_offset_ms: int = 0
    saved_at: str = ""

    def active_profile(self) -> RegionProfile:
        base = PROFILES.get(self.region, PROFILES["cn"])
        return RegionProfile(
            code=base.code,
            api_host=self.api_host or base.api_host,
            telemetry_host=self.telemetry_host or base.telemetry_host,
            app_id=base.app_id,
            build_code=base.build_code,
            locale=base.locale,
        )


def save_credentials(sess: StoredSession) -> Path:
    sess.saved_at = datetime.now(timezone.utc).isoformat()
    path = default_session_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(sess), indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def load_credentials() -> StoredSession:
    path = default_session_file()
    if not path.exists():
        raise SessionNotFoundError(
            f"No saved session found at {path}. Run `suuntoium login --phone <mobile>` first."
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    # Support both suuntoium schema and legacy key aliases seamlessly
    token = data.get("session_token") or data.get("sessionkey") or ""
    if not token:
        raise SessionNotFoundError(f"Session file {path} is missing a session token.")
    return StoredSession(
        session_token=token,
        username=data.get("username", ""),
        email=data.get("email", ""),
        phone=data.get("phone", ""),
        user_key=data.get("user_key") or data.get("userKey", ""),
        country=data.get("country", ""),
        region=data.get("region", "cn"),
        api_host=data.get("api_host") or data.get("api_base", ""),
        telemetry_host=data.get("telemetry_host") or data.get("timeline_base", ""),
        clock_offset_ms=int(data.get("clock_offset_ms") or data.get("server_time_offset_ms", 0)),
        saved_at=data.get("saved_at", ""),
    )


def delete_credentials() -> bool:
    path = default_session_file()
    if path.exists():
        path.unlink()
        return True
    return False
