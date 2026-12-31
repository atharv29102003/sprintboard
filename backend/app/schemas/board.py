"""Pydantic schemas for boards and membership."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class BoardCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=5000)


class BoardUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=5000)


class LabelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    color: str


class CardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    column_id: int
    title: str
    description: str
    due_date: date | None = None
    position: float
    labels: list[LabelOut] = []


class ColumnOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    position: float
    cards: list[CardOut] = []


class MemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    email: str
    name: str
    role: str


class BoardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str
    owner_id: int
    created_at: datetime
    updated_at: datetime


class BoardDetailOut(BoardOut):
    """Board with nested columns, cards, and members (Task 9 uses this)."""

    members: list[MemberOut] = []
    columns: list[ColumnOut] = []
    labels: list[LabelOut] = []


class ColumnIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class ColumnUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    position: float | None = Field(default=None, gt=0)


class LabelIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    color: str = Field(default="#888888", pattern=r"^#[0-9A-Fa-f]{6}$")


class LabelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")


class MemberInvite(BaseModel):
    email: EmailStr
