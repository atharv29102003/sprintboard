"""ORM models — the single source of truth for schema (ADR-002).

Only cross-DB types are used: JSON payloads are stored as TEXT and
(when needed) parsed in Python, so the same model works on SQLite and
PostgreSQL without migration forks.

Primary keys:
  - single-PK tables define ``id: Mapped[int]`` via ``_pk()``
  - composite-PK tables (board_members, card_labels) define their PK
    inline; no ``id`` column.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _pk() -> Mapped[int]:
    """Integer autoincrement primary key column."""
    from sqlalchemy import Integer

    return mapped_column(Integer(), primary_key=True, nullable=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = _pk()
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    boards: Mapped[list["Board"]] = relationship(
        back_populates="owner", foreign_keys="Board.owner_id", cascade="all, delete-orphan"
    )
    memberships: Mapped[list["BoardMember"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Board(Base):
    __tablename__ = "boards"

    id: Mapped[int] = _pk()
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    owner: Mapped["User"] = relationship(back_populates="boards", foreign_keys=[owner_id])
    members: Mapped[list["BoardMember"]] = relationship(back_populates="board", cascade="all, delete-orphan")
    columns: Mapped[list["Column_"]] = relationship(
        back_populates="board", cascade="all, delete-orphan", order_by="Column_.position"
    )
    labels: Mapped[list["Label"]] = relationship(back_populates="board", cascade="all, delete-orphan")
    cards: Mapped[list["Card"]] = relationship(back_populates="board", cascade="all, delete-orphan")


class BoardMember(Base):
    """Join row carrying a role. Composite PK (board_id, user_id)."""

    __tablename__ = "board_members"
    __table_args__ = (UniqueConstraint("board_id", "user_id", name="uq_board_members_board_user"),)

    board_id: Mapped[int] = mapped_column(
        ForeignKey("boards.id", ondelete="CASCADE"), nullable=False, primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="member")
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    board: Mapped["Board"] = relationship(back_populates="members")
    user: Mapped["User"] = relationship(back_populates="memberships")

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


class Column_(Base):
    """Kanban column. ``Column`` shadows the SQLAlchemy column type, so we
    name the class ``Column_`` and expose a ``Column = Column_`` alias."""

    __tablename__ = "columns"
    __table_args__ = (UniqueConstraint("board_id", "title", name="uq_columns_board_title"),)

    id: Mapped[int] = _pk()
    board_id: Mapped[int] = mapped_column(
        ForeignKey("boards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    # Fractional ordering (ADR-003). REAL/FLOAT8 on both backends -> Python
    # float, which is what the position math in services/positions.py wants.
    position: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)

    board: Mapped["Board"] = relationship(back_populates="columns")
    cards: Mapped[list["Card"]] = relationship(
        back_populates="column", cascade="all, delete-orphan", order_by="Card.position"
    )


class Card(Base):
    __tablename__ = "cards"

    id: Mapped[int] = _pk()
    # Denormalized board FK so scoped queries (filters, moves) never join
    # through the column (plan Task 2 interface).
    board_id: Mapped[int] = mapped_column(
        ForeignKey("boards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    column_id: Mapped[int] = mapped_column(
        ForeignKey("columns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    position: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    board: Mapped["Board"] = relationship(back_populates="cards")
    column: Mapped["Column_"] = relationship(back_populates="cards")
    labels: Mapped[list["Label"]] = relationship(secondary="card_labels", back_populates="cards")


class Label(Base):
    __tablename__ = "labels"
    __table_args__ = (
        UniqueConstraint("board_id", "name", name="uq_labels_board_name"),
        # ``length()`` is the portable spelling (SQLite AND PostgreSQL);
        # char_length() does not exist in SQLite.
        CheckConstraint("length(color) = 7", name="ck_labels_color_seven_chars"),
    )

    id: Mapped[int] = _pk()
    board_id: Mapped[int] = mapped_column(
        ForeignKey("boards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    # "#RRGGBB"; the 7-char DB constraint is a backstop, format is
    # validated in the service layer (ADR-002 keeps constraints portable).
    color: Mapped[str] = mapped_column(String(7), nullable=False, default="#888888")

    board: Mapped["Board"] = relationship(back_populates="labels")
    cards: Mapped[list["Card"]] = relationship(secondary="card_labels", back_populates="labels")


class CardLabel(Base):
    """Composite PK (card_id, label_id)."""

    __tablename__ = "card_labels"

    card_id: Mapped[int] = mapped_column(
        ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, primary_key=True
    )
    label_id: Mapped[int] = mapped_column(
        ForeignKey("labels.id", ondelete="CASCADE"), nullable=False, primary_key=True
    )


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = _pk()
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # SHA-256 hex of the token; the raw value is never stored (ADR-005).
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped["User"] = relationship(back_populates="refresh_tokens")


Column = Column_  # alias so schemas/services can write "Column" naturally

__all__ = [
    "User",
    "Board",
    "BoardMember",
    "Column_",
    "Column",
    "Card",
    "Label",
    "CardLabel",
    "RefreshToken",
]
