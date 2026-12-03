"""Zero-dependency stdio MCP server exposing Suunto China & Global raw telemetry to AI Agents."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__, services
from .config import DEFAULT_TIMEOUT, resolve_profile
from .credentials import StoredSession, load_credentials, save_credentials
from .crypto import format_e164_phone
from .timeutil import parse_time_bound
from .transport import HttpTransport

MCP_PROTOCOL_VERSION = "2024-11-05"

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "suuntoium_send_sms",
        "description": "Send an SMS verification code to a Suunto China (suunto.cn) mobile phone number.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "phone": {"type": "string", "description": "Mobile number, e.g. 13800138000 or +8613800138000"},
            },
            "required": ["phone"],
        },
    },
    {
        "name": "suuntoium_login_phone",
        "description": "Verify the SMS PIN and persist a Suunto China session locally.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "phone": {"type": "string", "description": "Mobile number used in suuntoium_send_sms"},
                "pin": {"type": "string", "description": "SMS verification code"},
            },
            "required": ["phone", "pin"],
        },
    },
    {
        "name": "suuntoium_whoami",
        "description": "Return the authenticated Suunto user profile and active region.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "suuntoium_list_workouts",
        "description": "List workouts with full summary metadata (sport, distance, duration, ascent, HR, TSS, key).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {"type": "string", "description": "Optional lower bound, e.g. '7d', '30d', '2026-01-01'"},
                "limit": {"type": "integer", "default": 20},
                "offset": {"type": "integer", "default": 0},
            },
        },
    },
    {
        "name": "suuntoium_get_workout",
        "description": "Fetch detailed JSON metadata and extensions for a single workout by key.",
        "inputSchema": {
            "type": "object",
            "properties": {"key": {"type": "string", "description": "Workout key"}},
            "required": ["key"],
        },
    },
    {
        "name": "suuntoium_workout_stats",
        "description": "Fetch lifetime aggregate workout statistics grouped by sport.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "suuntoium_export_fit",
        "description": "Download a workout's raw binary .fit file to disk (pass key or set latest=true).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "Workout key (optional when latest=true)"},
                "latest": {"type": "boolean", "default": False, "description": "Export the most recent workout"},
                "output_path": {"type": "string", "description": "Destination .fit file path"},
            },
            "required": ["output_path"],
        },
    },
    {
        "name": "suuntoium_export_sml",
        "description": "Download a workout's complete raw SML JSON telemetry to disk.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "Workout key"},
                "output_path": {"type": "string", "description": "Destination .json file path"},
            },
            "required": ["key", "output_path"],
        },
    },
    {
        "name": "suuntoium_export_all_fits",
        "description": "Batch export all workout .fit files since a time bound into a local directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "out_dir": {"type": "string", "description": "Target directory"},
                "since": {"type": "string", "description": "Optional lower bound (e.g. '30d', '2026-01-01')"},
                "force": {"type": "boolean", "default": False},
            },
            "required": ["out_dir"],
        },
    },
    {
        "name": "suuntoium_get_health",
        "description": "Fetch raw 24/7 health telemetry (sleep, activity, recovery, sleepstages) for Agent analysis.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "stream": {"type": "string", "enum": list(services.HEALTH_STREAMS)},
                "since": {"type": "string", "description": "Optional lower bound (e.g. '7d', '30d', '2026-01-01')"},
                "output_path": {"type": "string", "description": "Optional path to also persist raw NDJSON"},
                "max_records": {"type": "integer", "default": 50},
            },
            "required": ["stream"],
        },
    },
    {
        "name": "suuntoium_export_all_health",
        "description": "Export all 4 daily 24/7 health streams (sleep, activity, recovery, sleepstages) to a directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "out_dir": {"type": "string"},
                "since": {"type": "string"},
            },
            "required": ["out_dir"],
        },
    },
]


def _authed_transports(timeout: float) -> tuple[HttpTransport, HttpTransport, StoredSession]:
    sess = load_credentials()
    profile = sess.active_profile()
    api_http = HttpTransport.from_profile(profile, session_token=sess.session_token, telemetry=False, timeout=timeout)
    tel_http = HttpTransport.from_profile(profile, session_token=sess.session_token, telemetry=True, timeout=timeout)
    return api_http, tel_http, sess


def invoke_tool(
    name: str,
    args: dict[str, Any],
    *,
    default_region: str = "cn",
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    if name == "suuntoium_send_sms":
        profile = resolve_profile(default_region)
        http = HttpTransport.from_profile(profile, timeout=timeout)
        offset = services.sync_clock_offset(http)
        e164, _ = services.request_sms_code(http, args["phone"], clock_offset_ms=offset)
        return {"phone": e164, "dispatched": True, "next_step": "Call suuntoium_login_phone with phone and pin."}

    if name == "suuntoium_login_phone":
        profile = resolve_profile(default_region)
        http = HttpTransport.from_profile(profile, timeout=timeout)
        offset = services.sync_clock_offset(http)
        e164 = format_e164_phone(args["phone"])
        token = services.confirm_sms_code(http, e164, args["pin"], clock_offset_ms=offset, normalize=False)
        remote = services.authenticate_phone(http, e164, token, clock_offset_ms=offset, normalize=False)
        sess = StoredSession(
            session_token=remote["sessionkey"],
            username=remote.get("username", ""),
            email=remote.get("email", ""),
            phone=e164,
            user_key=remote.get("userKey", ""),
            country=remote.get("country", "CN" if profile.code == "cn" else ""),
            region=profile.code,
            api_host=profile.api_host,
            telemetry_host=profile.telemetry_host,
            clock_offset_ms=offset,
        )
        saved = save_credentials(sess)
        return {
            "logged_in": True,
            "username": sess.username,
            "phone": sess.phone,
            "region": sess.region,
            "session_file": str(saved),
        }

    api_http, tel_http, sess = _authed_transports(timeout)

    if name == "suuntoium_whoami":
        data = services.get_profile(api_http)
        data["_region"] = sess.region
        return data

    if name == "suuntoium_list_workouts":
        return services.fetch_workouts_page(
            api_http,
            since_ms=parse_time_bound(args.get("since")),
            limit=int(args.get("limit", 20)),
            offset=int(args.get("offset", 0)),
        )

    if name == "suuntoium_get_workout":
        return services.fetch_workout_detail(api_http, args["key"])

    if name == "suuntoium_workout_stats":
        username = sess.username or services.get_profile(api_http).get("username", "")
        return services.fetch_workout_stats(api_http, username)

    if name == "suuntoium_export_fit":
        key = args.get("key") or ""
        if args.get("latest") or not key:
            page = services.fetch_workouts_page(api_http, limit=1)
            if not page["items"]:
                raise ValueError("No workouts available on this account.")
            key = str(page["items"][0]["key"])
        raw = services.download_fit(api_http, key)
        out = Path(args["output_path"]).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(raw)
        return {"workout_key": key, "saved": str(out.resolve()), "bytes": len(raw)}

    if name == "suuntoium_export_sml":
        raw = services.download_sml(api_http, args["key"])
        out = Path(args["output_path"]).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(raw)
        return {"workout_key": args["key"], "saved": str(out.resolve()), "bytes": len(raw)}

    if name == "suuntoium_export_all_fits":
        since_ms = parse_time_bound(args.get("since"))
        out_dir = Path(args["out_dir"]).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        force = bool(args.get("force", False))
        items = services.fetch_all_workouts(api_http, since_ms=since_ms)
        downloaded = skipped = 0
        files = []
        for w in items:
            key = str(w.get("key") or "")
            if not key:
                continue
            start_ms = int(w.get("startTime") or 0)
            prefix = datetime.fromtimestamp(start_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") + "_" if start_ms else ""
            target = out_dir / f"{prefix}{key}.fit"
            if target.exists() and not force:
                skipped += 1
                continue
            raw = services.download_fit(api_http, key)
            target.write_bytes(raw)
            downloaded += 1
            files.append(str(target.resolve()))
        return {
            "out_dir": str(out_dir.resolve()),
            "total": len(items),
            "downloaded": downloaded,
            "skipped": skipped,
            "files": files[:50],
        }

    if name == "suuntoium_get_health":
        stream = args["stream"]
        raw = services.download_health_stream(tel_http, stream, since_ms=parse_time_bound(args.get("since")))
        if args.get("output_path"):
            out = Path(args["output_path"]).expanduser()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(raw)
        lines = [ln for ln in raw.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        cap = int(args.get("max_records", 50))
        records = []
        for ln in lines[:cap]:
            try:
                records.append(json.loads(ln))
            except json.JSONDecodeError:
                records.append(ln)
        return {
            "stream": stream,
            "total_records": len(lines),
            "returned_records": len(records),
            "truncated": len(lines) > cap,
            "records": records,
        }

    if name == "suuntoium_export_all_health":
        since_ms = parse_time_bound(args.get("since"))
        out_dir = Path(args["out_dir"]).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        result = {}
        for stream in services.HEALTH_STREAMS:
            raw = services.download_health_stream(tel_http, stream, since_ms=since_ms)
            target = out_dir / f"{stream}.ndjson"
            target.write_bytes(raw)
            records = sum(1 for ln in raw.splitlines() if ln.strip())
            result[stream] = {"file": str(target.resolve()), "bytes": len(raw), "records": records}
        return result

    raise ValueError(f"Unknown MCP tool: {name}")


def process_rpc_message(
    msg: dict[str, Any],
    *,
    default_region: str = "cn",
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any] | None:
    req_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "suuntoium", "version": __version__},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
    if method == "tools/call":
        try:
            res = invoke_tool(
                params.get("name", ""),
                params.get("arguments") or {},
                default_region=default_region,
                timeout=timeout,
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            }

    if req_id is None:
        return None
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def serve_stdio(*, default_region: str = "cn", timeout: float = DEFAULT_TIMEOUT) -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = process_rpc_message(msg, default_region=default_region, timeout=timeout)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()
