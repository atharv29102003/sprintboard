"""Column routes: board-scoped + flat /columns/{id} (Task 6, architecture table)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db import get_db
from app.models import Column_, User
from app.schemas.board import ColumnIn, ColumnOut, ColumnUpdate
from app.services import boards as board_svc

router = APIRouter(tags=["columns"])


@router.get("/boards/{board_id}/columns", response_model=list[ColumnOut])
def list_columns(
    board_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[Column_]:
    return board_svc.get_board_columns(db, user, board_id)


@router.post("/boards/{board_id}/columns", response_model=ColumnOut, status_code=201)
def create_column(
    board_id: int,
    body: ColumnIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Column_:
    return board_svc.create_column_in_board(db, user, board_id, body.title)


@router.put("/columns/{column_id}", response_model=ColumnOut)
def update_column(
    column_id: int,
    body: ColumnUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Column_:
    column = board_svc.get_column(db, user, column_id, need="write")
    return board_svc.update_column(db, column, body.title, body.position)


@router.delete("/columns/{column_id}", status_code=204)
def delete_column(
    column_id: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    column = board_svc.get_column(db, user, column_id, need="write")
    board_svc.delete_column(db, column)
