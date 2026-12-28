# Changelog

All notable changes to this project. The format is based on
[Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Added
- React + TypeScript frontend with dnd-kit drag-and-drop (planned)
- REST routes for auth, boards, columns, labels and cards (planned)
- Auth services: bcrypt password hashing, HS256 JWT access tokens,
  rotating single-use refresh tokens, per-IP login rate limiting (planned)
- Column and label services (planned)
- Playwright end-to-end suite (planned)

### In development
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

## [0.0.1] — 2026-12-28

### Added
- Project scaffold: FastAPI + SQLAlchemy + Alembic backend, pydantic-settings
  configuration, per-test SQLite isolation, and a 12-task TDD plan.
- Initial git repository (local).
