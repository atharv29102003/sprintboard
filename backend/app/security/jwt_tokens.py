"""HS256 JWT access tokens (Task 5).

Access tokens carry ``uid``/``email`` claims and expire after
``Settings.ACCESS_TOKEN_TTL``. Decoding never raises for caller-handled
cases — it raises :class:`InvalidTokenError`, which routes map to
401 ``E_401``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import jwt

from app.config import Settings


class InvalidTokenError(Exception):
    """Signature mismatch, expired, malformed, or missing claims."""


@dataclass(frozen=True)
class TokenPayload:
    user_id: int
    email: str
    expires_at: int


def issue_access_token(settings: Settings, user_id: int, email: str) -> str:
    now = int(time.time())
    payload = {
        "uid": user_id,
        "email": email,
        "iat": now,
        "exp": now + settings.ACCESS_TOKEN_TTL,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")


def decode_access_token(settings: Settings, token: str) -> TokenPayload:
    """Decode + validate; raises :class:`InvalidTokenError` on any failure."""
    try:
        claims = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
    except (jwt.PyJWTError, Exception) as exc:  # PyJWTError covers expiry + bad sig
        raise InvalidTokenError(str(exc)) from exc
    try:
        return TokenPayload(
            user_id=int(claims["uid"]),
            email=str(claims["email"]),
            expires_at=int(claims["exp"]),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise InvalidTokenError("malformed payload") from exc
