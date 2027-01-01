# SprintBoard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a multi-user Kanban board app: FastAPI + SQLAlchemy + SQLite backend, React + TypeScript + dnd-kit frontend, JWT auth with refresh rotation, full test coverage.

**Architecture:** Layered monolith (`routes → services → repositories → models`). Fractional float positioning for cards/columns. Stateless 15-min JWT access tokens; DB-stored, hashed, single-use 7-day refresh tokens. React SPA with TanStack Query; optimistic drag-and-drop persisting via one `move` endpoint.

**Tech Stack:** Python 3.15 / FastAPI / SQLAlchemy 2.0 / Alembic / SQLite (dev) · React 18 / Vite / TypeScript strict / TanStack Query 5 / @dnd-kit · pytest / Vitest+RTL / Playwright

**Spec:** `docs/architecture.md` (all requirements F1–F8, N1–N8, ADRs 001–009 live there)

## Completion Status (as of 2027-01-02, HEAD `88b02c0`)

- **Task 1 — completed** (commit `28cb799`).
- **Task 2 — completed** (commit `2bd5f19`).
- **Task 3 — completed** (commit `1d82b1d`).
- **Task 4 — completed** (commit `9fa1321`).
- **Task 5 — completed** (commit `8ff5b6e`), revised by the 2026-12-29
  refresh-token rejection-policy update (Phase 1A; superseding notes in
  Task 5 and Review Focus #2 above).
- **Task 6 — completed** (commit `aa69719`), including the Phase 1B
  safe-422 validation errors and the 72-byte password ceiling.
- **Task 7 — not started.** Tasks 8–12 not started.
- Step checkboxes below predate the implementation and are not
  maintained per step; the status above is authoritative.
- Post-implementation audit phases from the 2026-12-30 security review:
  Phase 1A (refresh-token rejection policy) and Phase 1B (safe
  validation errors, 72-byte password limit) completed and committed
  with Task 6; **Phase 1C (SECRET_KEY / ENV / token-TTL startup
  validation) completed in commit `d4f422c`** (2026-12-31: production
  `SECRET_KEY` minimum-length / placeholder / structure checks,
  unrecognized-ENV rejection, positive production TTLs; see
  architecture.md ADR-008). **Phase 1D (registration concurrency and
  email normalization) completed in commit `258203d`** (2027-01-01:
  `register` commit-guarded so the `users.email` unique index closes
  the check-then-insert race, strict duplicate-email `IntegrityError`
  classification via driver-structured diagnostics only, centralized
  `strip().lower()` email normalization in `app/email_utils.py`; see
  architecture.md ADR-009). **Phase 1E (rate-limiter hardening) completed
  in commit `88b02c0`** (2027-01-02: thread-safe atomic `admit()`,
  10,000-bucket maximum with fail-closed capacity, OrderedDict expired-
  bucket reclamation, per-client Retry-After from the oldest surviving
  hit and capacity-exhaustion Retry-After from earliest whole-bucket
  expiry, ASGI-provided client address only, optional `ApiError`
  headers, preserved sliding-window semantics and boolean API; see
  architecture.md). Task 7 (Card REST routes) remains pending.
- **Resolved (2027-01-01, commit `3a8fa85`):** the generic-500
  handler in `app/api/errors.py` no longer logs the formatted traceback
  (`exc_info=False`), and an idempotent `logging.Filter`
  (`SanitizeExceptionFilter`) on `uvicorn.error` in `app/main.py` strips
  exception info from records. Verified by 4 server-logging regression
  tests plus strengthened assertions in `test_auth_routes.py` and
  `test_validation_errors.py`; full suite 236 passed, one pre-existing
  warning. **Remaining limitation:** other library loggers,
  infrastructure logging and alternative deployment configurations
  remain outside verified coverage.

## Global Constraints

- Python 3.15, no C-extension deps beyond `bcrypt` (pure wheels exist) — ADR-004
- No Postgres-only SQL anywhere in models/migrations: JSON as TEXT, no ARRAY — ADR-002
- Error responses always: `{"detail": str, "code": "E_XXX"}` with codes from a central `ErrorCodes` registry in `app/api/errors.py`
- Every board-scoped resource handler must call `service.require_board_access(board_id, user, need="write"|"read")` — no route-level trust
- Position values: `float`, insert = midpoint of neighbors, append = `max+1.0`, rebase when gap < `1e-9` (`POSITION_EPSILON`)
- Access token TTL `900s`, refresh TTL `604800s` (7d), refresh stored as SHA-256 hex
- Frontend: TypeScript `strict: true`; no `any` in `src/` (use `unknown` + guards); all fetch through `apiClient` (never `fetch`/`axios` inline)
- All user-visible copy in English; dates in ISO-8601 UTC in API, locale-formatted in UI

## Review Focus

1. **Cross-user access via direct URL** — `GET /api/v1/cards/{id}` for a card on someone else's board returns 404 (not 403), tested in Task 9
2. **Refresh-token reuse** — presenting an already-rotated refresh token revokes *all* of that user's sessions (theft signal), tested in Task 5. *(Superseded 2026-12-29: replay of a **previously revoked** token is the mass-revocation case; unknown, ownership-mismatched, and expired-unrevoked presentations are rejected without revoking any sessions. See architecture.md ADR-005 (revised).)*
3. **Move-to-same-column-same-slot** — moving a card to exactly where it is returns 200 and no DB write, tested in Task 9
4. **Empty-board onboarding** — a freshly created board has Backlog/In Progress/Done with the owner as a member row, tested in Task 6
5. **Filter + position interplay** — filtering by label does not corrupt position math: a move computed from the *unfiltered* column order still lands correctly, tested in Task 9

---

### Task 1: Backend scaffold + database layer

**Files:**
- Create: `backend/requirements.txt`, `backend/.env.example`, `backend/app/__init__.py`, `backend/app/main.py`, `backend/app/config.py`, `backend/app/db.py`, `backend/app/api/__init__.py`, `backend/app/api/errors.py`, `backend/tests/__init__.py`, `backend/tests/conftest.py`, `backend/alembic.ini`, `backend/migrations/env.py` (+ empty `migrations/versions/.keep`), `backend/pyproject.toml`
- Test: `backend/tests/test_health.py`

**Interfaces:**
- Produces: `app.config.Settings` (fields: `DATABASE_URL`, `SECRET_KEY`, `ACCESS_TOKEN_TTL=900`, `REFRESH_TOKEN_TTL=604800`, `RATE_LIMIT=5`, `RATE_WINDOW=60`, all overridable via env, `.env` not read in tests); `app.db.SessionLocal` (session factory), `app.db.Base` (DeclarativeBase with `id` mixin helper `PKMixin`); `app.api.errors.ErrorCodes` (registry of `E_<status>`-style codes: E_400, E_401, E_403, E_404, E_409, E_422, E_429, E_500 — one per condition), `app.api.errors.api_error(status, code, message)` returning a FastAPI `JSONResponse`; a `TestClient` fixture in `conftest.py` wired to a temp-file SQLite (WAL on) with a clean schema per test; `POST /` → no, health endpoint `GET /api/v1/health` → `{"status":"ok"}`.

- [ ] **Step 1: Scaffolding**
  Create `backend/`, `venv`, `requirements.txt` pinning: `fastapi`, `uvicorn[standard]`, `sqlalchemy>=2.0.30`, `alembic`, `pydantic>=2`, `pydantic-settings`, `bcrypt`, `PyJWT`, `python-multipart`, `httpx` (tests), `pytest`. `uvloop` **not** installed (C extension; not needed). Create `conftest.py` with fixtures: `app` (fresh engine → `Base.metadata.create_all`), `client` (TestClient), `db` (session). `api/errors.py` defines `ErrorCodes` as an Enum-like dict and `api_error()`; `main.py` builds the FastAPI app, mounts `/api/v1` with health, and registers a global exception handler that wraps unhandled 500s into the standard error shape.
- [ ] **Step 2: Verify scaffold**
  Run: `cd backend && .venv\Scripts\activate && pytest tests/test_health.py -v` → PASS (health returns 200 `{"status":"ok"}`, error handler test: trigger an exception via a test-only route → body has `detail`+`code`).
- [ ] **Step 3: Commit** — `git add backend && git commit -m "backend scaffold: app, config, db, error registry, test fixtures"`

### Task 2: Data models + Alembic migration + position math

**Files:**
- Create: `backend/app/models.py` (or `models/` package with `user.py, board.py, card.py, label.py, token.py`), `backend/app/services/positions.py`, `backend/migrations/versions/0001_initial.py`
- Test: `backend/tests/test_models.py`, `backend/tests/test_positions.py`

**Interfaces:**
- Produces: ORM classes `User, Board, BoardMember, Column, Card, Label, CardLabel, RefreshToken` exactly per the class diagram in `docs/architecture.md` (`role: Literal["owner","member"]` on `BoardMember`; `Card.board_id` denormalized FK for cheap scoped queries; `position: Mapped[float]` on `Column`/`Card`; `RefreshToken.token_hash: Mapped[str]`, `revoked: Mapped[bool]`, `expires_at: Mapped[datetime]`).
- `services/positions.py`: `midpoint(prev: float | None, nxt: float | None) -> float` (None edges = -inf/+inf conventions → `append`), `needs_rebase(values: list[float]) -> bool` (True when any adjacent gap < `POSITION_EPSILON = 1e-9`), `rebase(values: list[float]) -> list[float]` (1.0, 2.0, … in order).
- [ ] **Step 1: Failing tests** — `test_positions.py`: `midpoint(1.0, 2.0) == 1.5`; `midpoint(None, 2.0) == 1.0` (prepend: (0+2)/2); `midpoint(5.0, None) == 6.0` (append: max+1); `needs_rebase([1.0, 1.0 + 1e-10]) is True`; `rebase([3.1,3.2,3.3]) == [1.0,2.0,3.0]`. `test_models.py`: create a user+board via ORM on the fixture db — board auto-gets 3 default columns and 1 `BoardMember(owner)` row (via service call in Task 6, but here test the raw relation round-trips: column→card FKs, label↔card M2M).
- [ ] **Step 2: Run → FAIL** (modules absent)
- [ ] **Step 3: Implement** models + `services/positions.py`. `midpoint(None, nxt)` = `(0 + nxt)/2` — i.e. prepend is relative to implicit 0; document the convention: *positions are always ≥ 1*, `prev=None` means "before the first".
- [ ] **Step 4: Run → PASS**, then `alembic revision --autogenerate` producing `0001_initial.py`; run `alembic upgrade head` on a scratch DB to confirm the migration alone builds the full schema; delete the scratch DB.
- [ ] **Step 5: Commit** — `git add -A && git commit -m "data models, alembic initial migration, fractional position math"`

### Task 3: Schemas + services for boards & membership

**Files:**
- Create: `backend/app/schemas/board.py` (`BoardCreate, BoardOut, MemberInvite, MemberOut`), `backend/app/services/boards.py`, `backend/app/repositories/boards.py`
- Test: `backend/tests/test_boards_service.py`

**Interfaces:**
- Produces: `BoardService.create_board(user, BoardCreate) -> Board` (creates default columns Backlog/In Progress/Done at positions 1.0/2.0/3.0 and the owner's `BoardMember(row, role="owner")`); `require_board_access(db, user, board_id, need: "read"|"write") -> Board` raising `api_error(404, "E_404", "board not found")` when the user is not a member (404 not 403 — don't leak existence; *code* still distinguishes for client branching). "write" ⇒ member at minimum; board title/description/membership changes are owner-only (`require_board_ownership`).
- [ ] **Step 1: Failing tests** — owner can read own board; **stranger gets 404** on read; owner-created board has 3 columns + owner membership row; inviting an existing email creates a `member` role row; re-inviting an existing member → `api_error(409, E_409, "already a member")`; inviting an email with no user → `api_error(404, E_404, "user not found")`; member cannot rename the board (403, `E_403`).
- [ ] **Step 2: Run → FAIL** · **Step 3: Implement** · **Step 4: Run → PASS** · **Step 5: Commit** — `git commit -m "board + membership services with permission matrix"`

### Task 4: Columns & labels services

**Files:**
- Create: `backend/app/services/columns.py`, `backend/app/services/labels.py`, `backend/app/schemas/column.py`, `backend/app/schemas/label.py`
- Test: `backend/tests/test_columns_labels_service.py`

**Interfaces:**
- Produces: `ColumnService.create(board, title, position: float|None)` — None ⇒ append via `midpoint(max, None)`; duplicate titles within a board → `api_error(409, E_409)`; last column in a board cannot be deleted (`api_error(409, E_409, "cannot delete last column")`). `LabelService.create(board, name, color)` — `color` is a hex `#[0-9a-fA-F]{6}` (validated); name unique per board (case-insensitive) → 409 on clash. Both check `require_board_access(need="write")` first.
- [ ] **Step 1: Failing tests** (append positions 4.0 after default 3; duplicate title 409; last-column delete 409; bad color `#zzz` → 422; bad color `#abc` → 422; duplicate label name (case-insensitive) → 409; read access by non-member → 404).
- [ ] **Step 2: Run → FAIL** · **Step 3: Implement** · **Step 4: Run → PASS** · **Step 5: Commit** — `git commit -m "column + label services"`

### Task 5: Auth — passwords, JWT, refresh rotation, rate limit

**Files:**
- Create: `backend/app/security/passwords.py`, `backend/app/security/jwt_tokens.py`, `backend/app/services/auth.py`, `backend/app/services/rate_limit.py`, `backend/app/schemas/auth.py`
- Test: `backend/tests/test_passwords.py`, `backend/tests/test_auth_service.py`

**Interfaces:**
- Produces: `hash_password(pw: str) -> str`, `verify_password(pw: str, hash: str) -> bool` (bcrypt cost 12; `E_422`-less pure functions). `issue_access_token(user_id, email) -> str` (HS256, `exp` = now + `ACCESS_TOKEN_TTL`), `decode_access_token(token) -> TokenPayload` raising `InvalidTokenError` (expired/invalid signatures both → 401 `E_401` at the route). `RefreshService.rotate(user, old_token: str | None) -> RefreshTokenPair` — new random 256-bit token, stored **hashed**; `old_token` row marked revoked; **if `old_token`'s row is already revoked → revoke ALL of user's tokens, then issue a fresh pair** (reuse ⇒ theft) — `pair.reuse_detected: bool` on the result. *(Superseded 2026-12-29: no replacement is ever issued on rejection, and mass revocation applies only to the previously-revoked (replay) case; unknown / mismatched / expired-unrevoked presentations are rejected without side effects. See architecture.md ADR-005 (revised).)* `RateLimiter(limit, window)` with `is_allowed(ip: str) -> bool`; unit-tested with fake clocks.
- [ ] **Step 1: Failing tests** — `verify(hash, wrong)` False, `verify(hash, right)` True; `decode` of tampered token raises; rotation: token A → B (A row revoked=True); rotating with B → C fine; **rotating with A again → all of user's tokens revoked and `reuse_detected=True` on the new pair**; rate limiter: 5 allowed, 6th denied, after window (fake clock +61s) allowed again; password `< 8 chars` rejected at schema layer (422, `E_422`).
- [ ] **Step 2: Run → FAIL** · **Step 3: Implement** · **Step 4: Run → PASS** · **Step 5: Commit** — `git commit -m "auth services: bcrypt, JWT, rotating hashed refresh tokens, rate limiter"`

### Task 6: Auth + board API routes (wiring services to FastAPI)

**Files:**
- Modify: `backend/app/main.py` (router registration), Create `backend/app/api/auth.py`, `backend/app/api/boards.py`, `backend/app/api/columns.py`, `backend/app/api/labels.py`, `backend/app/api/deps.py` (`get_current_user` from Bearer token)
- Test: `backend/tests/test_auth_routes.py`, `backend/tests/test_board_routes.py`

**Interfaces:**
- Produces: exact endpoints per the API table in the architecture doc. `get_current_user` → `User` or 401 `E_401`. Login enforces `RateLimiter` (429 `E_429` on breach — test with a limiter monkeypatched to limit=2). Register: 409 `E_409` on taken email. All board endpoints call `require_board_access` from Task 3.
- [ ] **Step 1: Failing tests** — full flow: register → login (pair returned, refresh hashed at rest — assert DB row ≠ returned token) → refresh → old refresh unusable (401 `E_401`) → create board → list boards → create column in it → logout (refresh revoked). Login rate-limit test. **Stranger hitting `/boards/{foreign_id}` gets 404**.
- [ ] **Step 2: Run → FAIL** · **Step 3: Implement routes** · **Step 4: Run → PASS** · **Step 5: Commit** — `git commit -m "auth + board/column/label routes"`

### Task 7: Cards — CRUD, move, filters

**Files:**
- Create: `backend/app/services/cards.py`, `backend/app/schemas/card.py`, `backend/app/api/cards.py`
- Test: `backend/tests/test_card_routes.py`

**Interfaces:**
- Produces: `CardService.create(board, column, CardCreate) -> Card` (position = append; labels by id, each must belong to the same board else `api_error(400, E_400)`). `CardService.move(db, card, target_column_id, before_id: str|None, after_id: str|None)` — `before/after` are card ids delimiting the gap; new position = `midpoint(pos(after), pos(before))`; **if before and after are both None and target column is the card's own column with card at the first position → no-op, return card untouched** (Review Focus #3); gap < epsilon ⇒ rebase target column (Review Focus #5 — rebase uses the full, unfiltered column order). `list_cards(board, label_id?, due_before?, due_after?, assignee?, q?) -> list[Card]` — `q` matches title OR description (case-insensitive LIKE); **filters are read-only, never affect stored positions**.
- [ ] **Step 1: Failing tests** — create card with foreign-board label → 400; move to midpoint computes expected float; no-op move returns 200 + same updated_at; filter `q` finds in title or description; `due_before`/`due_after` bounds inclusive; **filtered-view move correctness**: filter out 2 cards, move first visible to after last visible ⇒ stored positions still monotonic (assert via unfiltered column GET).
- [ ] **Step 2: Run → FAIL** · **Step 3: Implement** · **Step 4: Run → PASS** · **Step 5: Commit** — `git commit -m "card CRUD, fractional move, board-scoped filters"`

### Task 8: Frontend scaffold + API client + auth

**Files:**
- Create: `frontend/` via `npm create vite@latest` (react-ts template, `strict` tsconfig), `frontend/src/api/client.ts`, `frontend/src/api/types.ts`, `frontend/src/auth/AuthContext.tsx`, `frontend/src/auth/TokenStore.ts`, `frontend/src/pages/LoginPage.tsx`, `frontend/src/pages/RegisterPage.tsx`, `frontend/.env.example` (`VITE_API_URL`)
- Test: `frontend/src/api/__tests__/client.test.ts`

**Interfaces:**
- Consumes: backend endpoints Tasks 6–7 (shape from `docs/architecture.md` table).
- Produces: `apiClient` (axios instance, `VITE_API_URL`-based; request interceptor attaches access token; **response interceptor on 401: POST /auth/refresh once, retry original; on refresh failure → dispatch `auth:logout` event**); `useAuth()` hook (`user, login(email,pw), register(...), logout(), isAuthed`); `TokenStore` in `sessionStorage` (tab-isolated; XSS note documented in code comment); `LoginPage`/`RegisterPage` with form validation (email format, pw ≥ 8) and error-code → user message mapping (`E_409` → "Email already registered" etc.).
- [ ] **Step 1: Scaffolding** — `npm i react-router-dom @tanstack/react-query axios` and dev deps `vitest @testing-library/react jsdom @types/...`. **Tailwind deliberately skipped** — plain CSS modules + one `theme.css` (keeps dep count low; see ADR in README).
- [ ] **Step 2: Failing test** — `client.test.ts`: 401 on data call triggers exactly one refresh call then retries; second 401 with failed refresh → logout event + no retry loop (max 1 retry per request).
- [ ] **Step 3: Implement** · **Step 4: `npx vitest run` → PASS** · **Step 5: Commit** — `git commit -m "frontend scaffold, api client with refresh interceptor, auth pages"`

### Task 9: Board UI — columns, cards, drag-and-drop

**Files:**
- Create: `frontend/src/pages/BoardsPage.tsx`, `frontend/src/pages/BoardPage.tsx`, `frontend/src/components/Board/BoardView.tsx`, `Column.tsx`, `CardItem.tsx`, `CardModal.tsx`, `LabelChip.tsx`, `frontend/src/hooks/useBoardData.ts`
- Test: `frontend/src/components/Board/__tests__/CardItem.test.tsx`

**Interfaces:**
- Consumes: `useAuth`, `apiClient`, TanStack Query (`useBoard(id)` → columns with cards sorted by position — **backend returns columns with cards nested, sorted by position, in one GET `/boards/{id}` payload**; if Task 6's board GET doesn't nest cards yet, extend it in this task: `BoardDetailOut` with `columns: [ColumnOut{cards: [CardOut]}]` — add that schema to `schemas/board.py` and re-run Task 6 tests).
- Produces: dnd-kit setup: `DndContext` (sensors: PointerSensor + **KeyboardSensor for a11y**), `SortableContext` per column; on `onDragEnd` → optimistic reorder in local state → `POST /cards/{id}/move` with the before/after ids read from the post-drag order; on failure roll back the query cache. Board header: rename (owner only), invite member (owner), board list page with create-board + my-boards.
- [ ] **Step 1: Failing test** — `CardItem` renders title, label chips, due date (overdue ⇒ red + `aria-label="due"`); keyboard sensor test: focus card, space, arrow → move announces via `aria-live` region.
- [ ] **Step 2: Implement** — BoardView grid: responsive `grid-template-columns: repeat(auto-fit, minmax(280px, 1fr))` (mobile: horizontal scroll fallback ≤ 640px). Card modal: title, description, due date input, multi-label checkboxes, delete (confirm dialog). Filters bar (Task 10).
- [ ] **Step 3: `vitest run` → PASS; manual check via `npm run dev` + backend: create card, drag between columns, refresh ⇒ persisted** · **Step 4: Commit** — `git commit -m "board UI with dnd-kit drag & drop, card modal"`

### Task 10: Labels UI + filters + a11y polish

**Files:**
- Create: `frontend/src/components/Board/FilterBar.tsx`, `LabelManager.tsx`, `frontend/src/components/common/Modal.tsx`, `frontend/src/a11y/focusTrap.ts`
- Test: `frontend/src/components/Board/__tests__/FilterBar.test.tsx`

**Interfaces:**
- Produces: `FilterBar` (search `q`, label multi-select, due-before/after date inputs, clear-all) wired to `GET /cards` query params ⇒ `useFilteredCards(boardId, filters)`; `LabelManager` (create with color picker — preset swatches 8 colors + hex input, rename, delete with "in use on N cards" warning); focus trap in `Modal` (Tab cycles inside, Escape closes, focus returns to trigger); all interactive elements ≥ 44×44 px touch targets; contrast checked against the `theme.css` tokens (`--fg`/`--bg` ratios computed, documented in a `frontend/src/styles/contrast.md` note).
- [ ] **Step 1: Failing tests** — FilterBar renders controls, emits filter objects (`{q, labelIds, dueBefore, dueAfter}`); empty filters omitted from URL (no `?q=`).
- [ ] **Step 2: Implement** · **Step 3: vitest → PASS; manual: keyboard-only pass through login → create board → add card → move card (space/arrow) → filter → label** · **Step 4: Commit** — `git commit -m "filters, label manager, focus-trap modals, a11y pass"`

### Task 11: E2E smoke test (Playwright)

**Files:**
- Create: `e2e/` (playwright + TS), `e2e/smoke.spec.ts`, `e2e/helpers/api.ts`, `playwright.config.ts` (webServer fixture booting `uvicorn` on `:8100` and `vite preview` on `:4173` against `VITE_API_URL`)
- [ ] **Step 1: Write `smoke.spec.ts`** — register ("SprintBoard Smoke Test" bot, unique email per run) → lands on boards page with new board (or creates one) → rename board → add a column "Review" → add card "Ship v1" in it → drag to "Done" (mouse simulation) → reload page → card still in "Done" → logout → login again → board still there.
- [ ] **Step 2: `npx playwright test` → PASS** · **Step 3: Commit** — `git commit -m "playwright e2e smoke: full auth + drag-and-drop persistence"`

### Task 12: Security review + performance + documentation

**Files:**
- Modify: `README.md` (root: setup, run, test, deploy), `docs/SECURITY.md`, `docs/DEPLOYMENT.md`, `.gitignore`, `backend/.env.example`
- [ ] **Step 1: Security pass** (run the `security-reviewer` checklist manually over the diff): CSRF — tokens are Bearer header + `SameSite` n/a (no cookies used; refresh in `sessionStorage` ⇒ document the XSS trade-off explicitly in SECURITY.md); IDOR — re-run the stranger-access tests; input validation — Pydantic models are the boundary, confirm no route takes raw strings; rate limit — confirm 429 path; secrets — `SECRET_KEY` must come from env, app **refuses to start** without one in production mode (unit test).
- [ ] **Step 2: Performance pass**: `GET /boards/{id}` single round-trip (nested payload); add DB indexes on `card(column_id, position)`, `card(board_id)`, `label(board_id)`, `board_member(user_id)` — new Alembic migration `0002_indexes.py`; measure: creating 200 cards in a column stays < 50 ms/op (log-based check, no CI assertion needed — record in DEPLOYMENT.md).
- [ ] **Step 3: Docs**: root README (prereqs: Python 3.15, Node 20+; `make dev` targets or scripts; test commands), `DEPLOYMENT.md` (Docker: two-stage backend image + static-frontend served by nginx or the API; `DATABASE_URL=postgresql://…` switch; `SECRET_KEY` generation; Alembic `upgrade head` on startup).
- [ ] **Step 4: Full test suite green** — `pytest -q`, `npx vitest run`, `npx playwright test` all pass, paste results into the commit message · **Step 5: Commit** — `git commit -m "security review, db indexes, deployment docs"`
