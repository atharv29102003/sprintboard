# SprintBoard — Agent Working Notes

Guidance for AI agents (and humans) working in this repository. Follow these
rules exactly; they encode decisions from `docs/architecture.md`.

## Commands

Work from the `backend/` directory; the virtualenv lives at `backend/.venv`.

```bash
# install deps
cd backend && python -m venv .venv && .venv/Scripts/activate && pip install -r requirements.txt

# run
.venv/Scripts/alembic upgrade head
.venv/Scripts/python -m uvicorn app.main:app --reload

# test (whole suite; each test gets its own temp-file SQLite)
.venv/Scripts/python -m pytest
.venv/Scripts/python -m pytest tests/test_boards_service.py -v   # targeted

# lint
.venv/Scripts/python -m ruff check .
```

On Windows under bash, invoke the venv as `backend/.venv/Scripts/python`
from the repo root.

## Architecture rules

- Layering is strict: `routes → services → repositories → models`.
  Services never touch SQLAlchemy directly beyond passing sessions;
  repositories contain no domain rules; routes contain no logic beyond
  calling one service method.
- Every board-scoped route must call `require_board_access(db, user, board_id, need)`
  (read/write/owner). Non-members get **404 `E_404`** (hides existence),
  not 403.
- Errors: raise `ApiError(status, ErrorCodes…, message)` in services;
  the app's exception handlers shape every non-2xx body as
  `{"detail": …, "code": "E_…"}`. Never return raw HTTPException details
  with free-text codes.
- Positioning: card/column `position` is a `Float` using
  `app.services.positions.midpoint` conventions —
  `midpoint(None, n)=n/2`, `midpoint(p, None)=p+1`, `midpoint(None, None)=1.0`;
  rebase with `rebase()` when `needs_rebase()` (gap < `POSITION_EPSILON`=1e-9).
- Schema must stay SQLite/Postgres-portable: no vendor-specific DDL or
  functions (e.g. use `length(color)=7`, not `char_length`).
- The `Column` ORM class is named `Column_` with a `Column` alias
  (shadows SQLAlchemy's `Column`).

## Security rules

- Passwords: bcrypt cost 12 via the `bcrypt` library directly
  (passlib is not used — it breaks on Python 3.15).
- Refresh tokens are stored **SHA-256-hashed**, are single-use, and rotate
  on every refresh; detected reuse revokes all of that user's tokens.
- Never commit `.env`, secrets, API keys, or credentials.
  Only `backend/.env.example` (placeholders) is tracked.
- `ENV=production` startup must keep refusing to boot without `SECRET_KEY`.

## Testing rules

- TDD: failing test → minimal implementation → green → commit.
- Tests use the `client` / `db` / `app` fixtures from `backend/tests/conftest.py`
  (fresh temp-file SQLite per test).
- Run the full suite before committing a milestone:
  `.venv/Scripts/python -m pytest` (currently 25 tests).
- Never claim a feature works without a passing test that exercises it.

## Conventions

- Conventional commits with detailed bodies (what/why/how tested).
- Keep `README.md` and `CHANGELOG.md` updated at milestones.
- Frontend (when started): no `any` in `frontend/src/`, dnd-kit for DnD.
- The task-by-task plan lives in
  `docs/superpowers/plans/2026-12-28-sprintboard.md` — follow it in order;
  each task's Interfaces block is the contract for neighbouring tasks.

## Milestone state (2026-12-28)

- Done: backend scaffold (T1), models + migration + positions (T2),
  board/membership services (T3).
- Next: T4 column/label services, T5 auth services, T6 routes.
