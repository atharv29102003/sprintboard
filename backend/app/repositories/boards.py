"""Board + membership + column + label queries."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.email_utils import normalize_email
from app.models import Board, BoardMember, Card, Column_, Label, User


def get_board_with_members(db: Session, board_id: int) -> Board | None:
    from sqlalchemy.orm import selectinload

    return db.scalar(
        select(Board).options(
            selectinload(Board.members).selectinload(BoardMember.user)
        ).where(Board.id == board_id)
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
    return db.scalar(select(User).where(User.email == normalize_email(email)))


def get_column(db: Session, column_id: int) -> Column_ | None:
    return db.scalar(select(Column_).where(Column_.id == column_id))


def get_label_by_id(db: Session, label_id: int) -> Label | None:
    return db.scalar(select(Label).where(Label.id == label_id))


def list_labels(db: Session, board_id: int) -> list[Label]:
    return list(
        db.scalars(select(Label).where(Label.board_id == board_id).order_by(Label.name)).all()
    )


def get_board_with_columns_and_labels(db: Session, board_id: int) -> Board | None:
    """Load a board eager‑loading columns + their cards + all labels + members."""
    return db.scalar(
        select(Board)
        .options(
            selectinload(Board.columns)
            .selectinload(Column_.cards)
            .selectinload(Card.labels),
            selectinload(Board.labels),
            selectinload(Board.members).selectinload(BoardMember.user),
        )
        .where(Board.id == board_id)
    )


def get_columns_with_cards_and_labels(db: Session, board_id: int) -> list[Column_]:
    """Convenient accessor: columns with their cards and labels."""
    return db.scalars(
        select(Column_)
        .options(
            selectinload(Column_.cards).selectinload(Card.labels),
        )
        .where(Column_.board_id == board_id)
        .order_by(Column_.position)
    ).all()


def get_label(db: Session, board_id: int, label_id: int) -> Label | None:
    return db.scalar(
        select(Label).where(Label.board_id == board_id, Label.id == label_id)
    )


def create_label(db: Session, board_id: int, name: str, color: str = "#888888") -> Label:
    label = Label(board_id=board_id, name=name, color=color)
    db.add(label)
    db.flush()
    return label


def update_label(db: Session, label: Label, name: str | None = None, color: str | None = None) -> Label:
    if name is not None:
        label.name = name
    if color is not None:
        label.color = color
    db.flush()
    return label


def delete_label(db: Session, label: Label) -> None:
    db.delete(label)
    db.flush()
