"""Task 2: ORM relation round-trips on a real (temp) database."""
from __future__ import annotations

from datetime import date

from app.models import Board, BoardMember, Card, CardLabel, Column_, Label, User

PLACEHOLDER_HASH = "x" * 128


def test_column_card_fk_roundtrip(db):
    user = User(email="u@example.com", password_hash=PLACEHOLDER_HASH, name="U")
    db.add(user)
    db.flush()

    board = Board(title="B", owner_id=user.id, description="d")
    db.add(board)
    db.flush()

    col = Column_(board_id=board.id, title="Backlog", position=1.0)
    db.add(col)
    db.flush()

    card = Card(board_id=board.id, column_id=col.id, title="c1", position=1.0, due_date=date(2026, 1, 1))
    db.add(card)
    db.flush()

    assert col.cards == [card]
    assert card.column is col
    assert card.due_date == date(2026, 1, 1)


def test_label_card_many_to_many(db):
    user = User(email="l@example.com", password_hash=PLACEHOLDER_HASH)
    db.add(user)
    db.flush()
    board = Board(title="B", owner_id=user.id)
    db.add(board)
    db.flush()

    label = Label(board_id=board.id, name="bug", color="#ff0000")
    db.add(label)
    db.flush()

    col = Column_(board_id=board.id, title="Backlog", position=1.0)
    db.add(col)
    db.flush()

    card = Card(board_id=board.id, column_id=col.id, title="t")
    card.labels.append(label)
    db.add(card)
    db.commit()

    db.refresh(card)
    assert [l.name for l in card.labels] == ["bug"]
    assert [c.title for c in label.cards] == ["t"]
    # The join row is persisted.
    join_rows = db.query(CardLabel).all()
    assert len(join_rows) == 1


def test_owner_membership_row(db):
    user = User(email="o@example.com", password_hash=PLACEHOLDER_HASH)
    db.add(user)
    db.flush()
    board = Board(title="B", owner_id=user.id)
    db.add(board)
    db.flush()

    membership = BoardMember(board_id=board.id, user_id=user.id, role="owner")
    db.add(membership)
    db.commit()

    assert membership.is_owner is True
    assert [m.user for m in board.members] == [user]
    assert board.owner is user


def test_cascade_delete_boards(db):
    user = User(email="d@example.com", password_hash=PLACEHOLDER_HASH)
    db.add(user)
    db.flush()
    board = Board(title="B", owner_id=user.id)
    db.add(board)
    db.flush()
    col = Column_(board_id=board.id, title="Backlog", position=1.0)
    db.add(col)
    db.flush()
    card = Card(board_id=board.id, column_id=col.id, title="c")
    db.add(card)
    db.commit()
    board_id = board.id
    db.delete(board)
    db.commit()

    assert db.query(Column_).filter_by(board_id=board_id).count() == 0
    assert db.query(Card).filter_by(board_id=board_id).count() == 0
