# SprintBoard Progress

## Current Development Status
- **Milestone**: Tasks 1–6 and backend audit Phases 1A, 1B and 1C
  completed. Task 6 routes plus the Phase 1A/1B audit work are in commit
  `aa69719` (`feat(api): implement Task 6 routes and harden
  authentication`, 2026-12-31); Phase 1C (configuration startup
  hardening) is in commit `d4f422c` (2026-12-31).
- **Master backend audit**: Phase 1A (refresh-token rejection policy) and
  Phase 1B (safe validation errors and 72-byte password limit) complete,
  committed with Task 6 (`aa69719`). Phase 1C (SECRET_KEY/JWT
  configuration validation) complete in `d4f422c`. Phases 1D and 1E
  remain pending.
- **Backend verification** (2026-12-31, after `d4f422c`)
  - 217 tests passed, zero failures (101 at the `aa69719` baseline plus
    116 new configuration-validation tests in
    `tests/test_config_validation.py`).
  - Ruff reported zero violations.
  - Integration tests use isolated SQLite databases.
  - Task 6 implementation committed in `aa69719`; Phase 1C committed in
    `d4f422c`.
- **Master backend audit, Phase 1A (refresh-token rejection policy) — COMPLETE**
  (2026-12-29): `RefreshService.rotate` now classifies rejected presentations
  instead of mass-revoking on any `rowcount == 0`:
  - Unknown digest, ownership mismatch, or expired-unrevoked → reject, **no**
    session revocation, no replacement; `db.rollback()` releases any open
    transaction so an independent session is not blocked by a SQLite write
    lock.
  - Replay of a previously-revoked token → theft signal: revoke ALL refresh
    sessions of the verified owner, no replacement minted.
  - Classification reads fresh persisted values (`db.expire_all()` before the
    lookup); owner identity comes from the verified user, never the client.
  - 7 new regression tests (5 service-level in test_auth_service.py incl. an
    SQLite write-lock probe, 2 route-level in test_auth_routes.py).
  - Docs updated: auth.py docstrings, architecture.md ADR-005 (revised block,
    superseding note), plans file (superseding notes, history preserved),
    CHANGELOG. Verification: 27/27 targeted, 2/2 concurrency re-run,
    73/73 full suite, Ruff clean, `git diff --check` clean (exit 0 each).
- **Master backend audit, Phase 1C (configuration startup hardening) —
  COMPLETE (2026-12-31, commit `d4f422c`):**
  - **Centralized startup validation** (`app.main`
    `_validate_startup_configuration`, run by `create_app` before the app
    is served): in production mode a `SECRET_KEY` that is unset, empty,
    whitespace-padded, a known placeholder (case-insensitive denylist
    including the `backend/.env.example` value and the public test-fixture
    key), a single repeated character, or shorter than 32 UTF-8 bytes is
    refused with a `RuntimeError` that names the offending field but never
    echoes the submitted value. Rejection messages reference key
    generation via `backend/.env.example` only; the stale
    `docs/SECURITY.md` reference was removed.
  - The 32-byte minimum is a floor, not an entropy guarantee: minimum
    length does not guarantee cryptographic entropy, so production keys
    must be generated cryptographically (command in
    `backend/.env.example`). The signing key is never transformed —
    whitespace-padded keys are rejected, not stripped.
  - **ENV hardening** (`app.config`): a recognized set
    (`development`, `test`, `prod`, `production`); classification is
    case-insensitive with surrounding whitespace ignored
    (`strip().lower()`). Unrecognized ENV values (typos such as
    `prodction`, `staging`, `dev`) are rejected at startup in *every*
    mode, so a configuration typo cannot silently disable the production
    protections.
  - **Positive-TTL rule (production only):** `ACCESS_TOKEN_TTL` and
    `REFRESH_TOKEN_TTL` must each be > 0; defaults 900/604800 are
    preserved and no upper bounds were introduced.
  - Development/test compatibility preserved: non-production modes skip
    the secret and TTL checks, including the existing negative-TTL
    test-environment case in `test_passwords.py`.
  - 116 new regression tests in `tests/test_config_validation.py`
    (test-first: 76 failed against the pre-implementation code).
- **Master backend audit, Phase 1B (safe 422 validation errors + 72-byte
  password limit) — COMPLETE (2026-12-30):**
  - **1B.1 Safe validation errors** (`app/api/errors.py`): the 422
    `RequestValidationError` handler now includes a machine-readable
    `errors` list of controlled per-field strings, built from a
    recognized-field allowlist with a generic fallback ("invalid" /
    "required"); min/max-length bounds are reported only when Pydantic
    validated them as ints. Raw `input`, `msg`, `ctx`, exception
    objects, and request bodies are never forwarded. The stable
    `{"detail": "validation failed", "code": "E_422"}` 422 shape is
    preserved; custom-validator `ValueError`s stay 422 E_422 instead of
    escalating to 500, and no global Pydantic handler was added.
  - **1B.2 72-byte password limit** (`app/security/passwords.py`,
    `app/schemas/auth.py`, `app/services/auth.py`): shared helper
    `ensure_password_within_limit` enforces the 72-byte UTF-8 bcrypt
    maximum (`MAX_PASSWORD_BYTES = 72`). `hash_password` rejects
    oversized input with a `ValueError`; `verify_password` returns
    `False` for oversized input — no silent truncation anywhere;
    bcrypt cost 12 is unchanged. The schema layer enforces the bound
    on `RegisterIn` and `LoginIn` (existing minimums preserved: 8 for
    registration, 1 for login), and the service layer guards
    registration and credential lookup before any user lookup or
    bcrypt call, returning 422 E_422 for oversized passwords.
  - 28 new regression tests (17 in test_validation_errors.py, 8 in
    test_auth_service.py, 3 in test_passwords.py): 72/73-byte and
    72/75-byte UTF-8 boundary cases, valid 72-byte ASCII/Unicode
    register+login roundtrips, controlled-message checks, and
    log-capture checks asserting that synthetic password, refresh
    token, and `Authorization`/`Bearer` markers did not appear in
    captured application log messages using `record.getMessage()`
    — this documents the tested coverage; it is not a claim that
    all log paths are exhaustively protected.
  - Verification (exact): targeted 4-file run **63 passed, EXIT=0**;
    full backend suite **101 passed, EXIT=0** (Phase 1A baseline:
    73 passed); 1 pre-existing `StarletteDeprecationWarning` (third-party
    fastapi/testclient import); Ruff `ruff check .` in backend:
    "All checks passed!", **EXIT=0**; `git diff --check` from repo
    root: **EXIT=0** (one informational CRLF warning on
    backend/app/services/auth.py, no error).
- **Completed**: Tasks 1–6 fully implemented, tested, and committed.
- **Task 6**: API routes wired, full suite green, Ruff clean. Final refresh-token
  concurrency hardening applied: rotation is a conditional SQL UPDATE
  (`token_hash`, `user_id`, `revoked=False`, `expires_at > now`) so two
  simultaneous requests with the same token can never both succeed, and the
  revoke + insert share one commit (a failed insert rolls the revocation back).
  New regression tests: SQLite insert failure → full rollback + retry, 5 rounds
  of two simultaneous rotations (exactly one success, all tokens revoked after),
  stale-session replay.

## Completed Tasks

### Task 1: Backend Scaffold ✅
- FastAPI app factory with health check endpoint
- Central error-code registry (`ErrorCodes` enum with E_400 through E_500, plus sub-codes)
- Global exception handlers standardizing `{detail, code}` response shape
- Test fixtures with per-test temp-file SQLite isolation
- Health test passing: `GET /api/v1/health` → `{"status":"ok"}`

### Task 2: Data Models + Alembic Migration ✅
- ORM models: `User`, `Board`, `BoardMember`, `Column_`, `Card`, `Label`, `CardLabel`, `RefreshToken`
- Alembic initial migration `0001_initial.py`
- Fractional position math: `midpoint()`, `needs_rebase()`, `rebase()` in `services/positions.py`

### Task 3: Board & Membership Services ✅
- `require_board_access()`: returns 404 (not 403) for non-members
- `create_board()`: creates board with 3 default columns + owner membership
- `invite_member()`: owner-only with 409 E_409_ALREADY_MEMBER for duplicates
- `require_board_ownership()`: owner-only checks for rename/delete operations

### Task 4: Column & Label Services ✅
- Column creation with duplicate title detection → 409 E_409_DUPLICATE_TITLE
- Last column cannot be deleted → 409 E_409_LAST_COLUMN
- Label creation with 7-char hex color validation → 400 E_400 for bad color
- Duplicate label name (case-insensitive) → 409 E_409_DUPLICATE_LABEL
- `rebase_columns()`: resets positions to 1.0, 2.0, 3.0, …

### Task 5: Auth Services ✅
- `hash_password()` / `verify_password()`: bcrypt cost 12
- `issue_access_token()`: HS256 JWT with 15-min TTL
- `decode_access_token()`: raises `InvalidTokenError` on expired/invalid
- Refresh token: SHA-256 hex stored, single-use, rotate on every refresh
- Reuse detection: presenting already-rotated token revokes ALL user tokens
  (superseded 2026-12-29 by the Phase 1A classified rejection policy —
  see Key Decisions)
- Rate limiter: 5 attempts per 60s window

### Task 6: Auth + Board API Routes ✅
- Auth routes, by auth class (verified against `backend/app/api/auth.py`):
  - Public: `POST /auth/register`, `POST /auth/login` (login is
    rate-limited, 5/60s per IP).
  - Refresh-token operations (no Bearer required): `POST /auth/refresh`
    and `POST /auth/logout` authenticate via the single-use refresh token
    submitted in the request body (SHA-256 digest lookup; unknown token →
    401 E_401).
  - Bearer-protected: `GET /api/v1/me` (served by the unprefixed `me_router`
    included under `/api/v1`, so the path is not `/api/v1/auth/me`;
    missing/invalid access token → 401 E_401).
- Board routes: list, create, get, update, delete, invite/remove members
- Column routes: list, create, update, delete per board
- Label routes: list, create, update, delete per board
- Rate limiting on login endpoints
- Stranger access returns 404 (hides board existence)
- Refresh token rotation and reuse detection

## Test Results

### Current verified baseline (2026-12-31, commit `d4f422c`)
- **Full backend suite (verified run, 2026-12-31): 217 passed,
  0 failed, EXIT=0** — 101 at the `aa69719` baseline plus 116 new
  configuration-validation tests in test_config_validation.py.
  1 pre-existing `StarletteDeprecationWarning` (third-party
  fastapi/testclient import).
- **Previous baseline (2026-12-31, commit `aa69719`): 101 passed,
  0 failed, EXIT=0** — preserved below with its per-file counts.
- **Targeted 4-file regression run (2026-12-30): 63 passed, EXIT=0**
  (test_validation_errors.py, test_auth_service.py, test_auth_routes.py,
  test_passwords.py).
- Ruff: `All checks passed!`, zero violations, EXIT=0 (B008 preserved via
  `extend-immutable-calls = ["fastapi.Depends"]` in `backend/pyproject.toml`).
  `git diff --check`: EXIT=0.

### Per-file test counts (collected 2026-12-30; total = 101)
- test_auth_routes.py: 10
- test_auth_service.py: 25
- test_board_routes.py: 5
- test_boards_service.py: 17
- test_health.py: 3
- test_models.py: 4
- test_passwords.py: 11
- test_positions.py: 9
- test_validation_errors.py: 17

### Phase 1C addition (commit `d4f422c`)
- test_config_validation.py: 116 (raises the suite total from 101 to 217)

### Historical baselines (preserved)
- **Phase 1A (2026-12-29): 73 passed** full suite. Per-file counts at
  that time: test_auth_service.py 17, test_passwords.py 8, no
  test_validation_errors.py. The 73-test baseline is retained for
  audit traceability.
- Phase 1A regression coverage at that time: rollback + concurrency +
  stale-session + 5 new rejection-classification tests in
  test_auth_service.py (one with an SQLite write-lock probe), and 2
  rejection-policy tests in test_auth_routes.py — all still present in
  the current suite.

## Pending development sequence
- **Master backend audit:**
  - Phase 1A — Refresh-token rejection policy: **COMPLETE**.
  - Phase 1B — Safe validation errors and bcrypt
    password security: **COMPLETE**.
  - Phase 1C — SECRET_KEY/JWT configuration validation: **COMPLETE**
    (commit `d4f422c`).
  - Phase 1D — Registration concurrency and email
    normalization: **PENDING**.
  - Phase 1E — Rate-limiter hardening: **PENDING**.
- Remaining known limitation (documented in `d4f422c`): the production
  `SECRET_KEY` check enforces minimum length, structure and a placeholder
  denylist, but length alone does not guarantee cryptographic entropy;
  production keys must be generated with the documented
  `secrets.token_urlsafe(64)` command. A development-mode warning for
  weak or placeholder keys is deferred (out of Phase 1C scope).
- Begin Task 7 (Card REST routes) after Phases 1D and 1E complete.

## Future roadmap (implementation plan Tasks 7–12 and CI)
Defined in `docs/superpowers/plans/2026-12-28-sprintboard.md`; all pending:
- Task 7: Card CRUD, movement and filtering (REST routes).
- Task 8: Frontend scaffold, API client and auth pages (React + TypeScript).
- Task 9: Drag-and-drop Kanban interface (dnd-kit board UI).
- Task 10: Filters, labels and accessibility polish.
- Task 11: Playwright end-to-end testing.
- Task 12: Security review, index migration and deployment docs.
- GitHub Actions CI workflow and README status badges.

## Key Decisions
- `RefreshService.rotate`: conditional UPDATE + rowcount check replaces
  select-then-unconditional-update (fixes concurrent-double-rotation).
  `synchronize_session=False` avoids SQLite naive/aware datetime comparison
  in the ORM evaluator.
- Reuse detection: `token=None`, revokes all user tokens, no replacement
  is ever minted (no orphaned token rows on theft signal).
  **(Superseded 2026-12-29, Phase 1A: blanket revocation on any failed
  rotation is gone. Classification: unknown / ownership-mismatched /
  expired-unrevoked → rejected with no session revocation and no
  replacement; replay of a previously-revoked token → revokes ALL refresh
  sessions of the verified owner, no replacement. No replacement credentials
  are ever minted for a rejected token. See architecture.md ADR-005
  (revised).)**
