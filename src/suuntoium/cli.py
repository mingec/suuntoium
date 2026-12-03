"""Command-line interface for suuntoium."""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__, services
from .config import DEFAULT_TIMEOUT, RegionProfile, default_session_file, resolve_profile
from .credentials import (
    SessionNotFoundError,
    StoredSession,
    delete_credentials,
    load_credentials,
    save_credentials,
)
from .crypto import format_e164_phone
from .timeutil import format_duration_hms, format_local_dt, parse_time_bound
from .transport import HttpTransport, SuuntoiumError


def _emit_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _clients(args: argparse.Namespace) -> tuple[HttpTransport, HttpTransport, StoredSession]:
    sess = load_credentials()
    profile: RegionProfile = resolve_profile(args.region) if args.region else sess.active_profile()
    api_http = HttpTransport.from_profile(
        profile, session_token=sess.session_token, telemetry=False, timeout=args.timeout
    )
    tel_http = HttpTransport.from_profile(
        profile, session_token=sess.session_token, telemetry=True, timeout=args.timeout
    )
    return api_http, tel_http, sess


def _make_fit_name(workout: dict[str, Any]) -> str:
    key = str(workout.get("key") or "workout")
    start_ms = int(workout.get("startTime") or 0)
    if start_ms > 0:
        day = datetime.fromtimestamp(start_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
        return f"{day}_{key}.fit"
    return f"{key}.fit"


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def handle_login(args: argparse.Namespace) -> int:
    profile = resolve_profile(args.region)
    http = HttpTransport.from_profile(profile, timeout=args.timeout)
    offset = services.sync_clock_offset(http)

    if args.phone:
        e164 = format_e164_phone(args.phone)
        if not args.pin:
            services.request_sms_code(http, e164, clock_offset_ms=offset, normalize=False)
            print(f"短信验证码已发送至 {e164}", file=sys.stderr)
            if args.send_only:
                return 0
            pin = input("请输入短信验证码: ").strip()
            if not pin:
                print("验证码不能为空。", file=sys.stderr)
                return 2
        else:
            pin = args.pin.strip()

        verify_token = services.confirm_sms_code(http, e164, pin, clock_offset_ms=offset, normalize=False)
        remote = services.authenticate_phone(http, e164, verify_token, clock_offset_ms=offset, normalize=False)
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
    elif args.email:
        pwd = sys.stdin.readline().rstrip("\r\n") if args.password_stdin else getpass.getpass("Password: ")
        remote = services.authenticate_email(
            http, args.email, pwd, app_id=profile.app_id, clock_offset_ms=offset
        )
        sess = StoredSession(
            session_token=remote["sessionkey"],
            username=remote.get("username", ""),
            email=remote.get("email") or args.email,
            user_key=remote.get("userKey", ""),
            country=remote.get("country", ""),
            region=profile.code,
            api_host=profile.api_host,
            telemetry_host=profile.telemetry_host,
            clock_offset_ms=offset,
        )
    else:
        print("请提供 --phone <手机号>（中国区短信登录）或 --email <邮箱>（密码登录）。", file=sys.stderr)
        return 2

    saved = save_credentials(sess)
    print(f"登录成功: username={sess.username} region={sess.region} (已持久化至 {saved})", file=sys.stderr)
    safe = {k: v for k, v in remote.items() if k != "sessionkey"}
    safe["session_preview"] = sess.session_token[:6] + "…"
    safe["region"] = sess.region
    _emit_json(safe)
    return 0


def handle_logout(args: argparse.Namespace) -> int:
    try:
        api_http, _, _ = _clients(args)
        try:
            services.revoke_session(api_http)
        except SuuntoiumError:
            pass
    except SessionNotFoundError:
        pass
    removed = delete_credentials()
    print(f"Session cleared (removed={removed}, path={default_session_file()})", file=sys.stderr)
    return 0


def handle_whoami(args: argparse.Namespace) -> int:
    api_http, _, sess = _clients(args)
    profile = services.get_profile(api_http)
    profile["_region"] = sess.region
    profile["_api_host"] = sess.active_profile().api_host
    _emit_json(profile)
    return 0


def handle_workouts_list(args: argparse.Namespace) -> int:
    api_http, _, _ = _clients(args)
    since_ms = parse_time_bound(args.since)
    if args.all:
        items = services.fetch_all_workouts(api_http, since_ms=since_ms)
        payload = {"items": items, "count": len(items)}
    else:
        payload = services.fetch_workouts_page(api_http, since_ms=since_ms, limit=args.limit, offset=args.offset)
        items = payload["items"]

    if args.json:
        _emit_json(payload)
        return 0

    print(f"{'Date':<17} {'Sport':<14} {'Distance':>10} {'Duration':>10} {'Ascent':>8}  Key")
    print("-" * 86)
    for w in items:
        date_s = format_local_dt(int(w.get("startTime") or 0))
        sport = services.sport_label(w.get("activityId"))
        km = float(w.get("totalDistance") or 0) / 1000.0
        dur = format_duration_hms(float(w.get("totalTime") or 0))
        asc = float(w.get("totalAscent") or 0)
        key = w.get("key", "")
        print(f"{date_s:<17} {sport:<14} {km:>7.2f} km {dur:>10} {asc:>6.0f} m  {key}")
    print(f"\nTotal: {len(items)} workout(s)")
    return 0


def handle_workouts_get(args: argparse.Namespace) -> int:
    api_http, _, _ = _clients(args)
    _emit_json(services.fetch_workout_detail(api_http, args.key))
    return 0


def handle_workouts_fit(args: argparse.Namespace) -> int:
    api_http, _, _ = _clients(args)
    key = args.key
    if args.latest or not key:
        page = services.fetch_workouts_page(api_http, limit=1)
        if not page["items"]:
            print("No workouts found on this account.", file=sys.stderr)
            return 6
        latest = page["items"][0]
        key = str(latest["key"])
        default_name = _make_fit_name(latest)
    else:
        default_name = f"{key}.fit"

    raw = services.download_fit(api_http, key)
    out = Path(args.output).expanduser() if args.output else Path(default_name)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(raw)
    print(f"Saved FIT ({len(raw)} bytes) -> {out}", file=sys.stderr)
    return 0


def handle_workouts_sml(args: argparse.Namespace) -> int:
    api_http, _, _ = _clients(args)
    raw = services.download_sml(api_http, args.key)
    if args.output:
        out = Path(args.output).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(raw)
        print(f"Saved SML ({len(raw)} bytes) -> {out}", file=sys.stderr)
    else:
        sys.stdout.buffer.write(raw)
    return 0


def handle_workouts_export_all(args: argparse.Namespace) -> int:
    api_http, _, _ = _clients(args)
    since_ms = parse_time_bound(args.since)
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    items = services.fetch_all_workouts(api_http, since_ms=since_ms)
    downloaded = skipped = failed = 0
    for idx, w in enumerate(items, 1):
        key = str(w.get("key") or "")
        if not key:
            continue
        target = out_dir / _make_fit_name(w)
        if target.exists() and not args.force:
            skipped += 1
            continue
        try:
            raw = services.download_fit(api_http, key)
            target.write_bytes(raw)
            downloaded += 1
            print(f"[{idx}/{len(items)}] Downloaded {target.name} ({len(raw)} bytes)", file=sys.stderr)
        except SuuntoiumError as exc:
            failed += 1
            print(f"[{idx}/{len(items)}] Failed {key}: {exc}", file=sys.stderr)

    _emit_json({
        "out_dir": str(out_dir.resolve()),
        "total_listed": len(items),
        "downloaded": downloaded,
        "skipped": skipped,
        "failed": failed,
    })
    return 0 if failed == 0 else 1


def handle_workouts_stats(args: argparse.Namespace) -> int:
    api_http, _, sess = _clients(args)
    username = args.username or sess.username or services.get_profile(api_http).get("username", "")
    _emit_json(services.fetch_workout_stats(api_http, username))
    return 0


def handle_health_stream(args: argparse.Namespace) -> int:
    _, tel_http, _ = _clients(args)
    since_ms = parse_time_bound(args.since)
    raw = services.download_health_stream(tel_http, args.stream, since_ms=since_ms)
    if args.out:
        out_dir = Path(args.out).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / f"{args.stream}.ndjson"
        target.write_bytes(raw)
        records = sum(1 for ln in raw.splitlines() if ln.strip())
        print(f"Saved {args.stream} ({records} records, {len(raw)} bytes) -> {target}", file=sys.stderr)
    elif args.output:
        target = Path(args.output).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        print(f"Saved {args.stream} ({len(raw)} bytes) -> {target}", file=sys.stderr)
    else:
        sys.stdout.buffer.write(raw)
    return 0


def handle_health_export_all(args: argparse.Namespace) -> int:
    _, tel_http, _ = _clients(args)
    since_ms = parse_time_bound(args.since)
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    report = {}
    for stream in services.HEALTH_STREAMS:
        try:
            raw = services.download_health_stream(tel_http, stream, since_ms=since_ms)
            target = out_dir / f"{stream}.ndjson"
            target.write_bytes(raw)
            records = sum(1 for ln in raw.splitlines() if ln.strip())
            report[stream] = {"file": str(target.resolve()), "bytes": len(raw), "records": records}
            print(f"Exported {stream}: {records} records ({len(raw)} bytes) -> {target}", file=sys.stderr)
        except SuuntoiumError as exc:
            report[stream] = {"error": str(exc)}
            print(f"Failed {stream}: {exc}", file=sys.stderr)
    _emit_json(report)
    return 0


def handle_mcp(args: argparse.Namespace) -> int:
    from .mcp import serve_stdio

    serve_stdio(default_region=args.region or "cn", timeout=args.timeout)
    return 0


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="suuntoium",
        description="suuntoium — Agent-ready CLI & MCP data hub for Suunto China (suunto.cn) & Global.",
    )
    parser.add_argument("--version", action="version", version=f"suuntoium {__version__}")
    parser.add_argument("--region", choices=("cn", "global"), default=None, help="Target region (default: cn)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="HTTP timeout in seconds")

    sub = parser.add_subparsers(dest="command", required=True)

    # login
    p_login = sub.add_parser("login", help="Sign in with CN mobile+SMS or email+password")
    p_login.add_argument("--phone", help="Mobile number for CN SMS login (auto-adds +86 for 11-digit numbers)")
    p_login.add_argument("--pin", help="SMS verification PIN (if already received)")
    p_login.add_argument("--send-only", action="store_true", help="Dispatch SMS code and exit")
    p_login.add_argument("--email", help="Account email for password login")
    p_login.add_argument("--password-stdin", action="store_true", help="Read password from stdin")
    p_login.set_defaults(func=handle_login)

    # logout
    p_logout = sub.add_parser("logout", help="Revoke and delete saved session")
    p_logout.set_defaults(func=handle_logout)

    # whoami
    p_who = sub.add_parser("whoami", help="Show authenticated Suunto profile")
    p_who.set_defaults(func=handle_whoami)

    # workouts
    p_wo = sub.add_parser("workouts", help="Query workouts and export raw FIT / SML telemetry")
    wo_sub = p_wo.add_subparsers(dest="workouts_cmd", required=True)

    p_wl = wo_sub.add_parser("list", help="List workouts")
    p_wl.add_argument("--since", default="", help="Lower time bound (e.g. 7d, 30d, 2026-01-01, today)")
    p_wl.add_argument("--limit", type=int, default=20, help="Page size (max 100)")
    p_wl.add_argument("--offset", type=int, default=0, help="Pagination offset")
    p_wl.add_argument("--all", action="store_true", help="Fetch all matching pages")
    p_wl.add_argument("--json", action="store_true", help="Emit raw JSON")
    p_wl.set_defaults(func=handle_workouts_list)

    p_wg = wo_sub.add_parser("get", help="Fetch full workout metadata JSON")
    p_wg.add_argument("key", help="Workout key")
    p_wg.set_defaults(func=handle_workouts_get)

    p_wf = wo_sub.add_parser("fit", help="Download a workout's raw .fit file")
    p_wf.add_argument("key", nargs="?", default="", help="Workout key (omit with --latest)")
    p_wf.add_argument("--latest", action="store_true", help="Download the most recent workout's .fit")
    p_wf.add_argument("-o", "--output", help="Destination .fit path")
    p_wf.set_defaults(func=handle_workouts_fit)

    p_wsml = wo_sub.add_parser("sml", help="Download a workout's raw SML JSON telemetry")
    p_wsml.add_argument("key", help="Workout key")
    p_wsml.add_argument("-o", "--output", help="Destination file path (default: stdout)")
    p_wsml.set_defaults(func=handle_workouts_sml)

    p_wexp = wo_sub.add_parser("export-all", help="Batch download all workout .fit files to a folder")
    p_wexp.add_argument("--since", default="", help="Lower time bound (e.g. 30d, 2026-01-01)")
    p_wexp.add_argument("--out", required=True, help="Output directory")
    p_wexp.add_argument("--force", action="store_true", help="Overwrite existing .fit files")
    p_wexp.set_defaults(func=handle_workouts_export_all)

    p_wst = wo_sub.add_parser("stats", help="Show aggregate lifetime workout statistics")
    p_wst.add_argument("--username", default="", help="Username (defaults to current account)")
    p_wst.set_defaults(func=handle_workouts_stats)

    # health (24/7 telemetry, also aliased as wellness)
    p_health = sub.add_parser(
        "health",
        aliases=["wellness"],
        help="Export 24/7 daily health telemetry (sleep, activity, recovery, sleepstages)",
    )
    h_sub = p_health.add_subparsers(dest="health_cmd", required=True)

    for stream in services.HEALTH_STREAMS:
        ps = h_sub.add_parser(stream, help=f"Export 24/7 {stream} NDJSON stream")
        ps.add_argument("--since", default="", help="Lower time bound (e.g. 7d, 30d, 2026-01-01)")
        ps.add_argument("-o", "--output", help="Output file path")
        ps.add_argument("--out", help="Output directory (writes <dir>/<stream>.ndjson)")
        ps.set_defaults(func=handle_health_stream, stream=stream)

    p_hall = h_sub.add_parser("export-all", help="Export all 4 daily 24/7 health streams to a folder")
    p_hall.add_argument("--since", default="", help="Lower time bound (e.g. 30d, 2026-01-01)")
    p_hall.add_argument("--out", required=True, help="Output directory")
    p_hall.set_defaults(func=handle_health_export_all)

    # mcp
    p_mcp = sub.add_parser("mcp", help="Start stdio MCP server for AI Agents")
    p_mcp.set_defaults(func=handle_mcp)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SessionNotFoundError as exc:
        print(f"[AUTH_REQUIRED] {exc}", file=sys.stderr)
        return 4
    except SuuntoiumError as exc:
        print(str(exc), file=sys.stderr)
        return exc.exit_code
    except ValueError as exc:
        print(f"[USAGE] {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
