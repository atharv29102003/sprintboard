"""Shared FastAPI dependencies: app settings + Bearer-token auth resolution."""
from __future__ import annotations

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.api.errors import ApiError, ErrorCodes
from app.config import Settings
from app.db import get_db
from app.models import User
from app.security import jwt_tokens
from app.security.jwt_tokens import InvalidTokenError

bearer = HTTPBearer(auto_error=False)


def app_settings(request: Request) -> Settings:
    """The Settings instance the app was created with (create_app stores it
    on ``app.state``); env-based caching is bypassed so test apps work."""
    return request.app.state.settings


def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    settings: Settings = Depends(app_settings),
    db: Session = Depends(get_db),
) -> User:
    """Resolve the Bearer token to the owning user; 401 E_401 otherwise.

    Raises 401 for: missing token, bad/expired/tampered token, or a token
    whose user no longer exists.
    """
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(401, ErrorCodes.E_401, "missing bearer token")
    try:
        payload = jwt_tokens.decode_access_token(settings, credentials.credentials)
    except InvalidTokenError as exc:
        raise ApiError(401, ErrorCodes.E_401, f"invalid token: {exc}") from exc

    user = db.get(User, payload.user_id)
    if user is None:
        raise ApiError(401, ErrorCodes.E_401, "user no longer exists")
    return user
