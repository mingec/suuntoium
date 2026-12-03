"""Domain services for Suunto CN & Global: Auth, Profile, Workouts (FIT/SML), and 24/7 Health Telemetry."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any, Callable

from .crypto import (
    FALLBACK_OTP_SALT,
    compute_totp,
    epoch_ms,
    format_e164_phone,
    generate_nonce,
    sign_login_payload,
)
from .transport import HttpTransport, SuuntoiumError, unwrap_envelope

HEALTH_STREAMS: tuple[str, ...] = ("sleep", "activity", "recovery", "sleepstages")

SPORT_NAMES: dict[int, str] = {
    0: "Walking",
    1: "Running",
    2: "Cycling",
    3: "XC Skiing",
    10: "MTB",
    11: "Hiking",
    13: "Alpine Skiing",
    15: "Rowing",
    17: "Indoor",
    21: "Swimming",
    22: "Trail Running",
    23: "Gym",
    24: "Nordic Walking",
    29: "Climbing",
    30: "Snowboarding",
    32: "Fitness",
    51: "Yoga",
    52: "Treadmill",
    53: "Indoor Cycling",
    54: "Open Water",
    55: "Triathlon",
    82: "Jump Rope",
}


def sport_label(activity_id: int | None) -> str:
    if activity_id is None:
        return "Unknown"
    return SPORT_NAMES.get(int(activity_id), f"Sport#{activity_id}")


def _call_with_otp_fallback(fn: Callable[[str], bytes], salt: str, clock_offset_ms: int = 0) -> bytes:
    """Send a TOTP-protected request with `salt`, retrying once with the dummy salt on 401/403."""
    code = compute_totp(salt, offset_ms=clock_offset_ms)
    try:
        return fn(code)
    except SuuntoiumError as exc:
        if exc.status_code in (401, 403) and salt != FALLBACK_OTP_SALT:
            return fn(compute_totp(FALLBACK_OTP_SALT, offset_ms=clock_offset_ms))
        raise


def sync_clock_offset(http: HttpTransport) -> int:
    """Measure server_time - local_time in milliseconds (returns 0 on failure)."""
    try:
        t0 = epoch_ms()
        raw = http.send("GET", "servertime")
        t1 = epoch_ms()
        payload, _ = unwrap_envelope(raw)
        if isinstance(payload, (int, float)):
            srv = int(payload)
        elif isinstance(payload, dict):
            srv = int(payload.get("time") or payload.get("serverTime") or 0)
        else:
            return 0
        return srv - ((t0 + t1) // 2) if srv > 0 else 0
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# Authentication (China Phone+SMS & Global/CN Email+Password)
# ---------------------------------------------------------------------------

def request_sms_code(
    http: HttpTransport,
    phone: str,
    *,
    clock_offset_ms: int = 0,
    normalize: bool = True,
) -> tuple[str, bool]:
    """Trigger an SMS verification code for a Suunto China mobile account."""
    e164 = format_e164_phone(phone) if normalize else phone.strip()
    query = urllib.parse.urlencode({"phonenumber": e164})
    path = f"auth/sms?{query}"

    raw = _call_with_otp_fallback(
        lambda otp: http.send("POST", path, body=b"", headers={"x-totp": otp}),
        e164,
        clock_offset_ms,
    )
    payload, _ = unwrap_envelope(raw)
    # Note: CN server may return payload=false or null even when SMS is dispatched (HTTP 200 & error=null).
    return e164, True if payload is None else bool(payload)


def confirm_sms_code(
    http: HttpTransport,
    phone: str,
    pin: str,
    *,
    clock_offset_ms: int = 0,
    normalize: bool = True,
) -> str:
    """Verify the received SMS PIN and return the short-lived phone verification token."""
    e164 = format_e164_phone(phone) if normalize else phone.strip()
    query = urllib.parse.urlencode({"phonenumber": e164, "pin": pin.strip()})
    path = f"auth/sms/verify?{query}"

    raw = _call_with_otp_fallback(
        lambda otp: http.send("POST", path, body=b"", headers={"x-totp": otp}),
        e164,
        clock_offset_ms,
    )
    token, _ = unwrap_envelope(raw)
    if not isinstance(token, str) or not token:
        raise SuuntoiumError("BAD_RESPONSE", f"Missing phone verification token in response: {token!r}", exit_code=5)
    return token


def authenticate_phone(
    http: HttpTransport,
    phone: str,
    verification_token: str,
    *,
    clock_offset_ms: int = 0,
    normalize: bool = True,
) -> dict[str, Any]:
    """Exchange a verified phone token for a persistent session key."""
    e164 = format_e164_phone(phone) if normalize else phone.strip()
    body = urllib.parse.urlencode({"l": e164}).encode("utf-8")

    raw = _call_with_otp_fallback(
        lambda otp: http.send(
            "POST",
            "login2",
            body=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "x-totp": otp,
                "X-Phone-Number-Verification": verification_token,
            },
        ),
        e164,
        clock_offset_ms,
    )
    try:
        session = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise SuuntoiumError("BAD_RESPONSE", f"Invalid login2 response: {exc}", exit_code=5) from exc
    if not isinstance(session, dict) or not session.get("sessionkey"):
        raise SuuntoiumError("AUTH_REQUIRED", f"Login failed (no sessionkey returned): {session}", exit_code=4)
    return session


def authenticate_email(
    http: HttpTransport,
    email: str,
    password: str,
    *,
    app_id: str,
    clock_offset_ms: int = 0,
) -> dict[str, Any]:
    """Authenticate using email and password against /login2."""
    otp = compute_totp(email, offset_ms=clock_offset_ms)
    sig = sign_login_payload("login2", [("l", email), ("p", password), ("totp", otp)], app_id)
    form = {
        "l": email,
        "p": password,
        "totp": otp,
        "timestamp": str(epoch_ms()),
        "salt": generate_nonce(),
        "signature": sig,
    }
    raw = http.send(
        "POST",
        "login2",
        body=urllib.parse.urlencode(form).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "x-login-email-verification-enabled": "true",
        },
    )
    try:
        session = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise SuuntoiumError("BAD_RESPONSE", f"Invalid login2 response: {exc}", exit_code=5) from exc
    if not isinstance(session, dict) or not session.get("sessionkey"):
        raise SuuntoiumError("AUTH_REQUIRED", f"Login failed (no sessionkey returned): {session}", exit_code=4)
    return session


def revoke_session(http: HttpTransport) -> None:
    http.send("GET", "logout")


# ---------------------------------------------------------------------------
# User Profile
# ---------------------------------------------------------------------------

def get_profile(http: HttpTransport) -> dict[str, Any]:
    payload, _ = unwrap_envelope(http.send("GET", "user"))
    return payload if isinstance(payload, dict) else {"payload": payload}


# ---------------------------------------------------------------------------
# Workouts, Raw FIT, and SML Telemetry
# ---------------------------------------------------------------------------

def fetch_workouts_page(
    http: HttpTransport,
    *,
    since_ms: int = 0,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    raw = http.send("GET", f"workouts?since={since_ms}&limit={limit}&offset={offset}")
    payload, meta = unwrap_envelope(raw)
    items = payload if isinstance(payload, list) else []
    until = meta.get("until", 0) if isinstance(meta, dict) else 0
    return {"items": items, "until": until}


def fetch_all_workouts(
    http: HttpTransport,
    *,
    since_ms: int = 0,
    page_size: int = 100,
    max_pages: int = 100,
) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    seen: set[str] = set()
    offset = 0
    for _ in range(max_pages):
        page = fetch_workouts_page(http, since_ms=since_ms, limit=page_size, offset=offset)
        batch = page["items"]
        if not batch:
            break
        added = 0
        for row in batch:
            key = str(row.get("key") or "")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            collected.append(row)
            added += 1
        if len(batch) < page_size or added == 0:
            break
        offset += len(batch)
    return collected


def fetch_workout_detail(http: HttpTransport, workout_key: str) -> dict[str, Any]:
    payload, _ = unwrap_envelope(http.send("GET", f"workouts/{urllib.parse.quote(workout_key, safe='')}"))
    return payload if isinstance(payload, dict) else {"payload": payload}


def fetch_workout_stats(http: HttpTransport, username: str) -> dict[str, Any]:
    payload, _ = unwrap_envelope(http.send("GET", f"workouts/{urllib.parse.quote(username, safe='')}/stats"))
    return payload if isinstance(payload, dict) else {"payload": payload}


def download_fit(http: HttpTransport, workout_key: str) -> bytes:
    """Download raw binary .fit telemetry for a workout."""
    return http.send("GET", f"workout/exportFit/{urllib.parse.quote(workout_key, safe='')}")


def download_sml(http: HttpTransport, workout_key: str) -> bytes:
    """Download raw SML JSON telemetry for a workout."""
    return http.send("GET", f"workouts/{urllib.parse.quote(workout_key, safe='')}/sml")


# ---------------------------------------------------------------------------
# 24/7 Health & Recovery Telemetry (sleep, activity, recovery, sleepstages)
# ---------------------------------------------------------------------------

def download_health_stream(
    telemetry_http: HttpTransport,
    stream: str,
    *,
    since_ms: int = 0,
) -> bytes:
    """Fetch a 24/7 health telemetry stream as decompressed NDJSON bytes."""
    if stream not in HEALTH_STREAMS:
        raise ValueError(f"Unsupported health stream {stream!r}. Choose one of: {', '.join(HEALTH_STREAMS)}")
    return telemetry_http.send("GET", f"v1/{stream}/export?since={since_ms}", decompress=True)
