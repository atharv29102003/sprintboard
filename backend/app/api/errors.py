"""Central error-code registry and helpers.

Every non-2xx response from the API has the shape::

    {"detail": "<human message>", "code": "E_<STATUS>" | "E_4xx_<N>"}

Codes are stable and semantic so the client can branch on them instead of
parsing strings (Global Constraint in the plan).
"""
from __future__ import annotations

from enum import Enum
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class ErrorCodes(str, Enum):
    """Stable machine-readable codes.

    Naming convention: ``E_<http_status>`` for generic cases and
    ``E_<http_status>_<NN>`` where a single status carries several
    distinct client-side branches (e.g. 409 with different causes).
    """

    # 400 — bad request
    E_400 = "E_400"
    # 401 — unauthenticated / expired / invalid credentials
    E_401 = "E_401"
    # 403 — authenticated but not allowed
    E_403 = "E_403"
    # 404 — not found (also used to hide resource existence, see ADR)
    E_404 = "E_404"
    # 409 — conflict (duplicate email, duplicate label, already a member, ...)
    E_409 = "E_409"
    # 422 — validation
    E_422 = "E_422"
    # 429 — rate limited
    E_429 = "E_429"
    # 500 — unexpected
    E_500 = "E_500"

    # 409 sub-codes for client-side branching
    E_409_EMAIL_TAKEN = "E_409_EMAIL_TAKEN"
    E_409_ALREADY_MEMBER = "E_409_ALREADY_MEMBER"
    E_409_DUPLICATE_TITLE = "E_409_DUPLICATE_TITLE"
    E_409_LAST_COLUMN = "E_409_LAST_COLUMN"
    E_409_DUPLICATE_LABEL = "E_409_DUPLICATE_LABEL"


# Map status code -> default code when the caller doesn't pick a sub-code.
_STATUS_TO_CODE = {
    status.HTTP_400_BAD_REQUEST: ErrorCodes.E_400,
    status.HTTP_401_UNAUTHORIZED: ErrorCodes.E_401,
    status.HTTP_403_FORBIDDEN: ErrorCodes.E_403,
    status.HTTP_404_NOT_FOUND: ErrorCodes.E_404,
    status.HTTP_409_CONFLICT: ErrorCodes.E_409,
    status.HTTP_422_UNPROCESSABLE_CONTENT: ErrorCodes.E_422,
    status.HTTP_429_TOO_MANY_REQUESTS: ErrorCodes.E_429,
    status.HTTP_500_INTERNAL_SERVER_ERROR: ErrorCodes.E_500,
}


class ApiError(Exception):
    """Raise inside services; converted to the standard JSON error body.

    Use sub-codes where the same HTTP status carries distinct causes:
    ``ApiError(409, ErrorCodes.E_409_ALREADY_MEMBER, "already a member")``.
    """

    def __init__(
        self,
        status_code: int,
        code: str | ErrorCodes,
        message: str,
        extra: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code.value if isinstance(code, ErrorCodes) else code
        self.message = message
        self.extra = extra or {}
        self.headers = headers

    @property
    def status(self) -> int:
        return self.status_code

    def to_response(self) -> JSONResponse:
        body: dict[str, Any] = {"detail": self.message, "code": self.code}
        body.update(self.extra)
        return JSONResponse(status_code=self.status_code, content=body, headers=self.headers)


def api_error(status_code: int, code: str | ErrorCodes, message: str, extra: dict[str, Any] | None = None) -> JSONResponse:
    """Build a standard-shaped error response without raising."""
    return ApiError(status_code, code, message, extra).to_response()


def _code_for_status(status_code: int, http_exc: StarletteHTTPException | None = None) -> str:
    # If the route raised with a custom code in the detail, keep it.
    if http_exc is not None:
        detail = http_exc.detail
        if isinstance(detail, dict) and "code" in detail:
            code = detail["code"]
            return code.value if isinstance(code, ErrorCodes) else str(code)
    return _STATUS_TO_CODE.get(status_code, ErrorCodes.E_500).value


# Recognized request-body field names in this API's schemas. The
# sanitizer only ever echoes a name from this registry; anything else
# (client-invented keys, list indices, nested paths) maps to the
# generic "body" so no arbitrary string reaches the wire.
_VALIDATION_FIELDS = frozenset(
    {
        "email",
        "name",
        "password",
        "refresh_token",
        "title",
        "description",
        "position",
        "color",
    }
)


def _safe_validation_field(loc: object) -> str:
    """Last registry-known field segment of a pydantic ``loc`` tuple."""
    if isinstance(loc, (list, tuple)):
        for part in reversed(loc):
            if isinstance(part, str) and part in _VALIDATION_FIELDS:
                return part
    return "body"


def _safe_validation_message(entry: dict[str, Any]) -> str:
    """One controlled, JSON-safe feedback string for a pydantic error entry.

    Only the error ``type`` drives the wording and a registry-checked field
    name from ``loc``; the raw ``msg``, the submitted ``input``, and any
    exception object carried in ``ctx`` are never forwarded.
    """
    etype = entry.get("type")
    ctx = entry.get("ctx")
    ctx = ctx if isinstance(ctx, dict) else {}
    field = _safe_validation_field(entry.get("loc"))
    if etype == "missing":
        return f"{field} is required"
    if etype == "json_invalid":
        return "request body must be valid JSON"
    if etype == "string_type":
        return f"{field} must be a string"
    if etype in ("string_too_short", "string_too_long"):
        key = "min_length" if etype == "string_too_short" else "max_length"
        bound = ctx.get(key)
        bound = bound if isinstance(bound, int) and not isinstance(bound, bool) else None
        kind = "minimum" if etype == "string_too_short" else "maximum"
        word = "short" if etype == "string_too_short" else "long"
        suffix = f" ({kind} {bound} characters)" if bound is not None else ""
        return f"{field} is too {word}{suffix}"
    # value_error (including custom validators like the 72-byte password
    # ceiling) and any unrecognized type: safe generic feedback.
    return f"{field} is invalid"


def _safe_validation_errors(exc: RequestValidationError) -> list[str]:
    """Field-level 422 feedback as a list of controlled strings."""
    return [_safe_validation_message(entry) for entry in exc.errors()]


def _register_exception_handlers(app: FastAPI) -> None:
    """Unify every error path onto the {detail, code} shape."""

    @app.exception_handler(ApiError)
    async def _api_error_handler(_req: Request, exc: ApiError) -> JSONResponse:
        return exc.to_response()

    @app.exception_handler(StarletteHTTPException)
    async def _http_exc_handler(req: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _code_for_status(exc.status_code, exc)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail or "error", "code": code},
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_req: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": "validation failed",
                "code": ErrorCodes.E_422.value,
                "errors": _safe_validation_errors(exc),
            },
        )

    @app.exception_handler(Exception)
    async def _unhandled_handler(_req: Request, exc: Exception) -> JSONResponse:
        # Last-resort: log only the exception type name without sensitive text.
        import logging

        logging.getLogger("sprintboard").error(
            "unhandled server error: %s",
            type(exc).__name__,
            exc_info=False,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "internal server error", "code": ErrorCodes.E_500.value},
        )


__all__ = [
    "ApiError",
    "ErrorCodes",
    "_register_exception_handlers",
    "api_error",
]
