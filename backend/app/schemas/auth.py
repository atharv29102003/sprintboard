"""Auth request/response schemas (Task 5)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.security.passwords import ensure_password_within_limit


def _validate_password_bytes(password: str) -> str:
    """Shared 72 UTF-8-byte bcrypt ceiling for RegisterIn and LoginIn.

    Character-count bounds on the fields (min/max chars) are applied
    first by pydantic; this validator then rejects multibyte values that
    would exceed bcrypt's byte ceiling even though they fit the char
    limits — without ever truncating.
    """
    ensure_password_within_limit(password)
    return password


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    name: str


class RegisterIn(BaseModel):
    email: EmailStr
    name: str = Field(default="", max_length=120)
    # Plan constraint: password >= 8 chars is enforced here -> 422 E_422.
    # The UTF-8 byte ceiling is enforced by the shared validator below.
    password: str = Field(min_length=8, max_length=128)

    _enforce_password_bytes = field_validator("password")(_validate_password_bytes)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    _enforce_password_bytes = field_validator("password")(_validate_password_bytes)


class TokenPairOut(BaseModel):
    access_token: str
    refresh_token: str
    access_token_type: str = "bearer"


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=16, max_length=128)
