"""Validation error contract (Phase 1B.1) + 72-byte password ceiling (Phase 1B.2).

Documented contract (app/api/errors.py module docstring): every non-2xx body
is ``{"detail": "<human message>", "code": "E_<...>"}`` — so ``detail`` is a
string; 422 bodies additionally carry field-level feedback in ``errors``,
which must be a list of safe, JSON-serializable strings. No submitted value
(raw input), no live exception context (ctx), no secret material in the
response or in captured application logs.

All request values are synthetic markers (``*_marker_*`` / short ``pw`` /
``rt`` strings) chosen to be long enough to avoid substring false positives.
"""
from __future__ import annotations

import json
import logging

from fastapi.testclient import TestClient

# --- synthetic sensitive markers (never real credentials) ---
PW_REGISTER = "pw_marker_7f3aXq"  # 16 chars: valid min length, unique
PW_SHORT = "pw9f3Zq"  # 7 chars: below the 8-char minimum
PW_LOGIN = "pw_marker_login_9c2bZk"
RT_SHORT = "rt9dKw"  # 6 chars: below the 16-char refresh-token minimum
BEARER_FAKE = "at_marker_bearer_4e6vJm"


def _recursive_keys(obj: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k))
            keys |= _recursive_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            keys |= _recursive_keys(v)
    return keys


def _contains_anywhere(obj: object, marker: str) -> bool:
    if isinstance(obj, str):
        return marker in obj
    if isinstance(obj, list):
        return any(_contains_anywhere(x, marker) for x in obj)
    if isinstance(obj, dict):
        return any(_contains_anywhere(v, marker) for v in obj.values())
    return False


def _assert_safe_422(resp, *markers: str) -> dict:
    """Assert the 422 E_422 shape: string detail, string error list, no raw
    input/ctx metadata, and none of ``markers`` anywhere in the decoded body
    (checked recursively, including Unicode and nested values)."""
    assert resp.status_code == 422, (
        f"expected 422, got {resp.status_code}"
    )
    body = json.loads(resp.text)
    assert body["code"] == "E_422"
    assert isinstance(body["detail"], str)
    errors = body["errors"]
    assert isinstance(errors, list)
    assert all(isinstance(e, str) for e in errors), "error entries must be safe strings"
    # Unsafe pydantic metadata (raw submitted value / live exception ctx)
    # must be excluded from the wire body.
    assert not ({"input", "ctx"} & _recursive_keys(body)), "raw validation metadata leaked"
    for m in markers:
        assert not _contains_anywhere(body, m), "sensitive marker present in response body"
    return body


def test_register_missing_fields_422(client: TestClient):
    """Missing email + password: 422 E_422 with safe field-level feedback."""
    r = client.post("/api/v1/auth/register", json={"name": "Synthetic"})
    body = _assert_safe_422(r)
    joined = " ".join(body["errors"])
    assert "email" in joined
    assert "password" in joined


def test_register_malformed_email_no_password_echo(client: TestClient):
    """Complete payload (email, name, password) with only the email broken:
    the sibling password marker must not be echoed anywhere in the body."""
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "not-an-email", "name": "Synthetic", "password": PW_REGISTER},
    )
    body = _assert_safe_422(r, PW_REGISTER)
    assert "email" in " ".join(body["errors"])


def test_register_short_password_does_not_echo(client: TestClient):
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "syn@t.com", "name": "Synthetic", "password": PW_SHORT},
    )
    body = _assert_safe_422(r, PW_SHORT)
    assert "password" in " ".join(body["errors"])


def test_refresh_short_token_does_not_echo(client: TestClient):
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": RT_SHORT})
    body = _assert_safe_422(r, RT_SHORT)
    assert "refresh_token" in " ".join(body["errors"])


def test_refresh_token_wrong_type_is_422(client: TestClient):
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": 12345})
    _assert_safe_422(r)


def test_logout_short_token_does_not_echo(client: TestClient):
    r = client.post("/api/v1/auth/logout", json={"refresh_token": RT_SHORT})
    _assert_safe_422(r, RT_SHORT)


def test_login_missing_email_sibling_password_not_echoed(client: TestClient):
    r = client.post("/api/v1/auth/login", json={"password": PW_LOGIN})
    body = _assert_safe_422(r, PW_LOGIN)
    assert "email" in " ".join(body["errors"])


def test_malformed_json_body_is_safe_422(client: TestClient):
    """Non-JSON body must surface as a JSON-serializable 422 E_422.

    ``content=`` sends the raw body (``data=`` with a str is deprecated in
    httpx and escalated to an error by this suite's filterwarnings)."""
    r = client.post(
        "/api/v1/auth/login",
        content="{not-json",
        headers={"Content-Type": "application/json"},
    )
    _assert_safe_422(r)


def test_register_oversized_unicode_password_is_422_not_500(client: TestClient):
    """Custom-validator path (72-byte UTF-8 bcrypt ceiling): 25 × '€' = 75
    bytes must produce a JSON-safe 422 E_422 — never an unhandled 500 — and
    the submitted value must not be echoed."""
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "syn-euro@t.com", "name": "Synthetic", "password": "€" * 25},
    )
    _assert_safe_422(r, "€")


def test_me_bad_bearer_header_no_echo(client: TestClient):
    """Synthetic Authorization header on /me: 401 E_401 body must not
    contain the bearer value."""
    r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {BEARER_FAKE}"})
    assert r.status_code == 401
    body = json.loads(r.text)
    assert body["code"] == "E_401"
    assert not _contains_anywhere(body, BEARER_FAKE)


def test_valid_72_byte_ascii_password_roundtrip(client: TestClient):
    """Registration and login at the exact 72 ASCII-byte boundary succeed."""
    pw = "v" * 72
    assert len(pw.encode("utf-8")) == 72
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "ascii72@t.com", "name": "A72", "password": pw},
    )
    assert r.status_code == 201, r.status_code
    r2 = client.post(
        "/api/v1/auth/login",
        json={"email": "ascii72@t.com", "password": pw},
    )
    assert r2.status_code == 200, r2.status_code
    assert r2.json()["access_token_type"] == "bearer"


def test_valid_72_byte_unicode_password_roundtrip(client: TestClient):
    """24 × '€' = exactly 72 UTF-8 bytes: valid at registration and login."""
    pw = "€" * 24
    assert len(pw.encode("utf-8")) == 72
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "uni72@t.com", "name": "U72", "password": pw},
    )
    assert r.status_code == 201, r.status_code
    r2 = client.post(
        "/api/v1/auth/login",
        json={"email": "uni72@t.com", "password": pw},
    )
    assert r2.status_code == 200, r2.status_code


def test_missing_fields_report_controlled_messages(client: TestClient):
    """Recognized field names and controlled wording only — no raw
    pydantic ``msg``/``input``/``ctx`` anywhere in the body."""
    r = client.post("/api/v1/auth/register", json={"name": "Synthetic"})
    body = _assert_safe_422(r)
    joined = " ".join(body["errors"])
    assert "email is required" in joined
    assert "password is required" in joined


def test_short_password_reports_min_length_bound(client: TestClient):
    """``string_too_short`` carries the numeric minimum from ctx safely."""
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "syn@t.com", "name": "Synthetic", "password": PW_SHORT},
    )
    body = _assert_safe_422(r, PW_SHORT)
    joined = " ".join(body["errors"])
    assert "password is too short (minimum 8 characters)" in joined
    assert PW_SHORT not in joined


def test_wrong_type_refresh_token_reported(client: TestClient):
    """Pydantic v2 ``string_type`` error on a numeric refresh_token."""
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": 12345})
    body = _assert_safe_422(r)
    joined = " ".join(body["errors"])
    assert "refresh_token must be a string" in joined


def test_malformed_json_reports_controlled_message(client: TestClient):
    """``json_invalid`` is phrased without echoing the raw body.

    ``content=`` sends the raw body (``data=`` with a str is deprecated in
    httpx and escalated to an error by this suite's filterwarnings)."""
    r = client.post(
        "/api/v1/auth/login",
        content="{not-json",
        headers={"Content-Type": "application/json"},
    )
    body = _assert_safe_422(r)
    assert "request body must be valid JSON" in " ".join(body["errors"])
    assert "{not-json" not in body["errors"][0]


def test_unexpected_chained_exception_logs_types_without_secrets(app, caplog):
    """Phase 1D follow-up (sensitive logging remediation): an unhandled
    exception with a chained cause whose messages embed synthetic secrets
    must surface as the generic 500 body and must be logged with the
    exception type names only — no secret text, no traceback, no exc_info."""
    secret_inner = "inner_secret_marker_9x"
    secret_outer = "outer_secret_marker_7y"
    secret_token = "token_marker_4z"

    def _boom():
        try:
            raise ValueError(f"driver said {secret_inner} {secret_token}")
        except ValueError as inner:
            raise RuntimeError(f"outer {secret_outer}") from inner

    app.add_api_route("/api/v1/_probe_boom", _boom, methods=["GET"])
    with TestClient(app, raise_server_exceptions=False) as c, caplog.at_level(logging.ERROR):
        r = c.get("/api/v1/_probe_boom")
    records = [
        rec for rec in caplog.records if rec.name == "sprintboard" and rec.levelno >= logging.ERROR
    ]

    assert r.status_code == 500, r.text
    assert r.json() == {"detail": "internal server error", "code": "E_500"}
    for value in (secret_inner, secret_outer, secret_token):
        assert value not in r.text, f"response body must not leak {value!r}"

    assert records, "the unhandled handler must log the unexpected error"
    messages = [rec.getMessage() for rec in records]
    assert any("RuntimeError" in m for m in messages), messages
    for rec in records:
        assert not rec.exc_info
        assert not rec.exc_text

    log_text = caplog.text
    for value in (secret_inner, secret_outer, secret_token):
        assert value not in log_text, f"formatted log must not contain {value!r}"
    assert "Traceback (most recent call last)" not in log_text


def test_sensitive_markers_absent_from_captured_logs(client: TestClient, caplog):
    """Guard: synthetic markers never appear in application log records.
    (Checks containment only; values are never printed.)"""
    caplog.set_level(logging.DEBUG, logger="sprintboard")
    client.post(
        "/api/v1/auth/register",
        json={"email": "syn-log@t.com", "name": "Synthetic", "password": PW_SHORT},
    )
    client.post("/api/v1/auth/refresh", json={"refresh_token": RT_SHORT})
    client.post("/api/v1/auth/login", json={"password": PW_LOGIN})
    client.get("/api/v1/me", headers={"Authorization": f"Bearer {BEARER_FAKE}"})
    for record in caplog.records:
        msg = record.getMessage()
        assert PW_SHORT not in msg
        assert RT_SHORT not in msg
        assert PW_LOGIN not in msg
        assert BEARER_FAKE not in msg
