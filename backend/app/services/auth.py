"""Auth service: register / verify credentials / rotating refresh tokens (Task 5).

Refresh-token design (ADR-005):
- random 256-bit tokens; only the SHA-256 digest is persisted.
- each refresh rotates: the presented token is marked revoked, a new one issued.
- presenting an already-revoked (or unknown-expired) token is a theft signal:
  ALL of the user's refresh tokens are revoked, then a fresh pair is issued.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError, ErrorCodes
from app.config import Settings
from app.models import RefreshToken, User
from app.security import jwt_tokens, passwords


class InvalidCredentials(ApiError):
    """401 E_401 for unknown email or wrong password (same message for both —
    no user enumeration)."""

    def __init__(self) -> None:
        super().__init__(401, ErrorCodes.E_401, "invalid credentials")


class RefreshAbuse(ApiError):
    """Raised when refresh rotation detects token reuse (theft signal)."""

    def __init__(self) -> None:
        super().__init__(401, ErrorCodes.E_401, "refresh token reuse detected; all sessions revoked")


@dataclass(frozen=True)
class RefreshTokenPair:
    """A freshly issued (plain, hashed) refresh token."""

    token: str
    reuse_detected: bool


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def register(db: Session, email: str, name: str, password: str) -> User:
    """Create a user; 409 E_409_EMAIL_TAKEN if the email already exists."""
    email = email.lower().strip()
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise ApiError(409, ErrorCodes.E_409_EMAIL_TAKEN, "email already in use")

    user = User(
        email=email,
        name=(name or email.split("@")[0]).strip()[:120],
        password_hash=passwords.hash_password(password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def verify_credentials(db: Session, email: str, password: str) -> User:
    """Authenticate; 401 E_401 for unknown email OR wrong password."""
    user = db.scalar(select(User).where(User.email == email.lower().strip()))
    if user is None or not passwords.verify_password(password, user.password_hash):
        raise InvalidCredentials()
    return user


class RefreshService:
    """Mint/rotate refresh tokens with reuse detection."""

    @staticmethod
    def issue(db: Session, settings: Settings, user: User) -> RefreshTokenPair:
        token = secrets.token_hex(32)  # 256-bit
        row = RefreshToken(
            user_id=user.id,
            token_hash=_hash_token(token),
            # expires_at column is DateTime(timezone=True); use datetime, not epoch.
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=settings.REFRESH_TOKEN_TTL),
        )
        db.add(row)
        db.commit()
        return RefreshTokenPair(token=token, reuse_detected=False)

    @staticmethod
    def rotate(db: Session, settings: Settings, user: User, old_token: str | None) -> RefreshTokenPair:
        """Rotate: revoke the old token, issue a new one.

        If ``old_token`` is None (first login) just issue. If the old token's
        row is missing, expired, or already revoked → reuse detected: revoke
        all of the user's tokens and flag the new pair.
        """
        if old_token is None:
            return RefreshService.issue(db, settings, user)

        old_hash = _hash_token(old_token)
        row = db.scalar(
            select(RefreshToken).where(
                RefreshToken.token_hash == old_hash,
                RefreshToken.user_id == user.id,
            )
        )
        now = datetime.now(timezone.utc)
        # Naive values (SQLite) are UTC; normalize before comparing.
        if row is not None:
            tz = row.expires_at.tzinfo or timezone.utc
            expired = row.expires_at.replace(tzinfo=tz) <= now
        else:
            expired = True
        if row is None or row.revoked or expired:
            # Missing, already-revoked, or expired token: theft signal.
            # Kill every session for this user, then issue a flagged pair.
            for t in db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)).all():
                t.revoked = True
            db.flush()
            pair = RefreshService.issue(db, settings, user)
            return RefreshTokenPair(token=pair.token, reuse_detected=True)

        row.revoked = True
        db.flush()

        return RefreshService.issue(db, settings, user)
