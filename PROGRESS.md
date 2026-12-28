# SprintBoard — Progress Tracker (2026-12-28)

## Current development status
- Task 4 (column + label services) ✅ completed and pushed to GitHub
- Task 5 (auth services) ✅ implemented + tested (46/46 full suite); ready to commit/push
- Tasks 6–12 pending

## Completed tasks
| Task | Description | Tests | Git commit |
|---|---|---|---|
| T1 | Backend scaffold, app factory, health check, unified error codes | 8/8 (test_health.py + test_models.py) | `28cb799` |
| T2 | Data model, Alembic initial migration, fractional position math (`midpoint`/`rebase`/`POSITION_EPSILON`) | 16/16 (test_positions.py + test_models.py) | `2bd5f19` |
| T3 | Board & membership services with permission matrix (`require_board_access`, `create_board`, `invite_member`, `remove_member`) | 9/9 (test_boards_service.py) | `1d82b1d` |
| T4 | Column & label services (`create_column`, `rebase_columns`, `create_label`, duplicate validation) | 21/21 (test_boards_service.py) | `9fa1321` |
| T5 | Auth services: bcrypt password hashing (cost 12), HS256 JWT access tokens (15 min), SHA-256-hashed single-use rotating refresh tokens with reuse detection, per-IP login rate limiter (5/60s), auth schemas | 17/17 (test_passwords.py + test_auth_service.py); full suite 46/46 | (this commit) |

## Pending tasks
| Task | Description |
|---|---|
| T6 | REST routes: auth (register/login/refresh), boards, columns, labels, cards |
| T7 | Cards (CRUD, move between columns, filter/filter-by-label) |
| T8 | Frontend scaffold + API client + auth pages (npm install — backend-only first per user) |
| T9 | dnd-kit board UI (drag columns/cards) |
| T10 | Filters/labels/a11y |
| T11 | Playwright e2e suite |
| T12 | Security review + index migration (0002) + deployment docs |

Cross-cutting: GitHub Actions CI workflow + README badges (user requirement); SQLite/Postgres
compatibility; OpenAPI/Swagger docs already available at `/api/v1/docs`.

## Test results (full suite)
`pytest tests/` → 46 passed (0 failed) after T5 implementation.
New in T5: 8 password/JWT tests (test_passwords.py), 9 auth-service tests
(test_auth_service.py).

## Known issues
- `ruff` is referenced in backend/CLAUDE.md but not installed in the venv and not in
  requirements.txt — lint skipped for T5; resolve in T12 (add `ruff` to dev requirements).
- `email-validator` installed into the venv (required by pydantic `EmailStr` in
  `schemas/board.py` and `schemas/auth.py`); pinned in `requirements.txt`.

## Security review notes (T5)
- bcrypt cost 12, direct `bcrypt` library (passlib avoided — breaks on Python 3.15).
- Refresh tokens: 256-bit `secrets.token_hex(32)`, stored SHA-256-hashed only; single-use;
  reuse/missing/expired token revokes ALL of the user's tokens and flags `reuse_detected=True`.
- `verify_credentials` returns the same 401 for unknown email and wrong password (no enumeration).
- Naive-vs-aware `expires_at` handled in `RefreshService.rotate` (SQLite returns naive UTC).

## Latest git commit
`9fa1321` — feat(columns-labels): column and label services with position math and duplicate checks

## Next action
Commit T5 (auth services + security primitives + schemas + tests + requirements) and push;
then begin Task 6 (REST routes).
