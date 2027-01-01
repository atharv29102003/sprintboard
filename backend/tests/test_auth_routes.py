"""Auth route tests (Task 6): register/login/refresh/logout + rate limit + /me."""
from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.models import RefreshToken, User
from app.services import rate_limit


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """Each test gets a fresh limiter on the auth router (module-level state)."""
    import app.api.auth as auth_routes
    from app.config import Settings

    auth_routes._limiter = rate_limit.get_rate_limiter(
        Settings(RATE_LIMIT=5, RATE_WINDOW=60, _env_file=None)
    )
    yield


def _register(client: TestClient, email: str = "a@b.com", password: str = "longenough1") -> int:
    r = client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_register_returns_201_and_profile(client: TestClient):
    r = client.post("/api/v1/auth/register", json={"email": "A@B.com", "name": "Alice", "password": "longenough1"})
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "a@b.com"  # lowercased
    assert body["name"] == "Alice"


def test_register_duplicate_email_409(client: TestClient):
    _register(client, "dup@x.com")
    r = client.post("/api/v1/auth/register", json={"email": "dup@x.com", "password": "longenough1"})
    assert r.status_code == 409
    assert r.json()["code"] == "E_409_EMAIL_TAKEN"


def test_register_short_password_422(client: TestClient):
    r = client.post("/api/v1/auth/register", json={"email": "x@y.com", "password": "short"})
    assert r.status_code == 422
    assert r.json()["code"] == "E_422"


def test_login_full_flow_refresh_and_logout(client: TestClient, db):
    user_id = _register(client, "flow@x.com")

    # login → token pair; refresh is hashed at rest (DB row ≠ returned token)
    r = client.post("/api/v1/auth/login", json={"email": "flow@x.com", "password": "longenough1"})
    assert r.status_code == 200, r.text
    pair = r.json()
    assert pair["access_token_type"] == "bearer"
    rows = db.scalars(select(RefreshToken)).all()
    assert len(rows) == 1
    assert rows[0].token_hash != pair["refresh_token"]  # hashed, not raw
    assert rows[0].revoked is False

    # refresh → new pair; old token is now unusable (single-use rotation)
    r2 = client.post("/api/v1/auth/refresh", json={"refresh_token": pair["refresh_token"]})
    assert r2.status_code == 200, r2.text
    new_pair = r2.json()
    assert new_pair["refresh_token"] != pair["refresh_token"]
    # Clear identity map cache since app's session committed changes
    db.expire_all()
    old_rows = db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user_id).order_by(RefreshToken.id)
    ).all()
    assert old_rows[0].revoked is True

    # reusing the OLD (revoked) refresh token → reuse detected → 401 E_401
    r3 = client.post("/api/v1/auth/refresh", json={"refresh_token": pair["refresh_token"]})
    assert r3.status_code == 401
    assert r3.json()["code"] == "E_401"
    # Reuse revokes every session and mints no replacement row.
    db.expire_all()
    reuse_rows = db.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id)).all()
    assert len(reuse_rows) == 2
    assert all(row.revoked for row in reuse_rows)

    # logout → the presented token is revoked (204/200 either fine)
    r4 = client.post("/api/v1/auth/logout", json={"refresh_token": new_pair["refresh_token"]})
    assert r4.status_code in (200, 204)
    db.expire_all()
    final = db.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id)).all()
    assert all(row.revoked for row in final)


def test_login_wrong_password_401(client: TestClient):
    _register(client, "pw@x.com")
    r = client.post("/api/v1/auth/login", json={"email": "pw@x.com", "password": "wrongpass99"})
    assert r.status_code == 401
    assert r.json()["code"] == "E_401"


def test_login_rate_limited_429(client: TestClient, monkeypatch):
    import app.api.auth as auth_routes

    # tight limiter: 2 allowed, 3rd denied
    fake = rate_limit.RateLimiter(limit=2, window=60)
    monkeypatch.setattr(auth_routes, "_limiter", fake)
    _register(client, "rl@x.com")

    for _ in range(2):
        r = client.post("/api/v1/auth/login", json={"email": "rl@x.com", "password": "longenough1"})
        assert r.status_code == 200
    r = client.post("/api/v1/auth/login", json={"email": "rl@x.com", "password": "longenough1"})
    assert r.status_code == 429
    assert r.json()["code"] == "E_429"
    assert r.headers["retry-after"].isdigit()
    assert int(r.headers["retry-after"]) >= 1
    assert r.json() == {
        "detail": "too many login attempts; slow down",
        "code": "E_429",
    }


def test_me_requires_bearer_token(client: TestClient):
    user_id = _register(client, "me@x.com")
    r = client.post("/api/v1/auth/login", json={"email": "me@x.com", "password": "longenough1"})
    token = r.json()["access_token"]

    r_none = client.get("/api/v1/me")
    assert r_none.status_code == 401
    assert r_none.json()["code"] == "E_401"

    r_bad = client.get("/api/v1/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert r_bad.status_code == 401
    assert r_bad.json()["code"] == "E_401"

    r_ok = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert r_ok.status_code == 200
    assert r_ok.json()["email"] == "me@x.com"
    assert r_ok.json()["id"] == user_id


def test_refresh_unknown_token_401_sessions_intact(client: TestClient, db):
    """Unknown refresh token → 401 E_401 with zero side effects: the user's
    active sessions remain intact and usable."""
    _register(client, "unkroute@x.com")
    r = client.post("/api/v1/auth/login", json={"email": "unkroute@x.com", "password": "longenough1"})
    assert r.status_code == 200
    token = r.json()["refresh_token"]

    rr = client.post("/api/v1/auth/refresh", json={"refresh_token": "totally-unknown-token"})
    assert rr.status_code == 401
    assert rr.json()["code"] == "E_401"

    # No revocation side effect: the user's session is still active.
    db.expire_all()
    row = db.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == hashlib.sha256(token.encode()).hexdigest()
        )
    )
    assert row is not None
    assert row.revoked is False

    rr2 = client.post("/api/v1/auth/refresh", json={"refresh_token": token})
    assert rr2.status_code == 200


def test_refresh_expired_token_401_siblings_survive(client: TestClient, db):
    """An expired refresh token → 401 E_401 with no replacement and no mass
    revocation: the user's other active sessions survive (expiration alone
    is not a theft signal)."""
    _register(client, "exproute@x.com")
    r1 = client.post("/api/v1/auth/login", json={"email": "exproute@x.com", "password": "longenough1"})
    token_a = r1.json()["refresh_token"]
    r2 = client.post("/api/v1/auth/login", json={"email": "exproute@x.com", "password": "longenough1"})
    token_b = r2.json()["refresh_token"]

    # Backdate session A's row in the isolated test database.
    row_a = db.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == hashlib.sha256(token_a.encode()).hexdigest()
        )
    )
    assert row_a is not None
    row_a.expires_at = datetime.now(UTC) - timedelta(hours=1)
    db.commit()

    rr = client.post("/api/v1/auth/refresh", json={"refresh_token": token_a})
    assert rr.status_code == 401
    assert rr.json()["code"] == "E_401"

    # Session B survived: not mass-revoked, and it still rotates.
    db.expire_all()
    row_b = db.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == hashlib.sha256(token_b.encode()).hexdigest()
        )
    )
    assert row_b is not None
    assert row_b.revoked is False

    rr2 = client.post("/api/v1/auth/refresh", json={"refresh_token": token_b})
    assert rr2.status_code == 200


def test_me_unknown_user_token_401(client: TestClient, db):
    # Token signed for a user id that doesn't exist → 401.
    user_id = _register(client, "gone@x.com")
    r = client.post("/api/v1/auth/login", json={"email": "gone@x.com", "password": "longenough1"})
    token = r.json()["access_token"]
    user = db.scalar(select(User).where(User.id == user_id))
    db.delete(user)
    db.commit()

    r2 = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert r2.status_code == 401


# ---------------------------------------------------------------------------
# Phase 1D: email normalization at the API boundary (sequential coverage —
# these do NOT exercise the concurrent unique-index race; that is covered by
# the service-level deterministic concurrency test).
# ---------------------------------------------------------------------------


def test_register_case_variant_duplicate_409(client: TestClient, db):
    """Sequential API coverage: a case/whitespace-variant duplicate
    registration returns the stable 409 E_409_EMAIL_TAKEN body — never a
    500. The register payload carries every RegisterIn field (email and
    password are required; name is included explicitly even though it
    defaults)."""
    _register(client, "CaseApi@x.com")
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "caseapi@X.COM", "name": "Second", "password": "longenough1"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "E_409_EMAIL_TAKEN"
    assert r.json()["detail"] == "email already in use"

    # Exactly one persisted record under the normalized email.
    db.expire_all()
    rows = db.scalars(select(User).where(User.email == "caseapi@x.com")).all()
    assert len(rows) == 1


def test_login_case_variant_email(client: TestClient):
    """Sequential API coverage: login with a case/whitespace-variant of the
    registered email resolves to the same identity."""
    _register(client, "LoginApi@x.com")
    r = client.post(
        "/api/v1/auth/login", json={"email": "  LOGINAPI@x.com ", "password": "longenough1"}
    )
    assert r.status_code == 200, r.text


def test_unexpected_integrity_error_generic_500_and_log_inspection(app, db, caplog):
    """Phase 1D follow-up (sensitive logging remediation).

    An IntegrityError that is NOT the duplicate-email violation must surface
    as the generic 500 ``E_500`` body — free of driver text and submitted
    values — and the ``sprintboard`` ERROR log must NOT contain sensitive
    exception contents: no SQLAlchemy bind-parameter line, no raw SQL, no
    raw driver message, no submitted email/name/raw password/bcrypt hash and
    no database URL. Safe diagnostics (static message + exception type) must
    remain.
    """
    marker = "synthetic log-inspection marker"
    email = "logprobe@x.com"
    name = "Probe"
    password = "longenough1"
    db_url = app.state.settings.DATABASE_URL

    db.execute(text("CREATE TABLE _log_control (id INTEGER PRIMARY KEY)"))
    db.execute(
        text(
            """
            CREATE TRIGGER users_log_fail_insert
            BEFORE INSERT ON users
            WHEN (SELECT 1 FROM _log_control)
            BEGIN
                SELECT RAISE(ABORT, 'synthetic log-inspection marker');
            END
            """
        )
    )
    db.execute(text("INSERT INTO _log_control (id) VALUES (1)"))
    db.commit()

    try:
        with TestClient(app, raise_server_exceptions=False) as c, caplog.at_level(
            logging.ERROR
        ):
            r = c.post(
                "/api/v1/auth/register",
                json={"email": email, "name": name, "password": password},
            )
        records = [
            rec for rec in caplog.records if rec.name == "sprintboard" and rec.levelno >= logging.ERROR
        ]
    finally:
        db.execute(text("DROP TRIGGER users_log_fail_insert"))
        db.execute(text("DROP TABLE _log_control"))
        db.commit()

    # Generic 500 body: no driver text, marker, or submitted values on the wire.
    assert r.status_code == 500, r.text
    assert r.json() == {"detail": "internal server error", "code": "E_500"}
    for value in (marker, email, name, password, db_url):
        assert value not in r.text, f"response body must not leak {value!r}"

    # An ERROR-level application log was produced, carrying safe diagnostics
    # only (static message + exception type), never an attached traceback.
    assert records, "the unhandled handler must log the unexpected error"
    messages = [rec.getMessage() for rec in records]
    assert any("IntegrityError" in m for m in messages), messages
    for rec in records:
        assert not rec.exc_info, "unhandled handler must not attach exc_info"
        assert not rec.exc_text, "unhandled handler must not attach traceback text"

    # No sensitive exception contents reach the formatted log.
    log_text = caplog.text
    for value in (email, name, password, db_url, marker):
        assert value not in log_text, f"formatted log must not contain {value!r}"
    for forbidden in (
        "[parameters",
        "INSERT INTO users",
        "insert into users",
        "$2b$",
        "$2a$",
        "Traceback (most recent call last)",
    ):
        assert forbidden not in log_text, f"formatted log must not contain {forbidden!r}"


def test_login_rate_limited_exact_retry_after(client: TestClient, monkeypatch):
    import app.api.auth as auth_routes

    clock = [0.0]
    fake = rate_limit.RateLimiter(limit=2, window=100, clock=lambda: clock[0], max_buckets=100)
    monkeypatch.setattr(auth_routes, "_limiter", fake)
    _register(client, "retry@x.com")

    clock[0] = 10.0
    assert client.post("/api/v1/auth/login", json={"email": "retry@x.com", "password": "longenough1"}).status_code == 200
    clock[0] = 11.0
    assert client.post("/api/v1/auth/login", json={"email": "retry@x.com", "password": "longenough1"}).status_code == 200
    clock[0] = 12.0
    r = client.post("/api/v1/auth/login", json={"email": "retry@x.com", "password": "longenough1"})
    assert r.status_code == 429
    assert r.headers["retry-after"] == "98"
    clock[0] = 13.0
    r2 = client.post("/api/v1/auth/login", json={"email": "retry@x.com", "password": "longenough1"})
    assert r2.status_code == 429
    assert r2.headers["retry-after"] == "97"


def test_login_rate_limited_spoofed_forwarded_headers(client: TestClient, monkeypatch):
    import app.api.auth as auth_routes

    fake = rate_limit.RateLimiter(limit=1, window=60)
    monkeypatch.setattr(auth_routes, "_limiter", fake)
    _register(client, "spoof@x.com")

    r1 = client.post(
        "/api/v1/auth/login",
        json={"email": "spoof@x.com", "password": "longenough1"},
        headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1", "X-Real-IP": "198.51.100.7"},
    )
    assert r1.status_code == 200

    r2 = client.post(
        "/api/v1/auth/login",
        json={"email": "spoof@x.com", "password": "longenough1"},
        headers={"X-Forwarded-For": "192.0.2.55", "X-Real-IP": "203.0.113.9"},
    )
    assert r2.status_code == 429
    assert r2.json()["code"] == "E_429"


def test_login_rate_limit_independent_clients(app, monkeypatch):
    from fastapi.testclient import TestClient

    import app.api.auth as auth_routes

    fake = rate_limit.RateLimiter(limit=2, window=60)
    monkeypatch.setattr(auth_routes, "_limiter", fake)

    c_a = TestClient(app, raise_server_exceptions=False, client=("203.0.113.1", 1234))
    c_b = TestClient(app, raise_server_exceptions=False, client=("203.0.113.2", 5678))

    _register(c_a, "indep@x.com")

    assert c_a.post("/api/v1/auth/login", json={"email": "indep@x.com", "password": "longenough1"}).status_code == 200
    assert c_a.post("/api/v1/auth/login", json={"email": "indep@x.com", "password": "longenough1"}).status_code == 200
    assert c_a.post("/api/v1/auth/login", json={"email": "indep@x.com", "password": "longenough1"}).status_code == 429

    assert c_b.post("/api/v1/auth/login", json={"email": "indep@x.com", "password": "longenough1"}).status_code == 200
    assert len(fake._buckets) == 2
