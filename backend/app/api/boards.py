"""Board + membership routes (Task 6).

Routes contain no logic beyond calling one service method and applying the
member/owner access check (CLAUDE.md layering rule). Non-members get 404
E_404 — existence is hidden, per the architecture IDOR note.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db import get_db
from app.models import Board, User
from app.schemas.board import (
    BoardCreate,
    BoardDetailOut,
    BoardOut,
    BoardUpdate,
    MemberInvite,
    MemberOut,
)
from app.services import boards as board_svc

router = APIRouter(prefix="/boards", tags=["boards"])


def _member_out(m) -> MemberOut:
    return MemberOut(
        user_id=m.user_id,
        email=m.user.email,
        name=m.user.name,
        role=m.role,
    )


@router.get("", response_model=list[BoardOut])
def list_boards(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[Board]:
    return board_svc.list_accessible_boards(db, user)


@router.post("", response_model=BoardOut, status_code=201)
def create_board(
    body: BoardCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Board:
    return board_svc.create_board(db, user, body.title, body.description)


@router.get("/{board_id}", response_model=BoardDetailOut)
def get_board(
    board_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> BoardDetailOut:
    board = board_svc.get_board(db, user, board_id)
    return BoardDetailOut(
        id=board.id,
        title=board.title,
        description=board.description,
        owner_id=board.owner_id,
        created_at=board.created_at,
        updated_at=board.updated_at,
        members=[
            MemberOut(
                user_id=m.user_id,
                email=m.user.email,
                name=m.user.name,
                role=m.role,
            )
            for m in board.members
        ],
        columns=board.columns,
        labels=board.labels,
    )


@router.put("/{board_id}", response_model=BoardOut)
def update_board(
    board_id: int,
    body: BoardUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Board:
    return board_svc.update_board(db, user, board_id, body.title, body.description)


@router.delete("/{board_id}", status_code=204)
def delete_board(
    board_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    board_svc.delete_board(db, user, board_id)


@router.post("/{board_id}/members", status_code=201)
def invite_member(
    board_id: int,
    body: MemberInvite,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MemberOut:
    m = board_svc.invite_member(db, user, board_id, body.email)
    return _member_out(m)


@router.delete("/{board_id}/members/{member_user_id}", status_code=204)
def remove_member(
    board_id: int,
    member_user_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    board_svc.remove_member(db, user, board_id, member_user_id)
