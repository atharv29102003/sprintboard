# SprintBoard

A portfolio-grade Kanban task manager. Drag-and-drop boards, columns and cards
with fractional positioning, team membership with an owner permission matrix,
JWT authentication with rotating refresh tokens, and a clean layered
FastAPI backend designed to run on SQLite out of the box and port to
PostgreSQL without schema changes.

![backend](https://img.shields.io/badge/backend-FastAPI-009586)
![orm](https://img.shields.io/badge/orm-SQLAlchemy%202.0-green)
![db](https://img.shields.io/badge/db-SQLite%20%7C%20PostgreSQL-blueviolet)

## Status

The project is under active development in tested milestones. Current state:

| Milestone | Status |
|---|---|
| Backend scaffold (app factory, unified error codes, health check) | ✅ |
| Data model + Alembic migration + fractional position math | ✅ |
| Board & membership services with permission matrix | ✅ |
| Column / label services | ⏳ |
| Auth (bcrypt + JWT + rotating refresh tokens + rate limiting) | ⏳ |
| REST routes (auth, boards, columns, labels, cards) | ⏳ |
| React + TypeScript frontend with dnd-kit | ⏳ |
| E2E (Playwright) + security review + deployment docs | ⏳ |

## Architecture

```
routes → services → repositories → models
```

- **`app/api/`** — HTTP layer: routers, unified `{detail, code}` error bodies
  with stable machine-readable codes (`E_403`, `E_409_ALREADY_MEMBER`, …).
- **`app/services/`** — domain rules: permission matrix, board onboarding,
  fractional position math (`midpoint` / `rebase` with epsilon guard).
- **`app/repositories/`** — SQL access, nothing but queries.
- **`app/models.py`** — SQLAlchemy 2.0 ORM; composite PKs on many-to-many
  joins; a denormalized `card.board_id` for cheap board-wide filtering.

Key decisions (full ADRs in `docs/architecture.md`):

- **Monolith first** — one deployable, layered so pieces stay swappable.
- **SQLite default, Postgres-portable schema** — no vendor-specific DDL
  (e.g. `length(color) = 7` instead of `char_length`).
- **Fractional card/column ordering** — a float position between neighbours;
  no renumbering on move; rebase when the gap drops below `1e-9`.
- **Security-first auth** — bcrypt (cost 12) passwords, HS256 JWT access
  tokens (15 min), SHA-256-hashed single-use refresh tokens with rotation;
  token reuse revokes all of a user's sessions.
- **404, not 403, for foreign boards** — non-member access returns
  `E_404` so board existence stays hidden.

## Getting started (backend)

Requires Python ≥ 3.12.

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate        # Windows (Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt

cp .env.example .env         # edit SECRET_KEY for anything but local dev
.venv\Scripts\alembic upgrade head
.venv\Scripts\python -m uvicorn app.main:app --reload
```

Health check: `GET http://127.0.0.1:8000/api/v1/health` → `{"status":"ok"}`.
Interactive API docs: `http://127.0.0.1:8000/api/v1/docs`.

### Tests

```bash
cd backend
.venv/Scripts/python -m pytest        # whole suite (temp-file SQLite per test)
```

### Configuration

All settings come from `backend/app/config.py` (pydantic-settings) and can be
overridden with environment variables or a `.env` file (see `.env.example`):

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./sprintboard.db` | Use `postgresql+psycopg://…` for Postgres |
| `SECRET_KEY` | — | **Required when `ENV=production`**; startup refuses to boot without it |
| `ENV` | `development` | `development` \| `production` |
| `RATE_LIMIT` / `RATE_WINDOW` | `5` / `60` | Per-IP login attempts per window |

## Repository layout

```
sprintboard/
├── backend/
│   ├── alembic.ini
│   ├── app/
│   │   ├── api/          # routers, error-code registry & handlers
│   │   ├── repositories/ # SQL access
│   │   ├── schemas/      # pydantic request/response models
│   │   ├── security/     # passwords, JWT, refresh tokens (in progress)
│   │   └── services/     # domain logic (boards, positions)
│   ├── migrations/       # Alembic (initial schema: 8 tables)
│   ├── tests/           # pytest: positions, models, health, board services
│   └── requirements.txt
└── docs/
    ├── architecture.md   # requirements, ADRs 001–007, API surface, risks
    └── superpowers/plans/# task-by-task TDD implementation plan
```

## Conventions

- **Errors:** every non-2xx body is `{"detail": "<message>", "code": "E_…"}`.
  Clients branch on `code`, never on `detail` strings.
- **Positioning:** floats; `midpoint(None, n) = n/2`, `midpoint(p, None) = p+1`,
  `midpoint(None, None) = 1.0`.
- **Commits:** conventional (`feat:`, `fix:`, `test:`, `docs:`, `chore:`).
- **Secrets:** never committed — `.env` is gitignored; only `.env.example`
  ships with placeholders.

See `CHANGELOG.md` for the development history.
