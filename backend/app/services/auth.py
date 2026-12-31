"""Auth service: register / verify credentials / rotating refresh tokens (Task 5).

Refresh-token design (ADR-005, as revised 2026-12-29):
- random 256-bit tokens; only the SHA-256 digest is persisted.
- each refresh rotates: the presented token is marked revoked, a new one issued.
- presenting a previously-REVOKED token (replay) is a theft signal: ALL of
  the verified owner's refresh tokens are revoked; no replacement is issued.
- presenting an unknown, ownership-mismatched, or expired-unrevoked token
  is rejected without side effects: no sessions are revoked and no
  replacement credentials are issued.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.errors import ApiError, ErrorCodes
from app.config import Settings
from app.email_utils import normalize_email
from app.models import RefreshToken, User
from app.security import passwords


class InvalidCredentials(ApiError):
    """401 E_401 for unknown email or wrong password (same message for both —
    no user enumeration)."""

    def __init__(self) -> None:
        super().__init__(401, ErrorCodes.E_401, "invalid credentials")


class RefreshAbuse(ApiError):
    """401 E_401 for a rejected refresh presentation.

    Carries a generic external message (does not reveal which internal
    check fired — replay vs unknown vs expired vs mismatch). Note: this
    class is defined for the error contract but is not raised anywhere;
    the active rejection path raises :func:`perform_refresh`'s ApiError.
    """

    def __init__(self) -> None:
        super().__init__(401, ErrorCodes.E_401, "invalid refresh token; no replacement issued")


@dataclass(frozen=True)
class RefreshTokenPair:
    """A freshly issued (plain, hashed) refresh token.

    ``token`` is ``None`` when ``reuse_detected`` is set: a rejected
    presentation (unknown, ownership-mismatched, expired-unrevoked, or a
    replay of a previously-revoked token) mints no replacement. Only the
    replay case additionally revokes the verified owner's sessions.
    """

    token: str | None
    reuse_detected: bool


def hash_refresh_token(token: str) -> str:
    """SHA-256 digest of a refresh token (the only form stored at rest)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_hash_token = hash_refresh_token


def _guard_password(password: str) -> None:
    """Enforce the 72-byte bcrypt ceiling at the service boundary.

    Converts only the helper's own ``ValueError`` into the stable 422
    ``E_422`` contract; every other exception type propagates unchanged
    (genuine internal errors keep reaching the 500 handler).
    """
    try:
        passwords.ensure_password_within_limit(password)
    except ValueError:
        raise ApiError(422, ErrorCodes.E_422, "password exceeds the maximum length")


# The unique users.email index created by migration 0001. PostgreSQL
# names it in error diagnostics; SQLite does not name indexes in its
# diagnostics, so its classification path matches the verified driver
# signature instead.
_EMAIL_INDEX_NAME = "ix_users_email"
# Verified in-memory driver signature of a users.email UNIQUE violation:
# (sqlite_errorname, sqlite_errorcode, exact driver message).
_SQLITE_UNIQUE_ERRORNAME = "SQLITE_CONSTRAINT_UNIQUE"
_SQLITE_UNIQUE_ERRORCODE = 2067
_SQLITE_UNIQUE_MESSAGE = "UNIQUE constraint failed: users.email"


def _driver_sqlstate(orig: BaseException) -> str | None:
    """Structured SQLSTATE from driver diagnostics; ``None`` if absent.

    psycopg2 exposes ``pgcode``; psycopg3 exposes ``sqlstate``; libpq
    diagnostics expose ``diag.sqlstate``. Error-message text is never
    parsed."""
    sqlstate = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    if sqlstate:
        return sqlstate
    diag = getattr(orig, "diag", None)
    if diag is not None:
        return getattr(diag, "sqlstate", None) or None
    return None


def _driver_constraint_name(orig: BaseException) -> str | None:
    """Structured constraint name from libpq/psycopg diagnostics;
    ``None`` if absent. Requires ``diag.constraint_name`` — message
    text is never parsed and no top-level attribute is consulted."""
    diag = getattr(orig, "diag", None)
    if diag is not None:
        name = getattr(diag, "constraint_name", None)
        if name:
            return name
    return None


def _is_duplicate_email_error(exc: IntegrityError) -> bool:
    """Return True ONLY when ``exc`` is verifiably a UNIQUE violation on
    the users.email index.

    - SQLite: exact match on the verified driver signature —
      ``sqlite_errorname`` == "SQLITE_CONSTRAINT_UNIQUE",
      ``sqlite_errorcode`` == 2067, and the driver message exactly
      "UNIQUE constraint failed: users.email". No substring matching:
      NOT NULL on users.email, trigger aborts, composite UNIQUE
      violations, and any message merely containing the "users.email"
      substring classify False. Manually constructed sqlite3 errors
      (no driver attributes) classify False.
    - PostgreSQL (SYNTHETIC unit-test coverage only — no PG driver is
      installed, so actual PostgreSQL behavior remains unverified):
      structured SQLSTATE 23505 AND ``diag.constraint_name``
      "ix_users_email". Missing or unknown diagnostics classify False.

    Every False leaves the error to be re-raised unchanged: lock
    errors, operational errors, and unrelated IntegrityErrors are
    never converted into duplicate-email conflicts."""
    orig = getattr(exc, "orig", None)
    if orig is None:
        return False

    errorname = getattr(orig, "sqlite_errorname", None)
    if errorname is not None:
        return (
            errorname == _SQLITE_UNIQUE_ERRORNAME
            and getattr(orig, "sqlite_errorcode", None) == _SQLITE_UNIQUE_ERRORCODE
            and str(orig) == _SQLITE_UNIQUE_MESSAGE
        )

    if _driver_sqlstate(orig) != "23505":
        return False
    return _driver_constraint_name(orig) == _EMAIL_INDEX_NAME


def register(db: Session, email: str, name: str, password: str) -> User:
    """Create a user; 409 E_409_EMAIL_TAKEN if the email already exists.

    The sequential lookup catches the common case; the database unique
    index is the authoritative guard against the concurrent
    check-then-insert race. A verified duplicate-email failure is
    rolled back and converted to the existing 409 response; every other
    database failure is rolled back and re-raised unchanged."""
    _guard_password(password)
    email = normalize_email(email)
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise ApiError(409, ErrorCodes.E_409_EMAIL_TAKEN, "email already in use")

    user = User(
        email=email,
        name=(name or email.split("@")[0]).strip()[:120],
        password_hash=passwords.hash_password(password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_duplicate_email_error(exc):
            raise ApiError(409, ErrorCodes.E_409_EMAIL_TAKEN, "email already in use") from None
        raise
    except SQLAlchemyError:
        # Other commit failures (OperationalError, lock contention, …):
        # roll back so the session stays usable, then re-raise unchanged.
        db.rollback()
        raise
    db.refresh(user)
    return user


def verify_credentials(db: Session, email: str, password: str) -> User:
    """Authenticate; 401 E_401 for unknown email OR wrong password."""
    # Byte ceiling enforced before any lookup: known and unknown users
    # both get the same 422 E_422 (no user enumeration).
    _guard_password(password)
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    if user is None or not passwords.verify_password(password, user.password_hash):
        raise InvalidCredentials()
    return user


def perform_refresh(db: Session, settings: Settings, user: User, old_token: str) -> RefreshTokenPair:
    """Route-facing refresh: rotate ``old_token``, 401 E_401 on rejection.

    Delegates to :meth:`RefreshService.rotate`. A rejected presentation
    (unknown, ownership-mismatched, expired-unrevoked, or previously
    revoked replay) mints no replacement and flags ``reuse_detected``; only
    the previously-revoked (replay) case additionally revokes the verified
    owner's sessions. The route turns the flag into a 401 E_401 so a
    replier never receives new credentials.
    """
    pair = RefreshService.rotate(db, settings, user, old_token)
    if pair.reuse_detected:
        raise ApiError(401, ErrorCodes.E_401, "invalid refresh token; no replacement issued")
    return pair


class RefreshService:
    """Mint/rotate refresh tokens with reuse detection."""

    @staticmethod
    def _token_row(user: User, settings: Settings) -> tuple[RefreshToken, str]:
        """Build a fresh (unpersisted) RefreshToken row and its plaintext token.

        Only the SHA-256 hash is ever persisted; the plaintext is returned
        separately so callers decide when to commit.
        """
        token = secrets.token_hex(32)  # 256-bit
        row = RefreshToken(
            user_id=user.id,
            token_hash=_hash_token(token),
            # expires_at column is DateTime(timezone=True); use datetime, not epoch.
            expires_at=datetime.now(UTC) + timedelta(seconds=settings.REFRESH_TOKEN_TTL),
        )
        return row, token

    @staticmethod
    def issue(db: Session, settings: Settings, user: User) -> RefreshTokenPair:
        row, token = RefreshService._token_row(user, settings)
        db.add(row)
        db.commit()
        return RefreshTokenPair(token=token, reuse_detected=False)

    @staticmethod
    def rotate(db: Session, settings: Settings, user: User, old_token: str | None) -> RefreshTokenPair:
        """Rotate: revoke the old token and insert its successor atomically.

        Uses a conditional UPDATE to ensure exactly one row is revoked. If
        rowcount is 1, the successor is minted in the same transaction.
        If rowcount is 0, the presented token is classified from the fresh
        persisted state:

        - previously REVOKED (replay of a consumed or logged-out token)
          → theft signal: ALL of the verified owner's sessions are revoked,
          and ``RefreshTokenPair(token=None, reuse_detected=True)`` is
          returned.
        - unknown digest, ownership mismatch, or expired-but-unrevoked
          → rejected with no side effects: no sessions are revoked and no
          replacement is minted; the open transaction is rolled back and
          ``RefreshTokenPair(token=None, reuse_detected=True)`` is
          returned.

        The ``user`` argument is trusted as the verified owner (the route
        derives it from the presented token's persisted row); it is never
        taken from client input here.
        """
        if old_token is None:
            return RefreshService.issue(db, settings, user)

        old_hash = _hash_token(old_token)
        now = datetime.now(UTC)

        # Atomic rotation: try to revoke the old token if it's still valid.
        # This prevents concurrent requests from both succeeding.
        # synchronize_session=False avoids Python-side datetime comparison issues
        # (offset-naive vs offset-aware) in SQLite during ORM evaluation.
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.token_hash == old_hash,
                RefreshToken.user_id == user.id,
                RefreshToken.revoked == False,
                RefreshToken.expires_at > now,
            )
            .values(revoked=True)
            .execution_options(synchronize_session=False)
        )
        result = db.execute(stmt)

        if result.rowcount == 1:
            # Success: we've marked the old token revoked exactly once.
            # Now issue the successor in the SAME transaction.
            new_row, token = RefreshService._token_row(user, settings)
            db.add(new_row)
            try:
                db.commit()
                return RefreshTokenPair(token=token, reuse_detected=False)
            except Exception:
                # If insertion (or commit) fails, roll back EVERYTHING.
                # The old token stays valid because the revocation is rolled back.
                db.rollback()
                raise

        # rowcount == 0: the presented token did not satisfy "owned by this
        # user, unrevoked, unexpired". Classify WHY using fresh persisted
        # values (expired first, so we never read a stale ORM copy):
        #   - unknown digest / ownership mismatch / expired-unrevoked
        #       → reject with NO session revocation, no replacement. The
        #       conditional UPDATE above matched 0 rows (nothing was
        #       revoked), but under SQLAlchemy's unit-of-work a write may
        #       still be pending on this session; close it out here.
        #   - previously revoked (replay of a consumed/logged-out token)
        #       → theft signal: revoke ALL of the verified owner's sessions;
        #       no replacement is minted.
        db.expire_all()
        try:
            row = db.scalar(
                select(RefreshToken).where(
                    RefreshToken.token_hash == old_hash,
                    RefreshToken.user_id == user.id,
                )
            )
            if row is None or not row.revoked:
                # No data change happened; release any open transaction so an
                # independent session is not blocked (SQLite write lock).
                db.rollback()
                return RefreshTokenPair(token=None, reuse_detected=True)

            db.execute(
                update(RefreshToken).where(RefreshToken.user_id == user.id).values(revoked=True)
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        # Explicitly expire to ensure no stale ORM state bypasses the reuse check
        # in concurrent requests using the same session (if any).
        db.expire_all()
        return RefreshTokenPair(token=None, reuse_detected=True)

    @staticmethod
    def revoke(db: Session, user: User, old_token: str) -> None:
        """Revoke a single presented token (logout); unknown tokens are a no-op."""
        row = db.scalar(
            select(RefreshToken).where(
                RefreshToken.token_hash == hash_refresh_token(old_token),
                RefreshToken.user_id == user.id,
            )
        )
        if row is None:
            return
        row.revoked = True
        db.commit()
