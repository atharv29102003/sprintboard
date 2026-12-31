# Changelog

All notable changes to this project. The format is based on
[Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Added
- Board and membership services with an owner permission matrix:
  create board (onboards three default columns + owner membership),
  invite/remove members, update and delete board.
- Unified error layer: `{detail, code}` responses with stable
  machine-readable codes (`E_404`, `E_403`, `E_409_ALREADY_MEMBER`, …).
- SQLAlchemy 2.0 data model (users, boards, board_members, columns,
  cards, labels, card_labels, refresh_tokens) and Alembic initial
  migration, verified against a scratch SQLite database.
- Fractional position math: `midpoint`, `needs_rebase`, `rebase`
  with a 1e-9 epsilon guard.
- FastAPI app factory with production startup guard (refuses to boot
  without `SECRET_KEY`), a `/api/v1/health` endpoint, and OpenAPI docs.
- Auth services: bcrypt password hashing (cost 12), HS256 JWT access tokens
  (15 min TTL), SHA-256-hashed single-use rotating refresh tokens with
  reuse detection (revoke-all on theft signal), per-IP sliding-window login
  rate limiter (5/60s), and pydantic auth schemas.
- Column and label services: create/rebase/update/delete with fractional
  positions, 7-char hex label color validation, and duplicate-name checks
  (409 machine-readable codes).
- Auth + board/label/column API routes: register, login, refresh, logout,
  /me, board CRUD, membership invite/remove, column and label CRUD.
  Refresh-token rotation is a conditional SQL UPDATE (hash + user +
  revoked + expiry) that matches at most one row, so two simultaneous
  requests with the same token cannot both complete a rotation: at most
  one rotation can successfully commit (regression-tested). Non-members
  get 404 E_404 (board existence stays hidden).
- Refresh-token rejection policy (revised 2026-12-29, supersedes the
  blanket "revoke-all on any failed rotation" behavior): a failed
  rotation is classified from the persisted token row —
  - previously **revoked** replay → the verified owner's sessions are
    all revoked and no replacement is minted (theft signal, 401 E_401);
  - **unknown** digest, **ownership mismatch**, or **expired-unrevoked**
    → rejected with **no** session revocation and no replacement
    (401 E_401); the rejection path rolls back its transaction so no
    write lock is held and independent sessions are unblocked.
  Pinned by 7 regression tests (5 service-level, 2 route-level).
- Phase 1B backend audit remediation (2026-12-30):
  - **Safe 422 validation errors:** `RequestValidationError` responses now
    carry a machine-readable `errors` list of controlled per-field strings
    (recognized-field allowlist with a generic fallback; length bounds only
    when validated). Raw submitted values, request bodies, `ctx` /
    exception objects, and secrets are never forwarded into the
    sanitized 422 response bodies — no passwords, refresh tokens,
    `Authorization` headers, or malformed-JSON payloads are echoed in
    them. Custom-validator `ValueError`s stay 422 E_422 (no 500
    escalation); no global Pydantic handler added.
  - **72-byte password ceiling:** shared `ensure_password_within_limit`
    helper enforces the 72-byte UTF-8 bcrypt maximum at every layer —
    schemas (`RegisterIn`, `LoginIn`; minimums preserved), services
    (registration + credential lookup, guarded before any user lookup or
    bcrypt call → 422 E_422), and `hash_password` / `verify_password`
    (explicit `ValueError` / `False`, no silent truncation). Bcrypt cost
    12 unchanged; valid 72-byte passwords (ASCII and multi-byte)
    register and authenticate normally.
  - Covered by 28 regression tests (17 validation-error,
    8 authentication-service and 3 password tests).
    Log-capture assertions verify that synthetic sensitive
    markers are absent from captured log messages within
    tested scenarios. Full backend suite passed all
    101 tests. Ruff and git diff --check passed.
- Phase 1C configuration hardening (2026-12-31, commit `d4f422c`):
  - **Production `SECRET_KEY` startup validation:** the app factory now
    refuses to start in production mode when the key is unset, empty,
    whitespace-padded, a known placeholder (case-insensitive denylist
    including the shipped `backend/.env.example` value), a single repeated
    character, or shorter than 32 UTF-8 bytes. Error messages name the
    offending field but never echo the submitted value, and reference key
    generation via `backend/.env.example` only (the stale
    `docs/SECURITY.md` reference is removed). Minimum length does not
    guarantee cryptographic entropy: production keys must be generated
    with the documented `secrets.token_urlsafe(64)` command. The signing
    key is never transformed (whitespace-padded keys are rejected, not
    stripped).
  - **ENV classification hardening:** recognized environment names
    (`development`, `test`, `prod`, `production`) are classified
    case-insensitively with surrounding whitespace ignored;
    unrecognized values (configuration typos) are rejected at startup in
    every mode, so a typo cannot silently disable the production
    protections.
  - **Positive TTLs in production:** `ACCESS_TOKEN_TTL` and
    `REFRESH_TOKEN_TTL` must each be > 0; the 900/604800 defaults are
    preserved and no upper bounds are introduced.
  - **Development/test compatibility preserved:** non-production modes
    skip the secret and TTL checks (including the existing negative-TTL
    test-environment case in `test_passwords.py`).
  - 116 regression tests in `tests/test_config_validation.py`
    (weak-key, ENV, and TTL rejection; valid-key acceptance without
    key transformation; secret-leakage and log-capture checks). Full
    backend suite: 217 passed (101 existing + 116 new). Ruff and
    `git diff --check` clean on the changed files.
  - Remaining limitation: the production check enforces minimum length,
    structure and a placeholder denylist, but not entropy — a
    development-mode warning for weak or placeholder keys is deferred.
- React + TypeScript frontend with dnd-kit drag-and-drop (planned)
- Card REST routes (planned, Task 7)
- Playwright end-to-end suite (planned)

## [0.0.1] — 2026-12-28

### Added
- Project scaffold: FastAPI + SQLAlchemy + Alembic backend, pydantic-settings
  configuration, per-test SQLite isolation, and a 12-task TDD plan.
- Initial git repository (local).
