"""Auth request/response schemas (Task 5)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    name: str


class RegisterIn(BaseModel):
    email: EmailStr
    name: str = Field(default="", max_length=120)
    # Plan constraint: password >= 8 chars is enforced here -> 422 E_422.
    password: str = Field(min_length=8, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenPairOut(BaseModel):
    access_token: str
    refresh_token: str
    access_token_type: str = "bearer"


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=16, max_length=128)
