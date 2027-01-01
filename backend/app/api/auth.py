"""Auth routes: register / login / refresh / logout + /me (Task 6).

Login is rate-limited per client IP via a module-level limiter (ADR-004,
dev-grade single-worker). The limiter lives at module scope so tests can
monkeypatch it (e.g. to limit=2) without touching the app factory.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import app_settings, current_user
from app.api.errors import ApiError, ErrorCodes
from app.config import Settings
from app.db import get_db
from app.models import RefreshToken, User
from app.schemas.auth import LoginIn, RefreshIn, RegisterIn, TokenPairOut, UserOut
from app.security import jwt_tokens
from app.services import auth as auth_svc
from app.services import rate_limit

router = APIRouter(prefix="/auth", tags=["auth"])

# Process-wide login limiter; tests monkeypatch this to a tighter limit.
_limiter = rate_limit.get_rate_limiter(Settings(RATE_LIMIT=5, RATE_WINDOW=60, _env_file=None))


def _client_ip(request: Request) -> str:
    """Direct peer address only.

    Honoring a client-supplied forwarding header here would let an attacker
    rotate identity keys and bypass the limiter, so it is deliberately not
    consulted. When the server has no peer (e.g. in-memory ASGI) fall back
    to a shared bucket.
    """
    return request.client.host if request.client else "unknown"


@router.post("/register", response_model=UserOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)) -> User:
    return auth_svc.register(db, body.email, body.name, body.password)


@router.post("/login", response_model=TokenPairOut)
def login(
    body: LoginIn,
    request: Request,
    settings: Settings = Depends(app_settings),
    db: Session = Depends(get_db),
) -> TokenPairOut:
    admission = _limiter.admit(_client_ip(request))
    if not admission.allowed:
        raise ApiError(
            429,
            ErrorCodes.E_429,
            "too many login attempts; slow down",
            headers={"Retry-After": str(admission.retry_after)},
        )

    user = auth_svc.verify_credentials(db, body.email, body.password)
    pair = auth_svc.RefreshService.issue(db, settings, user)
    return TokenPairOut(
        access_token=jwt_tokens.issue_access_token(settings, user.id, user.email),
        refresh_token=pair.token,
    )


def _resolve_user(db: Session, refresh_token: str) -> User:
    """User owning a refresh token, by SHA-256 digest; 401 E_401 if unknown.

    Only the digest is ever compared against the DB — the raw token is
    never persisted or logged (Global Constraint).
    """
    row = db.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == auth_svc.hash_refresh_token(refresh_token)
        )
    )
    if row is None:
        raise ApiError(401, ErrorCodes.E_401, "unknown refresh token")
    user = db.get(User, row.user_id)
    if user is None:
        raise ApiError(401, ErrorCodes.E_401, "user no longer exists")
    return user


@router.post("/refresh", response_model=TokenPairOut)
def refresh(
    body: RefreshIn,
    settings: Settings = Depends(app_settings),
    db: Session = Depends(get_db),
) -> TokenPairOut:
    user = _resolve_user(db, body.refresh_token)
    pair = auth_svc.perform_refresh(db, settings, user, body.refresh_token)
    return TokenPairOut(
        access_token=jwt_tokens.issue_access_token(settings, user.id, user.email),
        refresh_token=pair.token,
    )


@router.post("/logout")
def logout(body: RefreshIn, db: Session = Depends(get_db)) -> dict:
    user = _resolve_user(db, body.refresh_token)
    auth_svc.RefreshService.revoke(db, user, body.refresh_token)
    return {"detail": "ok"}


def me(user: User = Depends(current_user)) -> User:
    """GET /api/v1/me — current user's profile (architecture API table)."""
    return user


# /me lives at /api/v1/me, not /api/v1/auth/me — hence a separate,
# un-prefixed router that main.py includes alongside ``router``.
me_router = APIRouter(tags=["auth"])
me_router.add_api_route("/me", me, methods=["GET"], response_model=UserOut)
