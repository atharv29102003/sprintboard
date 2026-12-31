"""Label routes: board-scoped + flat /labels/{id} (Task 6, architecture table)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db import get_db
from app.models import Label, User
from app.schemas.board import LabelIn, LabelOut, LabelUpdate
from app.services import boards as board_svc

router = APIRouter(tags=["labels"])


@router.get("/boards/{board_id}/labels", response_model=list[LabelOut])
def list_labels(
    board_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[Label]:
    return board_svc.list_labels(db, user, board_id)


@router.post("/boards/{board_id}/labels", response_model=LabelOut, status_code=201)
def create_label(
    board_id: int,
    body: LabelIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Label:
    return board_svc.create_label_in_board(db, user, board_id, body.name, body.color)


@router.put("/labels/{label_id}", response_model=LabelOut)
def update_label(
    label_id: int,
    body: LabelUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Label:
    label = board_svc.get_label(db, user, label_id, need="write")
    return board_svc.update_label(db, label, body.name, body.color)


@router.delete("/labels/{label_id}", status_code=204)
def delete_label(
    label_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    label = board_svc.get_label(db, user, label_id, need="write")
    board_svc.delete_label(db, label)
