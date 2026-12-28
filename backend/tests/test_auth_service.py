"""Auth service: register, credentials, rotating refresh tokens, rate limit (Task 5)."""
from __future__ import annotations

import hashlib

import pytest
from pydantic import ValidationError

from app.api.errors import ApiError
from app.config import Settings
from app.models import RefreshToken
from app.schemas.auth import RegisterIn
from app.services import auth
from app.services.auth import RefreshService, register, verify_credentials
from app.services.rate_limit import RateLimiter


@pytest.fixture()
def settings() -> Settings:
    return Settings(_env_file=None, SECRET_KEY="0123456789abcdef0123456789abcdef", ENV="test")


def test_register_creates_user(db, settings) -> None:
    user = register(db, "A@B.com", "Ann", "verysecret1")
    assert user.email == "a@b.com"  # lowercased
    assert user.password_hash.startswith("$2b$")


def test_register_duplicate_email_is_409(db) -> None:
    register(db, "x@y.com", "X", "verysecret1")
    with pytest.raises(ApiError) as ei:
        register(db, "x@y.com", "X2", "verysecret1")
    assert ei.value.status_code == 409


def test_verify_credentials_wrong_password_is_401(db) -> None:
    register(db, "u@v.com", "U", "verysecret1")
    with pytest.raises(auth.InvalidCredentials):
        verify_credentials(db, "u@v.com", "wrongpass99")


def test_verify_credentials_unknown_email_is_401(db) -> None:
    with pytest.raises(auth.InvalidCredentials):
        verify_credentials(db, "ghost@nowhere.com", "whatever")


def test_refresh_rotation_single_use(db, settings) -> None:
    user = register(db, "r@s.com", "R", "verysecret1")
    pair_a = RefreshService.issue(db, settings, user)

    pair_b = RefreshService.rotate(db, settings, user, pair_a.token)
    assert pair_b.reuse_detected is False
    assert pair_b.token != pair_a.token

    # Old token row is now revoked; two distinct rows exist.
    rows = db.query(RefreshToken).filter_by(user_id=user.id).all()
    assert len(rows) == 2
    assert len({r.token_hash for r in rows}) == 2
    assert any(r.revoked for r in rows)

    # Reusing already-rotated token A: theft signal.
    pair_c = RefreshService.rotate(db, settings, user, pair_a.token)
    assert pair_c.reuse_detected is True
    rows = db.query(RefreshToken).filter_by(user_id=user.id).all()
    revoked_hashes = {r.token_hash for r in rows if r.revoked}
    # The freshly issued pair_c token must not be revoked; everything else is.
    c_hash = hashlib.sha256(pair_c.token.encode()).hexdigest()
    assert c_hash not in revoked_hashes
    assert len(rows) == 3


def test_refresh_unknown_token_is_reuse_detected(db, settings) -> None:
    user = register(db, "r2@s.com", "R2", "verysecret1")
    pair = RefreshService.rotate(db, settings, user, "not-a-real-token")
    assert pair.reuse_detected is True


def test_refresh_none_token_is_first_issue(db, settings) -> None:
    user = register(db, "r3@s.com", "R3", "verysecret1")
    pair = RefreshService.rotate(db, settings, user, None)
    assert pair.reuse_detected is False


def test_rate_limiter_sliding_window() -> None:
    t = [0.0]
    limiter = RateLimiter(limit=5, window=60, clock=lambda: t[0])
    for _ in range(5):
        assert limiter.is_allowed("1.2.3.4")
    assert limiter.is_allowed("1.2.3.4") is False  # 6th within window
    assert limiter.is_allowed("9.9.9.9") is True  # other IP unaffected

    t[0] += 61  # window slides past
    assert limiter.is_allowed("1.2.3.4") is True


def test_register_schema_rejects_short_password() -> None:
    with pytest.raises(ValidationError):
        RegisterIn(email="a@b.com", name="A", password="short")
    ok = RegisterIn(email="a@b.com", name="A", password="longenough1")
    assert ok.password == "longenough1"
