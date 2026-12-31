"""Phase 1C regression tests: production SECRET_KEY / TTL startup validation.

Isolation notes:

- Every ``Settings`` is built with ``_env_file=None`` and explicit field
  values, so no real ``.env`` file or process environment can influence a
  result. The autouse fixture below additionally deletes the relevant
  variables from the process environment for each test (monkeypatch
  restores them afterwards).
- ``app.main`` performs one module-level ``create_app()`` at import time
  (driven by ``get_settings()``: process environment, or ``.env`` if present
  — which is not committed and does not exist in this checkout). That first
  call happens during pytest collection, before any fixture can intervene,
  so it is the one moment configuration is not controlled by these tests:
  with the new checks a mistyped ``ENV`` or a missing production key now
  fails collection early instead of silently, which is the desired
  hard-fail behaviour. No test references that instance; every assertion
  below builds an explicit ``Settings(_env_file=None, …)`` with all
  validated fields supplied, so results are hermetic.
- No database session or client fixture is used: only ``create_app`` and
  the JWT primitives are exercised.
- All secrets are synthetic test-only values; no real secret appears here.
- Rejection messages are checked to name the field but never echo the
  submitted key value, and captured logs are checked to contain no secret.
"""

from __future__ import annotations

import logging

import pytest

from app.config import Settings
from app.main import create_app
from app.security import jwt_tokens

# ---------------------------------------------------------------------------
# Synthetic test-only secrets (verified byte lengths; assert at import so a
# future edit to any constant fails collection loudly instead of silently).
# ---------------------------------------------------------------------------

VALID_KEY = "ph1c-synthetic-key-0123456789abcdef0123"
assert len(VALID_KEY.encode("utf-8")) == 39  # 39 bytes, non-repetitive

BOUNDARY_32 = "ab7fK2mQ9wZx4nP6vR3tL8sD1gH5jC0u"
assert len(BOUNDARY_32.encode("utf-8")) == 32  # 32-byte valid boundary
assert len(set(BOUNDARY_32)) == 32  # genuinely varied, no run of repeats

WHITESPACE_33_LEAD = " " + BOUNDARY_32
WHITESPACE_33_TRAIL = BOUNDARY_32 + " "
assert len(WHITESPACE_33_LEAD.encode("utf-8")) == 33
assert len(WHITESPACE_33_TRAIL.encode("utf-8")) == 33
# Both strip to BOUNDARY_32 (valid) — isolates the whitespace rule from the
# minimum-length and repetition rules.

MULTIBYTE_34 = "€" * 8 + "0123456789"  # 8 x 3 + 10 = 34 bytes, valid
MULTIBYTE_32 = "a" * 29 + "€"  # 29 x 1 + 3 = 32 bytes, valid multibyte boundary
MULTIBYTE_31 = "a" * 28 + "€"  # 28 x 1 + 3 = 31 bytes, invalid boundary
MULTIBYTE_30 = "€" * 10  # 30 bytes, too short
MULTIBYTE_REPEAT_33 = "€" * 11  # 33 bytes but a single repeated character
assert len(MULTIBYTE_34.encode("utf-8")) == 34
assert len(MULTIBYTE_32.encode("utf-8")) == 32
assert len(MULTIBYTE_31.encode("utf-8")) == 31
assert len(MULTIBYTE_30.encode("utf-8")) == 30
assert len(MULTIBYTE_REPEAT_33.encode("utf-8")) == 33

# Ordinary English words that a validation message could legitimately
# contain even when no secret is disclosed ("SECRET_KEY: must be...").
# These stay in BAD_KEYS_RAW (all are rejected by the denylist) but are
# excluded, case-insensitively, from the leakage-check list below.
_ORDINARY_WORDS = frozenset(
    {"secret", "secret-key", "dev-secret", "insecure", "short-key", "changeme", "change-me"}
)

# The complete weak-key rejection list (asserted by the rejection tests).
BAD_KEYS_RAW = [
    # whitespace-only
    "   ",
    "\t\n",
    # leading / trailing whitespace around an otherwise-valid 32-byte key
    WHITESPACE_33_LEAD,
    WHITESPACE_33_TRAIL,
    # known project placeholders (value shipped in backend/.env.example first)
    "change-me-in-production",
    "CHANGE-ME-IN-PRODUCTION",
    "Change-Me-In-Production",
    "change-me",
    "CHANGE-ME",
    "changeme",
    "secret",
    "secret-key",
    "dev-secret",
    "insecure",
    # publicly known test-fixture key
    "test-secret-key-do-not-use-in-prod",
    # below minimum length (31 UTF-8 bytes is the invalid boundary)
    "short-key",
    MULTIBYTE_30,  # 30 bytes
    MULTIBYTE_31,  # 31 bytes
    # obvious single-character repetition
    "a" * 32,
    "a" * 64,
    MULTIBYTE_REPEAT_33,  # 33 bytes, one repeated character
]

# Distinctive synthetic secrets used only for the secret-disclosure tests:
# finding one of these values in an error message or log record would be a
# genuine leak. Derived from BAD_KEYS_RAW with the ordinary-word denylist
# entries excluded case-insensitively (they may legitimately appear in a
# message such as "SECRET_KEY: must be...").
LEAKAGE_KEYS = [k for k in BAD_KEYS_RAW if k.lower() not in _ORDINARY_WORDS]
assert "change-me-in-production" in LEAKAGE_KEYS
assert "test-secret-key-do-not-use-in-prod" in LEAKAGE_KEYS

PROD_ALIASES = ["production", "prod", "PRODUCTION", "PROD", "PrOdUcTiOn", "pRoD"]

# Recognized *production* names with surrounding whitespace / mixed case:
# accepted, normalized (strip + lower) before classification.
PADDED_RECOGNIZED_ENVS = [
    " production",
    "production ",
    " prod ",
    "  PRODUCTION",
    "  PrOdUcTiOn  ",
    "  PROD  ",
]

# Recognized *non-production* names with surrounding whitespace / mixed
# case: accepted but never classified as production.
PADDED_NONPRODUCTION_ENVS = [" development", " test", " Test"]

# Unrecognized names: rejected at startup in every mode (empty,
# whitespace-only, typo, unknown, padded-but-unknown).
UNRECOGNIZED_ENVS = ["", "   ", "\t", "prodction", "staging", "live", "dev", " prodction "]


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep real dotenv files and process environment variables out."""
    for name in ("SECRET_KEY", "ENV", "ACCESS_TOKEN_TTL", "REFRESH_TOKEN_TTL", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)


def _settings(
    ENV: str = "production",
    *,
    key: str | None = None,
    access_ttl: int = 900,
    refresh_ttl: int = 604800,
) -> Settings:
    return Settings(
        _env_file=None,
        ENV=ENV,
        SECRET_KEY=key,
        ACCESS_TOKEN_TTL=access_ttl,
        REFRESH_TOKEN_TTL=refresh_ttl,
    )


# -- missing / empty secrets ---------------------------------------------------


def test_missing_secret_key_rejected_in_production() -> None:
    with pytest.raises(RuntimeError) as excinfo:
        create_app(_settings(ENV="production", key=None))
    assert "SECRET_KEY" in str(excinfo.value)


def test_empty_secret_key_rejected_in_production() -> None:
    with pytest.raises(RuntimeError) as excinfo:
        create_app(_settings(ENV="production", key=""))
    assert "SECRET_KEY" in str(excinfo.value)


# -- weak secret rejection -----------------------------------------------------


@pytest.mark.parametrize("key", BAD_KEYS_RAW)
def test_weak_secret_key_rejected_in_production(key: str) -> None:
    with pytest.raises(RuntimeError) as excinfo:
        create_app(_settings(ENV="production", key=key))
    assert "SECRET_KEY" in str(excinfo.value)


@pytest.mark.parametrize(
    "key",
    [
        BOUNDARY_32,  # 32-byte valid boundary
        VALID_KEY,  # 39 bytes
        VALID_KEY + "abcdef",  # 45 bytes
        MULTIBYTE_34,  # 34 UTF-8 bytes with multibyte characters
        MULTIBYTE_32,  # 32 UTF-8 bytes (multibyte boundary)
    ],
)
def test_valid_secret_key_accepted_in_production(key: str) -> None:
    app = create_app(_settings(key=key))
    # The signing key must reach the app unchanged: no strip/normalize.
    assert app.state.settings.SECRET_KEY == key


# -- environment classification -------------------------------------------------


@pytest.mark.parametrize("env", PROD_ALIASES + PADDED_RECOGNIZED_ENVS)
def test_production_alias_recognized(env: str) -> None:
    assert Settings(_env_file=None, ENV=env).is_production is True


@pytest.mark.parametrize("env", PROD_ALIASES + PADDED_RECOGNIZED_ENVS)
def test_production_alias_rejects_weak_key(env: str) -> None:
    with pytest.raises(RuntimeError):
        create_app(_settings(ENV=env, key="change-me"))


@pytest.mark.parametrize("env", ["development", "test"])
def test_non_production_env_not_classified_production(env: str) -> None:
    assert Settings(_env_file=None, ENV=env).is_production is False


@pytest.mark.parametrize("env", PADDED_NONPRODUCTION_ENVS)
def test_padded_non_production_env_not_classified_production(env: str) -> None:
    assert Settings(_env_file=None, ENV=env).is_production is False


@pytest.mark.parametrize("env", UNRECOGNIZED_ENVS)
def test_unrecognized_env_rejected_at_startup_in_every_mode(env: str) -> None:
    # A fully valid secret isolates the ENV rule: even with a good key an
    # unrecognized environment must refuse to start (typo protection).
    with pytest.raises(RuntimeError) as excinfo:
        create_app(_settings(ENV=env, key=VALID_KEY))
    assert "ENV" in str(excinfo.value)


# -- token TTL validation (production only) -------------------------------------


@pytest.mark.parametrize(
    ("access_ttl", "refresh_ttl", "field"),
    [
        (0, 604800, "ACCESS_TOKEN_TTL"),
        (-10, 604800, "ACCESS_TOKEN_TTL"),
        (900, 0, "REFRESH_TOKEN_TTL"),
        (900, -1, "REFRESH_TOKEN_TTL"),
    ],
)
def test_non_positive_ttl_rejected_in_production(
    access_ttl: int, refresh_ttl: int, field: str
) -> None:
    # An otherwise valid secret isolates the TTL rule independently.
    with pytest.raises(RuntimeError) as excinfo:
        create_app(_settings(key=VALID_KEY, access_ttl=access_ttl, refresh_ttl=refresh_ttl))
    assert field in str(excinfo.value)


@pytest.mark.parametrize(
    ("access_ttl", "refresh_ttl"),
    [
        (900, 604800),  # defaults
        (1, 1),  # small positive values: no upper bound
    ],
)
def test_positive_ttl_accepted_in_production(access_ttl: int, refresh_ttl: int) -> None:
    create_app(_settings(key=VALID_KEY, access_ttl=access_ttl, refresh_ttl=refresh_ttl))


def test_default_ttl_values_preserved() -> None:
    s = Settings(_env_file=None)
    assert s.ACCESS_TOKEN_TTL == 900
    assert s.REFRESH_TOKEN_TTL == 604800


# -- non-production compatibility ------------------------------------------------


@pytest.mark.parametrize(
    ("env", "key", "access_ttl"),
    [
        ("development", None, 900),
        ("test", None, 900),
        ("development", "short", 900),
        ("test", "short", 900),
        # Preserves the negative-TTL test environment used to verify that
        # expired JWTs are rejected (see test_passwords.py::test_expired_token_rejected).
        ("test", "0123456789abcdef0123456789abcdef", -10),
    ],
)
def test_non_production_environment_skips_validation(
    env: str, key: str | None, access_ttl: int
) -> None:
    create_app(_settings(ENV=env, key=key, access_ttl=access_ttl))


def test_expired_token_still_rejected_in_test_environment() -> None:
    settings = _settings(ENV="test", key="0123456789abcdef0123456789abcdef", access_ttl=-10)
    token = jwt_tokens.issue_access_token(settings, 1, "expired@ph1c.test")
    with pytest.raises(jwt_tokens.InvalidTokenError):
        jwt_tokens.decode_access_token(settings, token)


# -- secret-free error messages and logs ------------------------------------------


@pytest.mark.parametrize("key", LEAKAGE_KEYS)
def test_rejection_messages_never_echo_the_key(key: str) -> None:
    with pytest.raises(RuntimeError) as excinfo:
        create_app(_settings(ENV="production", key=key))
    assert key not in str(excinfo.value)


@pytest.mark.parametrize("key", [None, ""] + BAD_KEYS_RAW)
def test_rejection_messages_have_no_stale_doc_reference(key: str | None) -> None:
    with pytest.raises(RuntimeError) as excinfo:
        create_app(_settings(ENV="production", key=key))
    assert "docs/SECURITY.md" not in str(excinfo.value)


def test_rejection_logs_contain_no_secret(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG), pytest.raises(RuntimeError):
        create_app(_settings(ENV="production", key="change-me-in-production"))
    for record in caplog.records:
        assert "change-me-in-production" not in record.getMessage()


def test_accepted_key_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        create_app(_settings(ENV="production", key=VALID_KEY))
    for record in caplog.records:
        assert VALID_KEY not in record.getMessage()
