"""Board / column / label route tests (Task 6): auth'd CRUD + IDOR 404."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.services import rate_limit


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """Each test gets a fresh limiter on the auth router."""
    import app.api.auth as auth_routes
    from app.config import Settings

    auth_routes._limiter = rate_limit.get_rate_limiter(
        Settings(RATE_LIMIT=50, RATE_WINDOW=60, _env_file=None)
    )
    yield


def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, email: str, password: str = "longenough1") -> str:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _register_and_login(client: TestClient, email: str) -> str:
    r = client.post("/api/v1/auth/register", json={"email": email, "password": "longenough1"})
    assert r.status_code == 201, r.text
    return _login(client, email)


def test_board_crud_flow(client: TestClient):
    token = _register_and_login(client, "owner@x.com")

    # create → 201 with default columns
    r = client.post("/api/v1/boards", json={"title": "Sprint 1"}, headers=_auth_headers(token))
    assert r.status_code == 201, r.text
    board = r.json()
    assert board["title"] == "Sprint 1"

    # list includes it
    r = client.get("/api/v1/boards", headers=_auth_headers(token))
    assert r.status_code == 200
    assert any(b["id"] == board["id"] for b in r.json())

    # detail has default columns
    r = client.get(f"/api/v1/boards/{board['id']}", headers=_auth_headers(token))
    assert r.status_code == 200
    titles = [c["title"] for c in r.json()["columns"]]
    assert titles == ["Backlog", "In Progress", "Done"]

    # owner update
    r = client.put(
        f"/api/v1/boards/{board['id']}",
        json={"title": "Sprint 1 (renamed)"},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200
    assert r.json()["title"] == "Sprint 1 (renamed)"

    # owner delete
    r = client.delete(f"/api/v1/boards/{board['id']}", headers=_auth_headers(token))
    assert r.status_code == 204
    r = client.get(f"/api/v1/boards/{board['id']}", headers=_auth_headers(token))
    assert r.status_code == 404


def test_unauthenticated_board_access_401(client: TestClient):
    r = client.get("/api/v1/boards")
    assert r.status_code == 401
    assert r.json()["code"] == "E_401"


def test_stranger_board_access_404(client: TestClient):
    owner_token = _register_and_login(client, "owner@stranger.com")
    stranger_token = _register_and_login(client, "stranger@stranger.com")

    r = client.post("/api/v1/boards", json={"title": "Private"}, headers=_auth_headers(owner_token))
    board_id = r.json()["id"]

    for method, path in [
        ("get", f"/api/v1/boards/{board_id}"),
        ("get", f"/api/v1/boards/{board_id}/columns"),
        ("get", f"/api/v1/boards/{board_id}/labels"),
    ]:
        r = client.request(method, path, headers=_auth_headers(stranger_token))
        assert r.status_code == 404, f"{method} {path} expected 404, got {r.status_code}"
        assert r.json()["code"] == "E_404"


def test_member_invite_remove_flow(client: TestClient):
    owner_token = _register_and_login(client, "owner@members.com")
    guest_token = _register_and_login(client, "guest@members.com")

    r = client.post("/api/v1/boards", json={"title": "Team"}, headers=_auth_headers(owner_token))
    board_id = r.json()["id"]

    # owner invites guest
    r = client.post(
        f"/api/v1/boards/{board_id}/members",
        json={"email": "guest@members.com"},
        headers=_auth_headers(owner_token),
    )
    assert r.status_code == 201, r.text
    invite = r.json()
    assert invite["email"] == "guest@members.com"
    assert invite["role"] == "member"
    guest_user_id = invite["user_id"]

    # duplicate invite → 409
    r = client.post(
        f"/api/v1/boards/{board_id}/members",
        json={"email": "guest@members.com"},
        headers=_auth_headers(owner_token),
    )
    assert r.status_code == 409
    assert r.json()["code"] == "E_409_ALREADY_MEMBER"

    # guest can read the board now
    r = client.get(f"/api/v1/boards/{board_id}", headers=_auth_headers(guest_token))
    assert r.status_code == 200

    # member cannot invite (owner-only) → 403
    r = client.post(
        f"/api/v1/boards/{board_id}/members",
        json={"email": "ghost@members.com"},
        headers=_auth_headers(guest_token),
    )
    assert r.status_code == 403
    assert r.json()["code"] == "E_403"

    # member cannot update board title (owner-only) → 403
    r = client.put(
        f"/api/v1/boards/{board_id}",
        json={"title": "hax"},
        headers=_auth_headers(guest_token),
    )
    assert r.status_code == 403

    # owner removes guest
    r = client.delete(
        f"/api/v1/boards/{board_id}/members/{guest_user_id}",
        headers=_auth_headers(owner_token),
    )
    assert r.status_code == 204


def test_column_and_label_routes(client: TestClient):
    token = _register_and_login(client, "col@x.com")

    r = client.post("/api/v1/boards", json={"title": "Cols"}, headers=_auth_headers(token))
    board_id = r.json()["id"]

    # add a column
    r = client.post(
        f"/api/v1/boards/{board_id}/columns",
        json={"title": "Blocked"},
        headers=_auth_headers(token),
    )
    assert r.status_code == 201, r.text
    col = r.json()
    assert col["title"] == "Blocked"
    assert col["position"] == 4.0  # appends after the 3 default columns

    # duplicate column title → 409
    r = client.post(
        f"/api/v1/boards/{board_id}/columns",
        json={"title": "Blocked"},
        headers=_auth_headers(token),
    )
    assert r.status_code == 409
    assert r.json()["code"] == "E_409_DUPLICATE_TITLE"

    # rename via flat /columns/{id}
    r = client.put(
        f"/api/v1/columns/{col['id']}",
        json={"title": "Blocked!"},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Blocked!"

    # add a label
    r = client.post(
        f"/api/v1/boards/{board_id}/labels",
        json={"name": "critical", "color": "#FF0000"},
        headers=_auth_headers(token),
    )
    assert r.status_code == 201, r.text
    label = r.json()
    assert label["name"] == "critical"
    assert label["color"] == "#FF0000"

    # duplicate label name → 409
    r = client.post(
        f"/api/v1/boards/{board_id}/labels",
        json={"name": "critical"},
        headers=_auth_headers(token),
    )
    assert r.status_code == 409
    assert r.json()["code"] == "E_409_DUPLICATE_LABEL"

    # update label via flat /labels/{id}
    r = client.put(
        f"/api/v1/labels/{label['id']}",
        json={"color": "#00FF00"},
        headers=_auth_headers(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["color"] == "#00FF00"

    # delete label
    r = client.delete(f"/api/v1/labels/{label['id']}", headers=_auth_headers(token))
    assert r.status_code == 204

    # delete column
    r = client.delete(f"/api/v1/columns/{col['id']}", headers=_auth_headers(token))
    assert r.status_code == 204


# ---------------------------------------------------------------------------
# Phase 1D: email normalization at the API boundary (sequential coverage —
# invitation lookup by case-variant email does not exercise the concurrent
# unique-index race; that is covered by the service-level concurrency test).
# ---------------------------------------------------------------------------


def test_member_invite_case_variant_email(client: TestClient):
    """Sequential API coverage: inviting by a case/whitespace-variant of a
    registered email resolves to the stored identity (the invitation's
    echoed email is the normalized form)."""
    owner_token = _register_and_login(client, "inv-owner@members.com")
    _register_and_login(client, "GuestTwo@Members.com")

    r = client.post("/api/v1/boards", json={"title": "Inv"}, headers=_auth_headers(owner_token))
    board_id = r.json()["id"]

    r = client.post(
        f"/api/v1/boards/{board_id}/members",
        json={"email": "  guesttwo@MEMBERS.com "},
        headers=_auth_headers(owner_token),
    )
    assert r.status_code == 201, r.text
    invite = r.json()
    assert invite["email"] == "guesttwo@members.com"
    assert invite["role"] == "member"
