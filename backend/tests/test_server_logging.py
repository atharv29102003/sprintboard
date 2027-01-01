"""Server-level logging regression tests for Phase 1D remediation.

Verifies that Uvicorn server logs do not leak sensitive exception
contents (bind parameters, tracebacks, secrets) when an unhandled
exception is raised and caught by FastAPI's generic handler.
"""
from __future__ import annotations

import asyncio
import logging
import socket
from contextlib import contextmanager
from io import StringIO

import httpx
import uvicorn

from app.config import Settings
from app.main import create_app


@contextmanager
def capture_loggers():
    """Capture sprintboard and uvicorn.error logger output, restoring state on exit."""
    sprintboard_logger = logging.getLogger("sprintboard")
    uvicorn_logger = logging.getLogger("uvicorn.error")

    # Snapshot original state
    sprintboard_snapshot = {
        "handlers": sprintboard_logger.handlers[:],
        "filters": sprintboard_logger.filters[:],
        "level": sprintboard_logger.level,
        "propagate": sprintboard_logger.propagate,
    }
    uvicorn_snapshot = {
        "handlers": uvicorn_logger.handlers[:],
        "filters": uvicorn_logger.filters[:],
        "level": uvicorn_logger.level,
        "propagate": uvicorn_logger.propagate,
    }

    # Configure capture
    sprintboard_stream = StringIO()
    sprintboard_handler = logging.StreamHandler(sprintboard_stream)
    sprintboard_handler.setFormatter(
        logging.Formatter("%(levelname)s %(message)s")
    )
    sprintboard_logger.handlers = [sprintboard_handler]
    sprintboard_logger.setLevel(logging.ERROR)
    sprintboard_logger.propagate = False

    uvicorn_stream = StringIO()
    uvicorn_handler = logging.StreamHandler(uvicorn_stream)
    uvicorn_handler.setFormatter(
        logging.Formatter("%(levelname)s %(message)s")
    )
    uvicorn_logger.handlers = [uvicorn_handler]
    uvicorn_logger.setLevel(logging.ERROR)
    uvicorn_logger.propagate = False

    try:
        yield sprintboard_stream, uvicorn_stream
    finally:
        # Restore original state using setLevel()
        sprintboard_logger.handlers = sprintboard_snapshot["handlers"]
        sprintboard_logger.filters = sprintboard_snapshot["filters"]
        sprintboard_logger.setLevel(sprintboard_snapshot["level"])
        sprintboard_logger.propagate = sprintboard_snapshot["propagate"]

        uvicorn_logger.handlers = uvicorn_snapshot["handlers"]
        uvicorn_logger.filters = uvicorn_snapshot["filters"]
        uvicorn_logger.setLevel(uvicorn_snapshot["level"])
        uvicorn_logger.propagate = uvicorn_snapshot["propagate"]


async def run_probe(app) -> tuple[httpx.Response, str, str]:
    """Run the Uvicorn server probe and return captured logs and response."""
    # Capture logs
    with capture_loggers() as (sprintboard_stream, uvicorn_stream):
        # Bind ephemeral port
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

            config = uvicorn.Config(
                app,
                log_config=None,
                access_log=False,
                lifespan="off",
            )
            server = uvicorn.Server(config)
            task = asyncio.create_task(server.serve(sockets=[sock]))

            try:
                # Wait for server readiness
                for _ in range(500):
                    if server.started:
                        break
                    if task.done():
                        await task
                        raise RuntimeError("Server exited early")
                    await asyncio.sleep(0.01)

                assert server.started, "Server startup timed out"

                # Make request
                async with httpx.AsyncClient(trust_env=False) as client:
                    response = await client.get(
                        f"http://127.0.0.1:{port}/_probe",
                        timeout=5,
                    )

            finally:
                # Bounded server shutdown in finally
                server.should_exit = True
                if not task.done():
                    try:
                        await asyncio.wait_for(task, timeout=2.0)
                    except (TimeoutError, asyncio.CancelledError):
                        pass

                # Await cancelled tasks
                if not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

        # Get logs
        sprintboard_output = sprintboard_stream.getvalue()
        uvicorn_output = uvicorn_stream.getvalue()

    return response, sprintboard_output, uvicorn_output


def test_uvicorn_server_logs_do_not_leak_secrets():
    """Uvicorn server logs must not contain sensitive exception contents."""
    marker = "SYNTHETIC_SECRET_PROBE_98271"
    settings = Settings(
        DATABASE_URL="sqlite:///:memory:",
        ENV="test",
        SECRET_KEY="synthetic-test-key-do-not-use",
        ACCESS_TOKEN_TTL=900,
        REFRESH_TOKEN_TTL=604800,
        _env_file=None,
    )

    with capture_loggers() as (_sprintboard_stream, _uvicorn_stream):
        app = create_app(settings)

        @app.get("/_probe")
        async def probe():
            raise RuntimeError(marker)

        # In server regression tests, keep capture_loggers() active
        # throughout create_app(), registration and run_probe.
        response, sprintboard_logs, uvicorn_logs = asyncio.run(run_probe(app))

        # Response verification
        assert response.status_code == 500
        assert response.json() == {
            "detail": "internal server error",
            "code": "E_500",
        }
        assert marker not in response.text

        # Sprintboard logs (application-level)
        assert "ERROR" in sprintboard_logs
        assert "RuntimeError" in sprintboard_logs
        assert marker not in sprintboard_logs
        assert "Traceback" not in sprintboard_logs

        # Uvicorn logs (server-level) - EXPECTED TO FAIL PRE-FIX
        assert "ERROR" in uvicorn_logs
        assert "RuntimeError" in uvicorn_logs
        assert marker not in uvicorn_logs
        assert "Traceback" not in uvicorn_logs


def test_uvicorn_logs_preserve_ordinary_errors():
    """Ordinary (non-exception) ERROR logs should remain visible."""
    settings = Settings(
        DATABASE_URL="sqlite:///:memory:",
        ENV="test",
        SECRET_KEY="synthetic-test-key-do-not-use",
        ACCESS_TOKEN_TTL=900,
        REFRESH_TOKEN_TTL=604800,
        _env_file=None,
    )

    with capture_loggers():
        app = create_app(settings)

        @app.get("/_probe")
        async def probe():
            logging.getLogger("sprintboard").error("ordinary sprintboard message")
            logging.getLogger("uvicorn.error").error("ordinary uvicorn message")
            raise RuntimeError("trigger")

        _, sprintboard_logs, uvicorn_logs = asyncio.run(run_probe(app))

        assert "ordinary sprintboard message" in sprintboard_logs
        assert "ordinary uvicorn message" in uvicorn_logs
        assert "ERROR" in sprintboard_logs
        assert "ERROR" in uvicorn_logs


def test_uvicorn_logs_handle_multiple_exceptions():
    """Multiple exceptions in same request must all be sanitized."""
    settings = Settings(
        DATABASE_URL="sqlite:///:memory:",
        ENV="test",
        SECRET_KEY="synthetic-test-key-do-not-use",
        ACCESS_TOKEN_TTL=900,
        REFRESH_TOKEN_TTL=604800,
        _env_file=None,
    )

    with capture_loggers() as (_sprintboard_stream, _uvicorn_stream):
        app = create_app(settings)

        marker1 = "SECRET_1"
        marker2 = "SECRET_2"

        @app.get("/_probe")
        async def multi():
            try:
                raise ValueError(f"inner {marker1}")
            except ValueError as inner:
                raise RuntimeError(f"outer {marker2}") from inner

        response, sprintboard_logs, uvicorn_logs = asyncio.run(run_probe(app))

        assert response.status_code == 500
        assert response.json() == {
            "detail": "internal server error",
            "code": "E_500",
        }

        # Require ERROR and RuntimeError in both chained-exception logs
        assert "ERROR" in sprintboard_logs
        assert "RuntimeError" in sprintboard_logs
        assert "ERROR" in uvicorn_logs
        assert "RuntimeError" in uvicorn_logs

        assert marker1 not in sprintboard_logs
        assert marker2 not in sprintboard_logs
        assert "Traceback" not in sprintboard_logs

        # EXPECTED TO FAIL PRE-FIX (leakage)
        assert marker1 not in uvicorn_logs
        assert marker2 not in uvicorn_logs
        assert "Traceback" not in uvicorn_logs


def test_uvicorn_logs_filter_idempotence():
    """The filter must be idempotent: applying it twice yields the same result."""
    settings = Settings(
        DATABASE_URL="sqlite:///:memory:",
        ENV="test",
        SECRET_KEY="synthetic-test-key-do-not-use",
        ACCESS_TOKEN_TTL=900,
        REFRESH_TOKEN_TTL=604800,
        _env_file=None,
    )

    with capture_loggers():
        # Call create_app twice
        _ = create_app(settings)
        _ = create_app(settings)

        uv_logger = logging.getLogger("uvicorn.error")
        # Count remediation filters by name (idempotence)
        remediation_filters = [
            f for f in uv_logger.filters
            if type(f).__name__ == "SanitizeExceptionFilter"
        ]
        # After implementation, this should be exactly 1
        assert len(remediation_filters) == 1
