"""Task 3: board + membership permission matrix, default columns, invites."""
from __future__ import annotations

from app.models import Board, BoardMember, Column_, User
from app.services import boards as svc
from app.api.errors import ApiError

PLACEHOLDER_HASH = "x" * 128


def _mk_user(db, email: str, name: str = "") -> User:
    u = User(email=email, password_hash=PLACEHOLDER_HASH, name=name or email.split("@")[0])
    db.add(u)
    db.commit()
    return u


def test_create_board_gives_default_columns_and_owner_membership(db):
    owner = _mk_user(db, "owner@example.com")
    board = svc.create_board(db, owner, "Sprint 1", "desc")

    titles = [c.title for c in board.columns]
    assert titles == ["Backlog", "In Progress", "Done"]
    assert [c.position for c in board.columns] == [1.0, 2.0, 3.0]

    members = db.query(BoardMember).filter_by(board_id=board.id).all()
    assert len(members) == 1
    assert members[0].role == "owner"
    assert members[0].user_id == owner.id


def test_owner_can_read_own_board(db):
    owner = _mk_user(db, "o@example.com")
    board = svc.create_board(db, owner, "B")
    got = svc.require_board_access(db, owner, board.id, need="read")
    assert got.id == board.id


def test_stranger_gets_404_not_403(db):
    owner = _mk_user(db, "o@example.com")
    board = svc.create_board(db, owner, "B")
    stranger = _mk_user(db, "s@example.com")
    try:
        svc.require_board_access(db, stranger, board.id, need="read")
        assert False, "expected ApiError"
    except ApiError as e:
        assert e.status_code == 404


def test_member_cannot_do_owner_actions(db):
    owner = _mk_user(db, "o@example.com")
    board = svc.create_board(db, owner, "B")
    member = _mk_user(db, "m@example.com")
    svc.invite_member(db, owner, board.id, "m@example.com")

    try:
        svc.update_board(db, member, board.id, "Hacked", None)
        assert False, "member must not rename the board"
    except ApiError as e:
        assert e.status_code == 403
        assert e.code == "E_403"

    # but a member CAN read and write (e.g. create cards) — read check passes
    svc.require_board_access(db, member, board.id, need="write")


def test_invite_existing_email_creates_member_row(db):
    owner = _mk_user(db, "o@example.com")
    board = svc.create_board(db, owner, "B")
    _mk_user(db, "m2@example.com")
    mrow = svc.invite_member(db, owner, board.id, "m2@example.com")
    assert mrow.role == "member"


def test_invite_user_not_found_is_404(db):
    owner = _mk_user(db, "o@example.com")
    board = svc.create_board(db, owner, "B")
    try:
        svc.invite_member(db, owner, board.id, "ghost@example.com")
        assert False
    except ApiError as e:
        assert e.status_code == 404
        assert e.code == "E_404"


def test_invite_duplicate_is_409(db):
    owner = _mk_user(db, "o@example.com")
    board = svc.create_board(db, owner, "B")
    _mk_user(db, "m@example.com")
    svc.invite_member(db, owner, board.id, "m@example.com")
    try:
        svc.invite_member(db, owner, board.id, "m@example.com")
        assert False
    except ApiError as e:
        assert e.status_code == 409
        assert e.code == "E_409_ALREADY_MEMBER"


def test_remove_member(db):
    owner = _mk_user(db, "o@example.com")
    board = svc.create_board(db, owner, "B")
    member = _mk_user(db, "m@example.com")
    svc.invite_member(db, owner, board.id, "m@example.com")
    svc.remove_member(db, owner, board.id, member.id)
    assert db.query(BoardMember).filter_by(board_id=board.id).count() == 1


def test_owner_cannot_remove_themselves(db):
    owner = _mk_user(db, "o@example.com")
    board = svc.create_board(db, owner, "B")
    try:
        svc.remove_member(db, owner, board.id, owner.id)
        assert False
    except ApiError as e:
        assert e.status_code == 409


# ---- Task 4: column & label services ----

def test_create_column_appends_at_next_position(db):
    owner = _mk_user(db, "owner@example.com")
    board = svc.create_board(db, owner, "Sprint 1")
    # Board already has Backlog/In Progress/Done at 1.0/2.0/3.0
    # Appending a 4th should place it at 4.0
    col = svc.create_column(db, board.id, "Review")
    assert col.title == "Review"
    assert col.position == 4.0


def test_create_column_with_explicit_position(db):
    owner = _mk_user(db, "owner@example.com")
    board = svc.create_board(db, owner, "Sprint 1")
    col = svc.create_column(db, board.id, "Design", position=5.5)
    assert col.title == "Design"
    assert col.position == 5.5


def test_rebase_columns(db):
    owner = _mk_user(db, "owner@example.com")
    board = svc.create_board(db, owner, "Sprint 1")
    # Board already has Backlog/In Progress/Done; add columns with unique titles
    svc.create_column(db, board.id, "Review")
    svc.create_column(db, board.id, "Testing")
    # Rebase should set positions to 1.0, 2.0, 3.0, 4.0
    cols = svc.rebase_columns(db, board.id)
    assert len(cols) == 5  # default 3 + 2 added
    assert [c.position for c in cols] == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_create_label_valid_hex(db):
    owner = _mk_user(db, "owner@example.com")
    board = svc.create_board(db, owner, "Sprint 1")
    lab = svc.create_label(db, board.id, "Critical", "#FF5733")
    assert lab.name == "Critical"
    assert lab.color == "#FF5733"


def test_create_label_duplicate_name(db):
    owner = _mk_user(db, "owner@example.com")
    board = svc.create_board(db, owner, "Sprint 1")
    svc.create_label(db, board.id, "Critical", "#FF5733")
    try:
        svc.create_label(db, board.id, "Critical", "#CCCCCC")
        assert False, "expected ApiError"
    except ApiError as e:
        assert e.status_code == 409
        assert e.code == "E_409_DUPLICATE_LABEL"


def test_create_label_invalid_color_format(db):
    owner = _mk_user(db, "owner@example.com")
    board = svc.create_board(db, owner, "Sprint 1")
    try:
        svc.create_label(db, board.id, "Bad", "not-a-color")
        assert False, "expected ApiError"
    except ApiError as e:
        assert e.status_code == 400
        assert e.code == "E_400"


def test_update_label(db):
    owner = _mk_user(db, "owner@example.com")
    board = svc.create_board(db, owner, "Sprint 1")
    lab = svc.create_label(db, board.id, "Critical", "#FF5733")
    updated = svc.update_label(db, lab, color="#CCCCCC")
    assert updated.color == "#CCCCCC"
    updated = svc.update_label(db, lab, name="Urgent")
    assert updated.name == "Urgent"


def test_delete_label(db):
    owner = _mk_user(db, "owner@example.com")
    board = svc.create_board(db, owner, "Sprint 1")
    lab = svc.create_label(db, board.id, "Critical", "#FF5733")
    svc.delete_label(db, lab)
    remaining = db.query(type(lab)).filter_by(board_id=board.id).count()
    assert remaining == 0
