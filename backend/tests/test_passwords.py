"""Passwords + JWT token security primitives (Task 5)."""
from __future__ import annotations

import hashlib
import time

import pytest

from app.config import Settings
from app.security import jwt_tokens, passwords


def test_hash_and_verify_roundtrip() -> None:
    hashed = passwords.hash_password("correct-horse-42")
    assert passwords.verify_password("correct-horse-42", hashed) is True


def test_verify_wrong_password_is_false() -> None:
    hashed = passwords.hash_password("correct-horse-42")
    assert passwords.verify_password("correct-horse-1", hashed) is False


def test_hashes_are_unique_salts() -> None:
    a = passwords.hash_password("same-password")
    b = passwords.hash_password("same-password")
    assert a != b  # bcrypt salts


def test_verify_rejects_non_bcrypt_hash() -> None:
    fake = "sha256:" + hashlib.sha256(b"x").hexdigest()
    assert passwords.verify_password("x", fake) is False


def test_hash_password_rejects_oversized_input_directly() -> None:
    """Hashing >72 UTF-8 bytes raises explicitly — never truncated."""
    oversized = "p" * 73
    assert len(oversized.encode("utf-8")) == 73
    with pytest.raises(ValueError):
        passwords.hash_password(oversized)


def test_verify_password_returns_false_for_oversized_input() -> None:
    """An oversized verification input returns False without raising —
    it can never match, because no hash could have been derived from it."""
    hashed = passwords.hash_password("validpass1")
    assert passwords.verify_password("€" * 40, hashed) is False  # 120 bytes


def test_prefix_password_cannot_authenticate() -> None:
    """A 73-byte password whose first 72 bytes equal a valid password must
    not authenticate: verification is not truncated to the 72-byte prefix."""
    base = "b" * 72  # exactly at the ceiling: valid
    hashed = passwords.hash_password(base)
    assert passwords.verify_password(base, hashed) is True
    assert passwords.verify_password(base + "x", hashed) is False  # 73 bytes


def _settings(secret: str = "0123456789abcdef0123456789abcdef") -> Settings:
    return Settings(_env_file=None, SECRET_KEY=secret, ENV="test")


def test_issue_and_decode_access_token() -> None:
    settings = _settings()
    token = jwt_tokens.issue_access_token(settings, 7, "a@b.com")
    payload = jwt_tokens.decode_access_token(settings, token)
    assert payload.user_id == 7
    assert payload.email == "a@b.com"
    assert payload.expires_at > time.time()


def test_decode_rejects_tampered_token() -> None:
    settings = _settings()
    token = jwt_tokens.issue_access_token(settings, 1, "a@b.com")
    tampered = token[:-2] + "zz"
    with pytest.raises(jwt_tokens.InvalidTokenError):
        jwt_tokens.decode_access_token(settings, tampered)


def test_decode_rejects_wrong_secret() -> None:
    s1 = _settings("0123456789abcdef0123456789abcdef")
    s2 = _settings("fedcba9876543210fedcba9876543210")
    token = jwt_tokens.issue_access_token(s1, 1, "a@b.com")
    with pytest.raises(jwt_tokens.InvalidTokenError):
        jwt_tokens.decode_access_token(s2, token)


def test_expired_token_rejected() -> None:
    settings = Settings(_env_file=None, SECRET_KEY="0123456789abcdef0123456789abcdef", ENV="test", ACCESS_TOKEN_TTL=-10)
    token = jwt_tokens.issue_access_token(settings, 1, "a@b.com")
    with pytest.raises(jwt_tokens.InvalidTokenError):
        jwt_tokens.decode_access_token(settings, token)
