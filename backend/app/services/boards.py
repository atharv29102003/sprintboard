"""Board + membership business rules and the access matrix.

Permission matrix (F2, F3, F8):
  - read:   any member (owner or member role)
  - write:  any member (edit columns/cards/labels)
  - owner:  only the owner (rename board, edit description, invite/remove
            members, delete board)
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import ApiError, ErrorCodes
from app.models import Board, BoardMember, Column_, User
from app.repositories import boards as boards_repo

DEFAULT_COLUMNS = ["Backlog", "In Progress", "Done"]


def require_board_access(
    db: Session, user: User, board_id: int, need: str = "read"
) -> Board:
    """Return the board if the user may access it, else 404.

    404 (not 403) is deliberate: it hides whether a board with that id
    exists from users who have no right to see it (see the architecture
    doc's IDOR note). The machine-readable ``code`` is still distinct.
    """
    membership = boards_repo.get_membership(db, board_id, user.id)
    if membership is None:
        raise ApiError(404, ErrorCodes.E_404, "board not found")

    if need == "owner" and not membership.is_owner:
        raise ApiError(403, ErrorCodes.E_403, "only the board owner can do this")

    board = boards_repo.get_board_with_members(db, board_id)
    if board is None:
        raise ApiError(404, ErrorCodes.E_404, "board not found")
    return board


def require_board_ownership(db: Session, user: User, board_id: int) -> Board:
    return require_board_access(db, user, board_id, need="owner")


def create_board(db: Session, user: User, title: str, description: str = "") -> Board:
    """Create a board with the owner's membership row and 3 default columns.

    Review Focus #4: a freshly created board always has Backlog / In
    Progress / Done and the owner as a member.
    """
    board = Board(title=title.strip(), description=description.strip(), owner_id=user.id)
    db.add(board)
    db.flush()

    owner_row = BoardMember(board_id=board.id, user_id=user.id, role="owner")
    db.add(owner_row)

    for i, col_title in enumerate(DEFAULT_COLUMNS, start=1):
        db.add(Column_(board_id=board.id, title=col_title, position=float(i)))

    db.commit()
    db.refresh(board)
    return board


def list_accessible_boards(db: Session, user: User) -> list[Board]:
    return boards_repo.list_user_boards(db, user.id)


def invite_member(db: Session, user: User, board_id: int, email: str) -> BoardMember:
    """Owner-only; adds the user as a 'member' role row."""
    require_board_ownership(db, user, board_id)

    invitee = boards_repo.get_user_by_email(db, email)
    if invitee is None:
        raise ApiError(404, ErrorCodes.E_404, "user not found")
    if invitee.id == user.id:
        raise ApiError(409, ErrorCodes.E_409_ALREADY_MEMBER, "you are already on this board")

    existing = boards_repo.get_membership(db, board_id, invitee.id)
    if existing is not None:
        raise ApiError(409, ErrorCodes.E_409_ALREADY_MEMBER, "already a member")

    membership = BoardMember(board_id=board_id, user_id=invitee.id, role="member")
    db.add(membership)
    db.commit()
    db.refresh(membership)
    return membership


def remove_member(db: Session, user: User, board_id: int, member_user_id: int) -> None:
    """Owner-only; cannot remove the owner themselves."""
    require_board_ownership(db, user, board_id)

    if member_user_id == user.id:
        raise ApiError(409, ErrorCodes.E_409_ALREADY_MEMBER, "the owner cannot be removed")

    membership = boards_repo.get_membership(db, board_id, member_user_id)
    if membership is None:
        raise ApiError(404, ErrorCodes.E_404, "member not found")

    db.delete(membership)
    db.commit()


def update_board(
    db: Session, user: User, board_id: int, title: str | None, description: str | None
) -> Board:
    board = require_board_ownership(db, user, board_id)
    if title is not None:
        board.title = title.strip()
    if description is not None:
        board.description = description.strip()
    db.commit()
    db.refresh(board)
    return board


def delete_board(db: Session, user: User, board_id: int) -> None:
    board = require_board_ownership(db, user, board_id)
    db.delete(board)
    db.commit()


# ---- Column services ----

def create_column(db: Session, board_id: int, title: str, position: float | None = None) -> Column_:
    """Create a column in a board. If position is None, append (prev+1)."""
    title = title.strip()
    # Check for duplicate title within this board
    existing = db.scalar(
        select(Column_).where(Column_.board_id == board_id, Column_.title == title)
    )
    if existing is not None:
        raise ApiError(409, ErrorCodes.E_409_DUPLICATE_TITLE, f"column '{title}' already exists")

    if position is None:
        # Find the last column's position to append after it
        last = db.scalar(
            select(Column_.position).where(Column_.board_id == board_id).order_by(Column_.position.desc())
        )
        if last is None:
            position = 1.0
        else:
            position = last + 1.0
    elif position <= 0:
        position = 1.0  # fallback; service contract guarantees positive

    column = Column_(board_id=board_id, title=title, position=position)
    db.add(column)
    db.flush()
    return column


def rebase_columns(db: Session, board_id: int) -> list[Column_]:
    """Rebase all columns of a board to 1.0, 2.0, 3.0, … (plan convention)."""
    columns = db.scalars(
        select(Column_).where(Column_.board_id == board_id).order_by(Column_.position)
    ).all()
    for i, col in enumerate(columns, start=1):
        col.position = float(i)
    db.commit()
    return columns


def update_column(db: Session, column: Column_, title: str | None = None, position: float | None = None) -> Column_:
    if title is not None:
        column.title = title.strip()
    if position is not None:
        column.position = position
    db.flush()
    return column


def delete_column(db: Session, column: Column_) -> None:
    db.delete(column)
    db.commit()


# ---- Label services ----

def create_label(db: Session, board_id: int, name: str, color: str = "#888888") -> Label:
    """Validate 7‑char hex color and create label."""
    # Portable cross-DB check; the DB constraint (length=7) is also in the model.
    color = color.strip()
    if not color.startswith("#") or len(color) != 7:
        raise ApiError(400, ErrorCodes.E_400, "color must be a 7‑character hex, e.g. #FF5733")
    # Ensure only hex digits
    if not all(c in "0123456789ABCDEFabcdef" for c in color[1:]):
        raise ApiError(400, ErrorCodes.E_400, "color must be a 7‑character hex, e.g. #FF5733")
    from app.models import Label as LabelModel
    # Check duplicate name within board
    existing = db.scalar(
        select(LabelModel).where(LabelModel.board_id == board_id, LabelModel.name == name)
    )
    if existing is not None:
        raise ApiError(409, ErrorCodes.E_409_DUPLICATE_LABEL, f"label '{name}' already exists")
    label = LabelModel(board_id=board_id, name=name, color=color)
    db.add(label)
    db.flush()
    return label


def update_label(db: Session, label: Label, name: str | None = None, color: str | None = None) -> Label:
    if name is not None:
        # Also check for duplicate
        from app.models import Label as LabelModel
        other = db.scalar(
            select(LabelModel).where(
                LabelModel.board_id == label.board_id, LabelModel.name == name, LabelModel.id != label.id
            )
        )
        if other is not None:
            raise ApiError(409, ErrorCodes.E_409_DUPLICATE_LABEL, f"label '{name}' already exists")
        label.name = name
    if color is not None:
        color = color.strip()
        if not color.startswith("#") or len(color) != 7 or not all(c in "0123456789ABCDEFabcdef" for c in color[1:]):
            raise ApiError(400, ErrorCodes.E_400, "color must be a 7‑character hex, e.g. #FF5733")
        label.color = color
    db.flush()
    return label


def delete_label(db: Session, label: Label) -> None:
    db.delete(label)
    db.commit()
