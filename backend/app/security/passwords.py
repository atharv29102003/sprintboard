"""Password hashing and verification using bcrypt (cost 12).

Plan requirement: bcrypt cost 12, used directly (not passlib), because passlib
breaks on Python 3.15. SHA-256 hashing for refresh tokens lives in
app/security/tokens.py.

bcrypt only ever uses the first 72 UTF-8 bytes of a password. We treat that
ceiling as a hard limit on every entry point: oversized inputs are rejected
explicitly (``ensure_password_within_limit``) and are never silently
truncated, because a hash or check computed from a truncated value would
differ from one computed from the full value.
"""

from __future__ import annotations

import bcrypt

#: bcrypt's password ceiling in UTF-8 bytes.
MAX_PASSWORD_BYTES = 72


def ensure_password_within_limit(password: str) -> None:
    """Raise ``ValueError`` if ``password`` exceeds the 72 UTF-8 byte ceiling.

    Callers reject oversized input instead of truncating it: any hash or
    verification derived from a truncated value would disagree with the
    user's full password.
    """
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(
            f"password exceeds the maximum of {MAX_PASSWORD_BYTES} UTF-8 bytes"
        )


def hash_password(plain: str) -> str:
    """Hash a plain-text password with bcrypt cost 12.

    Returns the standard bcrypt string (60 chars). Raises ``ValueError``
    for inputs over the byte ceiling — never truncates.
    """
    ensure_password_within_limit(plain)
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plain-text password against a bcrypt hash.

    Returns True if the password matches, False otherwise. Oversized
    inputs return False: nothing stored could have been derived from a
    password past the ceiling, and the check is never truncated to the
    first 72 bytes.
    """
    if not hashed or not hashed.startswith(("$2b$", "$2y$")):
        return False
    try:
        ensure_password_within_limit(plain)
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        # bcrypt rejects malformed/corrupt hash strings, and oversized
        # input trips the byte ceiling above: both are "no match".
        return False
