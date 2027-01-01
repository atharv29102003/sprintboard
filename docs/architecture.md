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
| GET/POST | `/boards/{id}/cards` (query: `label`, `due_before`, `due_after`, `assignee`, `q`) | filtered read — *planned, Task 7 (not yet implemented); any member of the board* |
| GET/PUT/DELETE | `/cards/{id}` | any member of the card's board — *planned, Task 7 (not yet implemented)* |
| POST | `/cards/{id}/move` | `{column_id, position_before, position_after}` — *planned, Task 7 (not yet implemented)* |
| GET/POST | `/boards/{id}/labels` | any member |
| PUT/DELETE | `/labels/{id}` | any member |

Error shape: `{ "detail": str, "code": "E_XXX" }` so the client can branch on codes, not strings.

## Input Validation & Error Handling

- Request bodies are validated by Pydantic schemas at the route boundary.
  `RequestValidationError` responses keep the stable
  `{"detail": "validation failed", "code": "E_422"}` shape and add a
  machine-readable `errors` list of controlled, per-field strings. Every
  string is built from a registry of recognized field names and the Pydantic
  error type; raw submitted values, request bodies, and exception context
  are never forwarded, so client input such as passwords or refresh tokens
  is not echoed in 422 bodies.
- Services raise `ApiError(status_code, code, message, extra=None)`; the
  registered exception handlers shape the responses:
  - `ApiError` → `{"detail": message, "code": code}` plus any `extra` keys;
  - FastAPI/Starlette `HTTPException` → mapped to a stable code via a
    status→code table (custom codes carried in the detail are preserved);
  - `RequestValidationError` → the 422 shape above;
  - any other unhandled exception → server-side log, generic
    `{"detail": "internal server error", "code": "E_500"}` — exception
    text never reaches the client.
- `api_error(status, code, message, extra=None)` builds the same response
  without raising, for handlers that return rather than raise.

## Transactions & Concurrency

- Each service mutation runs in a short transaction: ORM work, one
  `commit()`, then `refresh()` where the route needs server-assigned
  values (created boards, invited memberships, issued tokens).
- Refresh-token rotation (`RefreshService.rotate`) uses a conditional
  `UPDATE` matching `token_hash`, `user_id`, `revoked = false`,
  `expires_at > now`. Because that update can match at most one row, two
  simultaneous presentations of the same token cannot both revoke it:
  at most one rotation can successfully commit, and subsequent rotations
  of that token are rejected under the ADR-005 classification.
- When the successor insert or commit fails, the confirmed rollback
  reverses the attempted revocation — subject to the token's expiry and to
  any independent revocation that occurs in the meantime; the client is not
  guaranteed that an immediate retry will succeed.
- Observed regression-test outcomes: a SQLite write-lock probe plus
  repeated simultaneous-rotation rounds each produced a single committed
  rotation, with all tokens revoked afterward; the stale-session replay
  test confirms a consumed token triggers owner-wide revocation without a
  replacement. These results document the behavior tested, not a proof of
  every interleaving.
- SQLite databases run in WAL mode (set via a connection-time `PRAGMA` in
  `db.py`, applied to SQLite URLs only), which allows concurrent reads and
  writes under normal operating conditions; transactions are kept short to
  limit lock contention. The ORM layer is designed for PostgreSQL
  compatibility. PostgreSQL behavior has not yet been verified by the
  test suite.
- Registration (`services/auth.py:register`, Phase 1D, commit `258203d`):
  the sequential email lookup catches the common duplicate case, but the
  `users.email` unique index is the authoritative guard against the
  concurrent check-then-insert race. `register` wraps `db.commit()`:
  a strictly classified duplicate-email `IntegrityError` is rolled back
  and converted to the existing 409 `E_409_EMAIL_TAKEN`; every other
  `SQLAlchemyError` (e.g. `OperationalError`) is rolled back and
  re-raised unchanged so the session stays usable and no failure is
  misreported as a duplicate. Classification (ADR-009) uses
  driver-structured diagnostics only — never error-message text — so
  unrelated `IntegrityError`s (NOT NULL, trigger aborts, composite
  UNIQUE) are never converted.

## Key Decisions (ADR summary)

### ADR-001: Monolith over microservices
- **Context:** One product, two surfaces (API + SPA), a human-scale user base.
- **Decision:** Single FastAPI app, single SQLite/Postgres database, one deployable.
- **Alternatives:** Split services (auth, boards) — adds network hops, shared-DB complexity, and deployment surface for zero current benefit.
- **Consequences:** Simpler ops; a schema change touches one codebase; scaling later = run N app instances behind a load balancer with Postgres first.

### ADR-002: SQLite default, Postgres-compatible ORM layer
- **Context:** Local dev must run with zero services (N1).
- **Decision:** SQLAlchemy 2.0 with the `sqlite:///` URL as default; `DATABASE_URL` env var switches to Postgres. Alembic migrations only use cross-DB types (no `ARRAY`, no JSONB — JSON stored as TEXT).
- **Consequences:** No `jsonb` operator speed (irrelevant at this scale); WAL mode enabled for concurrent read/write during dev; `check_same_thread=False` + connection pool sized for the app. The ORM layer is designed for PostgreSQL compatibility; PostgreSQL behavior has not yet been verified by the test suite.

### ADR-003: Fractional (float) positioning for cards & columns
- **Context:** Drag-and-drop reorder must be a single API call without renumbering every sibling.
- **Decision:** `position REAL`; midpoint insert; full rebase of a column when the gap falls below 1e-9 (rare).
- **Alternatives:** Integer list positions (renumber storm per move), adjacency lists (hard to implement, weak consistency invariants).
- **Consequences:** O(1) writes; a guard rebase keeps precision safe across pathological sessions.

### ADR-004: bcrypt directly, not passlib
- **Context:** Python 3.15; `passlib`'s version-detection is broken against `bcrypt >= 4.1`.
- **Decision:** Use the `bcrypt` library behind a 4-line `hash_password`/`verify_password` wrapper in `app/security/passwords.py`.
- **Consequences:** One more small dependency, no maintenance risk; hashing params cost=12.
- **72-byte password ceiling:** SprintBoard enforces
  bcrypt's 72-byte UTF-8 input limit through a shared
  `ensure_password_within_limit` guard at the schema,
  service and hashing layers. Oversized passwords
  receive HTTP 422 at the API boundary. The hashing
  wrapper explicitly rejects oversized inputs,
  preventing silent truncation and inconsistent
  behavior across bcrypt versions.

### ADR-005: Refresh tokens in DB, access tokens stateless
- **Context:** Logout must invalidate an active session; a stateless JWT alone cannot do that.
- **Decision:** Access = HS256 JWT (15 min, no DB). Refresh = 256-bit random, stored **hashed (SHA-256)** in `refresh_tokens`, 7-day TTL, rotated on each use, old row revoked.
- **Consequences:** Revocation works; a stolen refresh token is only usable once; DB lookup on every refresh is acceptable (once per user-session per 15 min).
- **Revised 2026-12-29 (supersedes the original "revoke the whole chain on any reuse" reading):** a rejected refresh presentation is classified from the fresh persisted row, and only one class carries a mass-revocation side effect:
  - **valid** token → atomic rotation (conditional UPDATE + new row, one transaction);
  - **unknown** digest or **ownership mismatch** → reject, **no** session revocation, no replacement (the conditional UPDATE is scoped to the owner's rows, so no other user's sessions can be touched);
  - **expired but unrevoked** → reject, **no** mass revocation (expiration alone is not a theft signal);
  - **previously revoked** replay → theft signal: revoke **all** of the verified owner's sessions, mint no replacement, 401 `E_401`.
  Rejected presentations release their transaction (rollback when nothing was written) so no write lock is held. Regression tests pin all four classes at service and route level.

### ADR-006: dnd-kit, not react-beautiful-dnd
- **Context:** RBD is deprecated (archived in favor of dnd-kit).
- **Decision:** `@dnd-kit/core` + `@dnd-kit/sortable` for column/card drag, with keyboard sensor enabled.
- **Consequences:** Active maintenance; accessible keyboard moves; ~2 KB more than the legacy lib — acceptable.

### ADR-007: Vite + React 18 + TypeScript (strict)
- **Context:** Fast dev loop, first-class TS, broad hiring relevance.
- **Decision:** Vite 7, React 18, `strict: true`, TanStack Query v5 for server state, React Router 6 for the two routes (`/login|/register`, `/boards/:id`), axios for the API client with a refresh-token interceptor.
- **Consequences:** Token refresh is transparent to components; query invalidation keeps board state consistent after mutations.

### ADR-008: Fail-fast startup configuration validation (Phase 1C, commit `d4f422c`)
- **Context:** production deployments could boot with a missing, weak, or placeholder HS256 signing key, and a misspelled `ENV` value could silently skip every production protection.
- **Decision:** `create_app` (in `app/main.py`) runs a centralized, fail-fast validation before the app is ever served:
  - **`ENV`:** recognized names are `development`, `test`, `prod`, `production`, classified case-insensitively with surrounding whitespace ignored. Any unrecognized value (a typo such as `prodction`) is rejected at startup in *every* mode, so a configuration typo cannot disable the production checks below.
  - **`SECRET_KEY` (production only):** refused if unset/empty, whitespace-padded, a known placeholder (case-insensitive denylist including the value shipped in `backend/.env.example`), a single repeated character, or shorter than 32 UTF-8 bytes. The signing key is never transformed — padded keys are rejected, not stripped. Minimum length is a floor, **not** an entropy guarantee: production keys must be generated cryptographically (`secrets.token_urlsafe(64)`, command documented in `backend/.env.example`).
  - **Token TTLs (production only):** `ACCESS_TOKEN_TTL` and `REFRESH_TOKEN_TTL` must each be positive; the 900/604800 defaults are preserved and no upper bounds were introduced.
  - Non-production modes (`development`, `test`) skip the secret and TTL checks entirely, preserving the existing negative-TTL test-environment case used to verify expired-token rejection.
  - Refusal messages name the offending field and rule but never echo the submitted value, and no rejection path logs the key.
- **Consequences:** a misconfigured production boot is a loud `RuntimeError` at import/factory time instead of silently weak crypto; dev and test behavior is unchanged (verified by 116 regression tests in `backend/tests/test_config_validation.py`; full suite 217). Known limitation: length + structure checks do not guarantee entropy — generating a random key remains the operator's responsibility; a development-mode warning for weak keys is deferred.

### ADR-009: Strict duplicate-email classification and centralized email normalization (Phase 1D, commit `258203d`)
- **Context:** the registration lookup-then-insert pattern has a TOCTOU race: two simultaneous registrations of the same email can both pass the sequential lookup before either insert. Only the `users.email` unique index is the authoritative guard, but converting a commit failure to a 409 requires classifying the `IntegrityError` without ever misclassifying unrelated failures (lock errors, NOT NULL, trigger aborts, composite UNIQUE) as duplicates.
- **Decision:**
  - `register` wraps `db.commit()`: a classified duplicate-email `IntegrityError` → `db.rollback()` + existing 409 `E_409_EMAIL_TAKEN` (`from None`, no exception chaining leak); any other `SQLAlchemyError` → `db.rollback()` + re-raise unchanged.
  - Classification (`_is_duplicate_email_error`) is driven **only** by structured driver diagnostics, never by error-message text:
    - **SQLite:** exact match on the verified in-memory driver signature — `sqlite_errorname == "SQLITE_CONSTRAINT_UNIQUE"`, `sqlite_errorcode == 2067`, and message exactly `"UNIQUE constraint failed: users.email"`. No substring matching, so a composite UNIQUE violation that merely *contains* `users.email` classifies False; manually constructed `sqlite3` errors (no driver attributes) classify False.
    - **PostgreSQL:** `SQLSTATE 23505` **and** `diag.constraint_name == "ix_users_email"` (psycopg2 `pgcode` / psycopg3 `sqlstate` / libpq `diag` read in that order). A top-level `constraint_name` attribute with no `diag` is **not** consulted — no fallback.
  - Email identity is centralized as `normalize_email` = `strip().lower()` in a new pure module `app/email_utils.py` (zero `app.*` imports, so both service and repository layers share it without an import cycle). No provider aliasing (Gmail dot/plus collapsing) and no Unicode case folding — behavior unchanged, just de-duplicated across `register`, `verify_credentials` and `boards.get_user_by_email`.
- **Alternatives:** `ON CONFLICT DO NOTHING`/`ON DUPLICATE KEY` DDL (rejected: vendor-specific, breaks the SQLite/Postgres portability rule); classifying by substring on `"users.email"` in the message (rejected: composite UNIQUE and trigger aborts would false-positive); a repository→service import for normalization (rejected: `email_utils` keeps the layering rule intact).
- **Consequences:** the check-then-insert race is closed at the authoritative layer; all False classifications leave the error to the generic 500 path, which is strictly safer than a wrong 409. PostgreSQL classification is covered by **synthetic unit tests only** (no PG driver in the repo, per ADR-002's portability stance) — real-PostgreSQL behavior remains unverified. The duplicate-email path is pinned by a deterministic barrier-based concurrency test (two threads, both pass the lookup, exactly one 201 / one 409) verified on three independent runs; full suite 231.
- **Resolved (commit `3a8fa85`, 2027-01-01):** the generic-500 unhandled-exception handler (`app/api/errors.py`) no longer logs the formatted traceback (`exc_info=False`), and an idempotent `logging.Filter` (`SanitizeExceptionFilter`) on `uvicorn.error` in `app/main.py` strips `exc_info`/`exc_text`/`stack_info`/`args` from exception records. Verified by 4 server-logging regression tests. **Remaining limitation:** only the application and Uvicorn error loggers are covered; other library loggers, infrastructure logging (stdout/systemd/journald, reverse proxies, APM agents) and alternative deployment configurations remain outside verified coverage.
- **Resolved (commit `88b02c0`, 2027-01-02):** login rate limiter hardened. Thread-safe atomic `admit()` under a single lock; 10,000-bucket maximum with fail-closed capacity (no active-bucket eviction); OrderedDict expired-bucket reclamation; per-client Retry-After from the oldest surviving hit and capacity-exhaustion Retry-After from earliest whole-bucket expiry; ASGI-provided client address only (no X-Forwarded-For trust, "unknown" fallback); optional `ApiError` headers with unchanged 429 body; preserved sliding-window semantics and boolean API. 19 new regression tests; 255 passed. **Remaining limitations:** single-process in-memory limiter (ADR-004); bucket exhaustion can temporarily reject new legitimate clients; trusted-proxy security depends on Uvicorn deployment configuration; no Redis/distributed limiting.

## Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| SQLite write lock under concurrent drag-and-drop storms | WAL mode + short transactions; only one `move` endpoint, no polling loops |
| Position float precision exhaustion after thousands of midpoints | Rebase guard at gap < 1e-9 (unit-tested) |
| Refresh-token endpoint abuse (reuse attack) | Single-use rotation; on replay of a previously-rotated token, the verified owner's sessions are all revoked (original wording: "revocation of the whole chain on detected reuse" — superseded 2026-12-29 by the classification in ADR-005: unknown / mismatched / expired-unrevoked presentations are rejected without mass revocation) |
| Cross-user data leakage via direct card/column URLs | Every resource handler re-checks board membership in the service layer, not just the route decorator; covered by integration tests |
| Python 3.15 + C-extension compatibility | Pin `bcrypt` (pure-Wheel available), avoid `uvloop`/`uvicorn` C-edge cases: uvicorn workers run on asyncio, fine; pin tested versions in `requirements.txt` |
| Credential stuffing on `/auth/login` | In-memory per-IP sliding window: 5 req/60s, 429 on breach (unit-tested, documented as dev-grade; swap for redis later) |
| **RESOLVED** sensitive values in the 500 log path (commit `3a8fa85`) | The generic-500 handler now logs with `exc_info=False`, and an idempotent `logging.Filter` on `uvicorn.error` strips exception info from records. Verified by 4 server-logging regression tests. **Remaining limitation:** other library loggers, infrastructure logging and alternative deployment configurations remain outside verified coverage. |
| **RESOLVED** login rate limiting (commit `88b02c0`) | Thread-safe atomic admissions under a single lock; 10,000-bucket maximum with fail-closed capacity and no active-bucket eviction; OrderedDict expired-bucket reclamation; per-client Retry-After from the oldest surviving hit and capacity-exhaustion Retry-After from earliest whole-bucket expiry; ASGI-provided client address only (no X-Forwarded-For trust, "unknown" fallback); optional `ApiError` headers with unchanged 429 body. 19 new regression tests; 255 passed. **Remaining limitations:** single-process in-memory limiter (ADR-004); bucket exhaustion can temporarily reject new legitimate clients; trusted-proxy security depends on Uvicorn deployment configuration; no Redis/distributed limiting. |

## Testing Strategy

- **Unit:** position math, JWT issue/verify/rotation, password wrapper, rate limiter, schema validation.
- **Integration (TestClient + ephemeral SQLite):** full auth flow, board CRUD + permission matrix (owner vs member vs stranger), card move/reorder, label filters, refresh rotation & reuse detection.
- **Frontend component (Vitest + RTL):** card drag state, filter controls, token-refresh interceptor.
- **E2E smoke (Playwright):** register → board appears → create column → add card → move card → logout.
