"""Unit and mock-transport integration tests for suuntoium."""

from __future__ import annotations

import gzip
import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

from suuntoium import services
from suuntoium.credentials import StoredSession, load_credentials, save_credentials
from suuntoium.crypto import (
    build_signing_secret,
    compute_hotp,
    derive_otp_key,
    format_e164_phone,
)
from suuntoium.mcp import process_rpc_message
from suuntoium.timeutil import parse_time_bound
from suuntoium.transport import HttpTransport


class CryptoAndTimeTests(unittest.TestCase):
    def test_signing_secret_derivation(self) -> None:
        expected_hex = (
            "77764342455243417a3730794252723964531c7e2b5803454d394c5564065765"
            "451d774e5c4b666f2059584252402d002e01efbfbdefbfbdefbfbd5f12633667"
            "570c5e7a2e505515245a2d4d204a230c577f6e253437050c57791376"
        )
        got_hex = build_signing_secret("com.stt.android.suunto").encode("utf-8").hex()
        self.assertEqual(got_hex, expected_hex)

    def test_otp_key_and_hotp_vector(self) -> None:
        key = derive_otp_key("alice@example.com")
        self.assertEqual(
            key.hex(),
            "15d70cdb1125776ce85e91af922c2ba6db8917d994bf2a283fc5b249acf72e8e",
        )
        self.assertEqual(compute_hotp(key, 1_000_000), "215251")

    def test_e164_phone_normalization(self) -> None:
        self.assertEqual(format_e164_phone("13800138000"), "+8613800138000")
        self.assertEqual(format_e164_phone("+86 138-0013-8000"), "+8613800138000")
        self.assertEqual(format_e164_phone("8613800138000"), "+8613800138000")

    def test_time_bound_parser(self) -> None:
        self.assertEqual(parse_time_bound(""), 0)
        self.assertEqual(parse_time_bound("1700000000"), 1_700_000_000_000)
        self.assertEqual(parse_time_bound("2026-01-01"), 1_767_225_600_000)
        self.assertGreater(parse_time_bound("7d"), 0)


class _StubResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self._body = body
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_StubResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


def _stub_urlopen(req, timeout=30.0):
    parsed = urllib.parse.urlparse(req.full_url)
    qs = urllib.parse.parse_qs(parsed.query)
    headers = {k.lower(): v for k, v in req.header_items()}
    method = req.get_method()
    body = req.data or b""

    if method == "POST":
        if parsed.path == "/apiserver/v1/auth/sms":
            assert headers.get("x-totp") and len(headers["x-totp"]) == 6
            assert qs.get("phonenumber") == ["+8613800138000"]
            return _StubResponse(json.dumps({"error": None, "payload": False}).encode())

        if parsed.path == "/apiserver/v1/auth/sms/verify":
            assert headers.get("x-totp") and len(headers["x-totp"]) == 6
            assert qs.get("phonenumber") == ["+8613800138000"]
            assert qs.get("pin") == ["654321"]
            return _StubResponse(json.dumps({"error": None, "payload": "verify-tok-abc"}).encode())

        if parsed.path == "/apiserver/v1/login2":
            assert headers.get("x-totp") and len(headers["x-totp"]) == 6
            assert headers.get("x-phone-number-verification") == "verify-tok-abc"
            form = urllib.parse.parse_qs(body.decode())
            assert form.get("l") == ["+8613800138000"]
            return _StubResponse(
                json.dumps({
                    "sessionkey": "cn-tok-987654",
                    "username": "runner_cn",
                    "userKey": "uk_101",
                    "country": "CN",
                }).encode()
            )

    if method == "GET":
        if parsed.path == "/apiserver/v1/servertime":
            return _StubResponse(json.dumps({"error": None, "payload": 1700000000000}).encode())

        if headers.get("sttauthorization") != "cn-tok-987654":
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"unauthorized"))

        if parsed.path == "/apiserver/v1/user":
            return _StubResponse(json.dumps({"error": None, "payload": {"username": "runner_cn", "country": "CN"}}).encode())

        if parsed.path == "/apiserver/v1/workouts":
            return _StubResponse(
                json.dumps({
                    "error": None,
                    "metadata": {"until": 1700000000000},
                    "payload": [
                        {
                            "key": "wk_latest",
                            "activityId": 1,
                            "startTime": 1767225600000,
                            "totalDistance": 10000.0,
                            "totalTime": 3000.0,
                            "totalAscent": 45.0,
                        }
                    ],
                }).encode()
            )

        if parsed.path == "/apiserver/v1/workout/exportFit/wk_latest":
            return _StubResponse(b".FIT_RAW_BYTES", headers={"Content-Type": "application/octet-stream"})

        if parsed.path == "/apiserver/v1/workouts/wk_latest/sml":
            return _StubResponse(b'{"Samples":[{"HR":150}]}', headers={"Content-Type": "application/json"})

        if parsed.path == "/v1/sleep/export":
            ndjson = b'{"date":"2026-01-01","duration":28800}\n{"date":"2026-01-02","duration":27000}\n'
            return _StubResponse(gzip.compress(ndjson), headers={"Content-Encoding": "gzip"})

    raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"not found"))


class EndToEndSuuntoiumTests(unittest.TestCase):
    def test_cn_auth_exports_and_mcp(self) -> None:
        api_host = "https://api.suunto.cn/apiserver/v1/"
        tel_host = "https://247.suunto-operations.cn/"

        with mock.patch("urllib.request.urlopen", side_effect=_stub_urlopen):
            anon = HttpTransport(base_url=api_host)
            e164, _ = services.request_sms_code(anon, "13800138000")
            self.assertEqual(e164, "+8613800138000")

            vtok = services.confirm_sms_code(anon, e164, "654321")
            self.assertEqual(vtok, "verify-tok-abc")

            remote = services.authenticate_phone(anon, e164, vtok)
            self.assertEqual(remote["sessionkey"], "cn-tok-987654")

            api_http = HttpTransport(base_url=api_host, session_token=remote["sessionkey"])
            tel_http = HttpTransport(base_url=tel_host, session_token=remote["sessionkey"])

            self.assertEqual(services.get_profile(api_http)["username"], "runner_cn")
            self.assertEqual(services.download_fit(api_http, "wk_latest"), b".FIT_RAW_BYTES")
            self.assertIn(b'"HR":150', services.download_sml(api_http, "wk_latest"))

            sleep_raw = services.download_health_stream(tel_http, "sleep")
            rows = [json.loads(ln) for ln in sleep_raw.decode().splitlines() if ln.strip()]
            self.assertEqual(len(rows), 2)

            with tempfile.TemporaryDirectory() as tmp:
                sess_path = Path(tmp) / "session.json"
                fit_out = Path(tmp) / "latest.fit"
                prev = os.environ.get("SUUNTOIUM_SESSION_FILE")
                os.environ["SUUNTOIUM_SESSION_FILE"] = str(sess_path)
                try:
                    save_credentials(
                        StoredSession(
                            session_token=remote["sessionkey"],
                            username="runner_cn",
                            phone=e164,
                            region="cn",
                            api_host=api_host,
                            telemetry_host=tel_host,
                        )
                    )
                    self.assertEqual(load_credentials().username, "runner_cn")

                    init = process_rpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
                    self.assertEqual(init["result"]["serverInfo"]["name"], "suuntoium")

                    listed = process_rpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                    names = [t["name"] for t in listed["result"]["tools"]]
                    self.assertIn("suuntoium_export_fit", names)
                    self.assertIn("suuntoium_export_sml", names)
                    self.assertIn("suuntoium_get_health", names)

                    fit_res = process_rpc_message({
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "suuntoium_export_fit",
                            "arguments": {"latest": True, "output_path": str(fit_out)},
                        },
                    })
                    self.assertFalse(fit_res["result"]["isError"])
                    self.assertEqual(fit_out.read_bytes(), b".FIT_RAW_BYTES")
                finally:
                    if prev is None:
                        os.environ.pop("SUUNTOIUM_SESSION_FILE", None)
                    else:
                        os.environ["SUUNTOIUM_SESSION_FILE"] = prev


if __name__ == "__main__":
    unittest.main()
