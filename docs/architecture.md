# SprintBoard — System Architecture

A multi-user Kanban board application: boards, ordered columns, draggable cards,
labels, due dates, search/filter, and JWT-based auth.

## Requirements Summary

### Functional
| ID | Requirement |
|----|-------------|
| F1 | Users can register (email + password) and authenticate via login; sessions persist through refresh tokens |
| F2 | Users own boards; boards have a title and a default column set (Backlog / In Progress / Done) |
| F3 | Members can be invited to a board by email; non-owner members can edit cards and columns but not the board itself or its membership |
| F4 | Boards contain ordered columns; columns contain cards; cards can be moved/reordered via explicit position API (drag-and-drop is client-side, order is persisted server-side) |
| F5 | Cards support: title, description, due date, label assignment, position |
| F6 | Labels: named colored tags per board; cards can carry multiple labels |
| F7 | Filtering: by label, due-date range, assignee, text search within a board |
| F8 | All data is scoped to the user's access (owner or member) — no cross-user leakage |

### Non-functional
| ID | Requirement |
|----|-------------|
| N1 | Local dev runs with zero external services: SQLite file database |
| N2 | One-line switch to PostgreSQL in production (driver + URL only) |
| N3 | Passwords hashed with bcrypt; no plaintext at rest or in logs |
| N4 | Login endpoint rate-limited (in-memory, per IP) to resist credential stuffing |
| N5 | Access tokens short-lived (15 min); refresh tokens (7 days) hashed at rest, single-use rotation |
| N6 | API is REST + JSON, versioned under `/api/v1`, OpenAPI docs available |
| N7 | Frontend is responsive (mobile → desktop), keyboard-navigable core flows, WCAG 2.1 AA contrast |
| N8 | Unit + integration tests on the backend; component tests + smoke e2e on the frontend |

## High-Level Architecture

Monolith (single FastAPI app) — over-engineering microservices for a local-first tool
is explicitly rejected (see ADR-001).

```mermaid
graph TD
    Browser["Browser (React SPA)"] -->|JSON, Bearer JWT| API["FastAPI app"]
    API --> Auth["/auth (register, login, refresh, logout)"]
    API --> Boards["/boards, /boards/{id}"]
    API --> Cols["/columns, /cards"]
    Auth --> JWK["JWT verify + DB refresh-token check"]
    Boards --> Svc["Services layer"]
    Cols --> Svc
    Auth --> Svc
    Svc --> Repo["Repositories (SQLAlchemy 2.0)"]
    Repo -->|SQLite (dev) / PostgreSQL (prod)| DB[("sprintboard.db")]
```

Layering rule (enforced by import boundaries):
`api/routes → services → repositories → models`. Routes never touch models
directly; services own business rules (permissions, ordering math, label
constraints); repositories own queries.

## Data Model

```mermaid
classDiagram
    class User { id, email, name, password_hash, created_at }
    class Board { id, title, description, owner_id FK, created_at }
    class BoardMember { board_id FK, user_id FK, role (owner|member), PK(board_id,user_id) }
    class Column { id, board_id FK, title, position (float) }
    class Card { id, column_id FK, board_id FK, title, description, due_date, position (float), created_at, updated_at }
    class Label { id, board_id FK, name, color }
    class CardLabel { card_id FK, label_id FK }
    class RefreshToken { id, user_id FK, token_hash, expires_at, revoked, created_at }

    User "1" --> "*" Board : owns
    User "1" --> "*/1" BoardMember : participates
    Board "1" --> "*" BoardMember
    Board "1" --> "*" Column
    Column "1" --> "*" Card
    Board "1" --> "*" Card
    Board "1" --> "*" Label
    Card "1" --> "*" CardLabel
    Label "1" --> "*" CardLabel
    User "1" --> "*" RefreshToken
```

**Positioning:** fractional (floating-point) ordering — new item between
`a` and `b` gets `(a+b)/2`; append gets `max+1.0`. No renumbering on move.
(See ADR-003.)

## API Surface (`/api/v1`)

| Method | Path | Notes |
|--------|------|-------|
| POST | `/auth/register` | 201 on success; 409 if email taken |
| POST | `/auth/login` | rate-limited; returns access + refresh |
| POST | `/auth/refresh` | rotates refresh token (old one revoked) |
| POST | `/auth/logout` | revokes the presented refresh token |
| GET | `/me` | current user profile |
| GET | `/boards` | boards I can access |
| POST | `/boards` | create board (owner) |
| GET/PUT/DELETE | `/boards/{id}` | member can read; owner can modify |
| POST | `/boards/{id}/members` | owner only; invite by email |
| DELETE | `/boards/{id}/members/{user_id}` | owner only |
| GET/POST | `/boards/{id}/columns` | any member |
| PUT/DELETE | `/columns/{id}` | any member |
| GET/POST | `/boards/{id}/cards` (query: `label`, `due_before`, `due_after`, `assignee`, `q`) | filtered read |
| GET/PUT/DELETE | `/cards/{id}` | any member of the card's board |
| POST | `/cards/{id}/move` | `{column_id, position_before, position_after}` |
| GET/POST | `/boards/{id}/labels` | any member |
| PUT/DELETE | `/labels/{id}` | any member |

Error shape: `{ "detail": str, "code": "E_XXX" }` so the client can branch on codes, not strings.

## Key Decisions (ADR summary)

### ADR-001: Monolith over microservices
- **Context:** One product, two surfaces (API + SPA), a human-scale user base.
- **Decision:** Single FastAPI app, single SQLite/Postgres database, one deployable.
- **Alternatives:** Split services (auth, boards) — adds network hops, shared-DB complexity, and deployment surface for zero current benefit.
- **Consequences:** Simpler ops; a schema change touches one codebase; scaling later = run N app instances behind a load balancer with Postgres first.

### ADR-002: SQLite default, Postgres-compatible ORM layer
- **Context:** Local dev must run with zero services (N1).
- **Decision:** SQLAlchemy 2.0 with the `sqlite:///` URL as default; `DATABASE_URL` env var switches to Postgres. Alembic migrations only use cross-DB types (no `ARRAY`, no JSONB — JSON stored as TEXT).
- **Consequences:** No `jsonb` operator speed (irrelevant at this scale); WAL mode enabled for concurrent read/write during dev; `check_same_thread=False` + connection pool sized for the app.

### ADR-003: Fractional (float) positioning for cards & columns
- **Context:** Drag-and-drop reorder must be a single API call without renumbering every sibling.
- **Decision:** `position REAL`; midpoint insert; full rebase of a column when the gap falls below 1e-9 (rare).
- **Alternatives:** Integer list positions (renumber storm per move), adjacency lists (hard to implement, weak consistency invariants).
- **Consequences:** O(1) writes; a guard rebase keeps precision safe across pathological sessions.

### ADR-004: bcrypt directly, not passlib
- **Context:** Python 3.15; `passlib`'s version-detection is broken against `bcrypt >= 4.1`.
- **Decision:** Use the `bcrypt` library behind a 4-line `hash_password`/`verify_password` wrapper in `app/security/passwords.py`.
- **Consequences:** One more small dependency, no maintenance risk; hashing params cost=12.

### ADR-005: Refresh tokens in DB, access tokens stateless
- **Context:** Logout must invalidate an active session; a stateless JWT alone cannot do that.
- **Decision:** Access = HS256 JWT (15 min, no DB). Refresh = 256-bit random, stored **hashed (SHA-256)** in `refresh_tokens`, 7-day TTL, rotated on each use, old row revoked.
- **Consequences:** Revocation works; a stolen refresh token is only usable once; DB lookup on every refresh is acceptable (once per user-session per 15 min).

### ADR-006: dnd-kit, not react-beautiful-dnd
- **Context:** RBD is deprecated (archived in favor of dnd-kit).
- **Decision:** `@dnd-kit/core` + `@dnd-kit/sortable` for column/card drag, with keyboard sensor enabled.
- **Consequences:** Active maintenance; accessible keyboard moves; ~2 KB more than the legacy lib — acceptable.

### ADR-007: Vite + React 18 + TypeScript (strict)
- **Context:** Fast dev loop, first-class TS, broad hiring relevance.
- **Decision:** Vite 7, React 18, `strict: true`, TanStack Query v5 for server state, React Router 6 for the two routes (`/login|/register`, `/boards/:id`), axios for the API client with a refresh-token interceptor.
- **Consequences:** Token refresh is transparent to components; query invalidation keeps board state consistent after mutations.

## Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| SQLite write lock under concurrent drag-and-drop storms | WAL mode + short transactions; only one `move` endpoint, no polling loops |
| Position float precision exhaustion after thousands of midpoints | Rebase guard at gap < 1e-9 (unit-tested) |
| Refresh-token endpoint abuse (reuse attack) | Single-use rotation + revocation of the whole chain on detected reuse |
| Cross-user data leakage via direct card/column URLs | Every resource handler re-checks board membership in the service layer, not just the route decorator; covered by integration tests |
| Python 3.15 + C-extension compatibility | Pin `bcrypt` (pure-Wheel available), avoid `uvloop`/`uvicorn` C-edge cases: uvicorn workers run on asyncio, fine; pin tested versions in `requirements.txt` |
| Credential stuffing on `/auth/login` | In-memory per-IP sliding window: 5 req/60s, 429 on breach (unit-tested, documented as dev-grade; swap for redis later) |

## Testing Strategy

- **Unit:** position math, JWT issue/verify/rotation, password wrapper, rate limiter, schema validation.
- **Integration (TestClient + ephemeral SQLite):** full auth flow, board CRUD + permission matrix (owner vs member vs stranger), card move/reorder, label filters, refresh rotation & reuse detection.
- **Frontend component (Vitest + RTL):** card drag state, filter controls, token-refresh interceptor.
- **E2E smoke (Playwright):** register → board appears → create column → add card → move card → logout.
