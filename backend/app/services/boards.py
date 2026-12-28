"""Board + membership business rules and the access matrix.

Permission matrix (F2, F3, F8):
  - read:   any member (owner or member role)
  - write:  any member (edit columns/cards/labels)
  - owner:  only the owner (rename board, edit description, invite/remove
            members, delete board)
"""
from __future__ import annotations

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
