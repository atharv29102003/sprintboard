"""Password hashing and verification using bcrypt (cost 12).

Plan requirement: bcrypt cost 12, used directly (not passlib), because passlib
breaks on Python 3.15. SHA-256 hashing for refresh tokens lives in
app/security/tokens.py.
"""

from __future__ import annotations

import bcrypt


def hash_password(plain: str) -> str:
    """Hash a plain-text password with bcrypt cost 12.

    Returns the standard bcrypt string (60 chars).
    """
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plain-text password against a bcrypt hash.

    Returns True if the password matches, False otherwise.
    """
    if not hashed or not (hashed.startswith("$2b$") or hashed.startswith("$2y$")):
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False
