"""Board + membership queries."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Board, BoardMember, Column_, User


def get_board_with_members(db: Session, board_id: int) -> Board | None:
    return db.scalar(
        select(Board).options(selectinload(Board.members)).where(Board.id == board_id)
    )


def get_board_with_columns(db: Session, board_id: int) -> Board | None:
    return db.scalar(
        select(Board)
        .options(selectinload(Board.columns).selectinload(Column_.cards))
        .where(Board.id == board_id)
    )


def list_user_boards(db: Session, user_id: int) -> list[Board]:
    """Boards the user owns or is a member of, distinct, newest first."""
    return list(
        db.scalars(
            select(Board)
            .join(BoardMember, BoardMember.board_id == Board.id)
            .where(BoardMember.user_id == user_id)
            .order_by(Board.created_at.desc())
        ).all()
    )


def get_membership(db: Session, board_id: int, user_id: int) -> BoardMember | None:
    return db.scalar(
        select(BoardMember).where(
            BoardMember.board_id == board_id, BoardMember.user_id == user_id
        )
    )


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email.lower()))
