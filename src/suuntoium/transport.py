"""HTTP transport and API response envelope handling for suuntoium."""

from __future__ import annotations

import gzip
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from .config import DEFAULT_TIMEOUT, PROFILES, RegionProfile


class SuuntoiumError(RuntimeError):
    """Typed error surfaced by suuntoium HTTP/API operations."""

    def __init__(
        self,
        kind: str,
        detail: str,
        *,
        hint: str = "",
        status_code: int = 0,
        exit_code: int = 1,
    ) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.hint = hint
        self.status_code = status_code
        self.exit_code = exit_code

    def __str__(self) -> str:
        msg = f"[{self.kind}] {self.detail}"
        return f"{msg}\nHint: {self.hint}" if self.hint else msg


def _preview_bytes(raw: bytes, limit: int = 240) -> str:
    text = raw.decode("utf-8", errors="replace").strip()
    return text[:limit] + "…" if len(text) > limit else text


def unwrap_envelope(raw: bytes) -> tuple[Any, Any]:
    """Decode standard Suunto API JSON envelope `{"error", "metadata", "payload"}`."""
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise SuuntoiumError("BAD_RESPONSE", f"Failed to parse JSON response: {exc}", exit_code=5) from exc

    if not isinstance(parsed, dict):
        return parsed, None

    err = parsed.get("error")
    if err is not None:
        if isinstance(err, dict):
            code = err.get("code", "")
            desc = err.get("description") or err.get("message") or str(err)
            raise SuuntoiumError("API_ERROR", f"Remote error {code}: {desc}", exit_code=5)
        raise SuuntoiumError("API_ERROR", f"Remote error: {err}", exit_code=5)

    return parsed.get("payload"), parsed.get("metadata")


@dataclass
class HttpTransport:
    base_url: str
    session_token: str = ""
    user_agent: str = PROFILES["cn"].user_agent
    locale: str = PROFILES["cn"].locale
    timeout: float = DEFAULT_TIMEOUT

    def __post_init__(self) -> None:
        if not self.base_url.endswith("/"):
            self.base_url += "/"

    @classmethod
    def from_profile(
        cls,
        profile: RegionProfile,
        *,
        session_token: str = "",
        telemetry: bool = False,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> "HttpTransport":
        return cls(
            base_url=profile.telemetry_host if telemetry else profile.api_host,
            session_token=session_token,
            user_agent=profile.user_agent,
            locale=profile.locale,
            timeout=timeout,
        )

    def build_url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        return self.base_url + path.lstrip("/")

    def send(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        decompress: bool = False,
    ) -> bytes:
        url = self.build_url(path)
        req_headers = {
            "User-Agent": self.user_agent,
            "Accept-Language": self.locale,
        }
        if self.session_token:
            req_headers["STTAuthorization"] = self.session_token
        if headers:
            req_headers.update(headers)

        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = resp.read()
                encoding = (resp.headers.get("Content-Encoding") or "").lower()
                if decompress or "gzip" in encoding or data[:2] == b"\x1f\x8b":
                    try:
                        return gzip.decompress(data)
                    except OSError:
                        return data
                return data
        except urllib.error.HTTPError as exc:
            err_raw = b""
            try:
                err_raw = exc.read()
            except Exception:
                pass
            code = exc.code
            if code == 401:
                raise SuuntoiumError(
                    "AUTH_REQUIRED",
                    f"Session expired or unauthorized (HTTP 401): {_preview_bytes(err_raw)}",
                    hint="Run `suuntoium login --phone <mobile>` to refresh your session.",
                    status_code=401,
                    exit_code=4,
                ) from exc
            if code == 403:
                raise SuuntoiumError(
                    "FORBIDDEN",
                    f"Access denied (HTTP 403): {_preview_bytes(err_raw)}",
                    status_code=403,
                    exit_code=7,
                ) from exc
            if code == 404:
                raise SuuntoiumError(
                    "NOT_FOUND",
                    f"Resource not found (HTTP 404): {_preview_bytes(err_raw)}",
                    status_code=404,
                    exit_code=6,
                ) from exc
            raise SuuntoiumError(
                "SERVER_ERROR",
                f"HTTP {code}: {_preview_bytes(err_raw)}",
                status_code=code,
                exit_code=5,
            ) from exc
        except urllib.error.URLError as exc:
            raise SuuntoiumError("NETWORK", f"Connection failed for {url}: {exc.reason}", exit_code=3) from exc
        except TimeoutError as exc:
            raise SuuntoiumError("NETWORK", f"Request timed out for {url}", exit_code=3) from exc
