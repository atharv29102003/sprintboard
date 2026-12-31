"""Auth service: register, credentials, rotating refresh tokens, rate limit (Task 5)."""
from __future__ import annotations

import hashlib
import threading
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.config import Settings
from app.models import RefreshToken, User
from app.schemas.auth import LoginIn, RegisterIn
from app.security import passwords
from app.services import auth
from app.services.auth import RefreshService, register, verify_credentials
from app.services.rate_limit import RateLimiter


@pytest.fixture()
def settings() -> Settings:
    return Settings(_env_file=None, SECRET_KEY="0123456789abcdef0123456789abcdef", ENV="test")


def test_register_creates_user(db, settings) -> None:
    user = register(db, "A@B.com", "Ann", "verysecret1")
    assert user.email == "a@b.com"  # lowercased
    assert user.password_hash.startswith("$2b$")


def test_register_duplicate_email_is_409(db) -> None:
    register(db, "x@y.com", "X", "verysecret1")
    with pytest.raises(ApiError) as ei:
        register(db, "x@y.com", "X2", "verysecret1")
    assert ei.value.status_code == 409


def test_verify_credentials_wrong_password_is_401(db) -> None:
    register(db, "u@v.com", "U", "verysecret1")
    with pytest.raises(auth.InvalidCredentials):
        verify_credentials(db, "u@v.com", "wrongpass99")


def test_verify_credentials_unknown_email_is_401(db) -> None:
    with pytest.raises(auth.InvalidCredentials):
        verify_credentials(db, "ghost@nowhere.com", "whatever")


def test_refresh_rotation_single_use(db, settings) -> None:
    user = register(db, "r@s.com", "R", "verysecret1")
    pair_a = RefreshService.issue(db, settings, user)

    pair_b = RefreshService.rotate(db, settings, user, pair_a.token)
    assert pair_b.reuse_detected is False
    assert pair_b.token != pair_a.token

    # Old token row is now revoked; two distinct rows exist.
    rows = db.query(RefreshToken).filter_by(user_id=user.id).all()
    assert len(rows) == 2
    assert len({r.token_hash for r in rows}) == 2
    assert any(r.revoked for r in rows)

    # Reusing already-rotated token A: theft signal.
    pair_c = RefreshService.rotate(db, settings, user, pair_a.token)
    assert pair_c.reuse_detected is True
    assert pair_c.token is None  # replier gets no replacement token
    rows = db.query(RefreshToken).filter_by(user_id=user.id).all()
    # Reuse revokes every session; no new row was minted.
    assert len(rows) == 2
    assert all(r.revoked for r in rows)


def test_refresh_unknown_token_is_reuse_detected(db, settings) -> None:
    user = register(db, "r2@s.com", "R2", "verysecret1")
    pair = RefreshService.rotate(db, settings, user, "not-a-real-token")
    assert pair.reuse_detected is True
    assert pair.token is None


def test_refresh_none_token_is_first_issue(db, settings) -> None:
    user = register(db, "r3@s.com", "R3", "verysecret1")
    pair = RefreshService.rotate(db, settings, user, None)
    assert pair.reuse_detected is False


def test_refresh_unknown_token_rejects_without_session_impact(db, settings) -> None:
    """Unknown token: rejected, no credentials issued, and the caller's
    existing legitimate sessions must remain intact (no mass revocation)."""
    user = register(db, "unk@t.com", "U", "verysecret1")
    pair = RefreshService.issue(db, settings, user)
    assert pair.token is not None

    # Write-lock probe: committed BEFORE the rotate so the table exists in
    # the isolated test database; dropped in ``finally`` regardless of how
    # the test ends.
    db.execute(text("CREATE TABLE _lock_probe (id INTEGER PRIMARY KEY)"))
    db.commit()
    try:
        res = RefreshService.rotate(db, settings, user, "not-a-real-token")
        assert res.reuse_detected is True
        assert res.token is None  # no replacement credential on reject

        # Regression: the rejection path must have released its
        # transaction. No commit/rollback/close of ``db`` between rejection
        # and this write — an independent session (separate connection on
        # the same test database) must be able to write immediately. If a
        # write lock were still held, this INSERT would block until the
        # SQLite busy timeout and raise OperationalError (not suppressed).
        with Session(bind=db.get_bind()) as s2:
            s2.execute(text("INSERT INTO _lock_probe (id) VALUES (1)"))
            s2.commit()
    finally:
        db.execute(text("DROP TABLE IF EXISTS _lock_probe"))
        db.commit()

    # The caller's legitimate session was NOT revoked: exact-hash check in
    # a fresh session, and it still rotates successfully.
    with Session(bind=db.get_bind()) as s:
        row = s.scalar(
            select(RefreshToken).where(
                RefreshToken.user_id == user.id,
                RefreshToken.token_hash == hashlib.sha256(pair.token.encode()).hexdigest(),
            )
        )
        assert row is not None
        assert row.revoked is False

    res2 = RefreshService.rotate(db, settings, user, pair.token)
    assert res2.reuse_detected is False
    assert res2.token is not None


def test_refresh_expired_token_rejects_without_theft(db, settings) -> None:
    """An expired (TTL-elapsed) token is rejected with no replacement and no
    mass revocation: expiration alone is not a theft signal. The user's
    other active session must remain usable."""
    user = register(db, "exp@t.com", "Exp", "verysecret1")
    pair_a = RefreshService.issue(db, settings, user)
    pair_b = RefreshService.issue(db, settings, user)
    assert pair_a.token is not None and pair_b.token is not None

    # Explicitly backdate pair_a's row in the isolated test database. An
    # aware-UTC assignment keeps the same datetime type the service writes;
    # the UPDATE is emitted server-side (no Python-side naive/aware compare).
    row_a = db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == hashlib.sha256(pair_a.token.encode()).hexdigest())
    )
    assert row_a is not None
    row_a.expires_at = datetime.now(UTC) - timedelta(hours=1)
    db.commit()

    res = RefreshService.rotate(db, settings, user, pair_a.token)
    assert res.reuse_detected is True
    assert res.token is None  # no replacement credential on expiry

    # pair_b's session is untouched: expiration did not trigger mass
    # revocation, so it still rotates successfully.
    res_b = RefreshService.rotate(db, settings, user, pair_b.token)
    assert res_b.reuse_detected is False
    assert res_b.token is not None

    # Active = unrevoked AND unexpired, decided server-side in a fresh session.
    with Session(bind=db.get_bind()) as s:
        active = s.scalars(
            select(RefreshToken).where(
                RefreshToken.user_id == user.id,
                RefreshToken.revoked.is_(False),
                RefreshToken.expires_at > datetime.now(UTC),
            )
        ).all()
        assert len(active) == 1
        assert active[0].token_hash == hashlib.sha256(res_b.token.encode()).hexdigest()


def test_refresh_mismatched_user_token_rejects_both_users(db, settings) -> None:
    """Ownership mismatch: B presenting A's valid token is rejected with no
    credentials and no revocation of either user's legitimate sessions."""
    user_a = register(db, "mA@t.com", "A", "verysecret1")
    user_b = register(db, "mB@t.com", "B", "verysecret1")
    pair_a = RefreshService.issue(db, settings, user_a)
    pair_b = RefreshService.issue(db, settings, user_b)

    res = RefreshService.rotate(db, settings, user_b, pair_a.token)
    assert res.reuse_detected is True
    assert res.token is None

    # Neither user's legitimate session was revoked (fresh session, exact
    # hashes).
    with Session(bind=db.get_bind()) as s:
        a_row = s.scalar(
            select(RefreshToken).where(
                RefreshToken.user_id == user_a.id,
                RefreshToken.token_hash == hashlib.sha256(pair_a.token.encode()).hexdigest(),
            )
        )
        b_row = s.scalar(
            select(RefreshToken).where(
                RefreshToken.user_id == user_b.id,
                RefreshToken.token_hash == hashlib.sha256(pair_b.token.encode()).hexdigest(),
            )
        )
        assert a_row is not None and a_row.revoked is False
        assert b_row is not None and b_row.revoked is False

    # Both users can still rotate their own sessions.
    rot_a = RefreshService.rotate(db, settings, user_a, pair_a.token)
    assert rot_a.reuse_detected is False
    rot_b = RefreshService.rotate(db, settings, user_b, pair_b.token)
    assert rot_b.reuse_detected is False


def test_refresh_revoked_token_replay_revokes_owner_sessions(db, settings) -> None:
    """Previously revoked token replay preserves the documented reuse
    contract (architecture.md ADR-005): the verified owner's sessions are all
    revoked and no replacement is issued."""
    user = register(db, "rp@t.com", "RP", "verysecret1")
    pair_a = RefreshService.issue(db, settings, user)
    pair_b = RefreshService.issue(db, settings, user)
    RefreshService.revoke(db, user, pair_a.token)  # logout path revokes a

    res = RefreshService.rotate(db, settings, user, pair_a.token)
    assert res.reuse_detected is True
    assert res.token is None  # no replacement minted on replay

    with Session(bind=db.get_bind()) as s:
        # The still-active pair_b row was revoked by the replay (exact hash).
        b_row = s.scalar(
            select(RefreshToken).where(
                RefreshToken.user_id == user.id,
                RefreshToken.token_hash == hashlib.sha256(pair_b.token.encode()).hexdigest(),
            )
        )
        assert b_row is not None
        assert b_row.revoked is True
        rows = s.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)).all()
        assert len(rows) == 2  # no replacement row minted
        assert all(r.revoked for r in rows)


def test_refresh_cross_user_isolation(db, settings) -> None:
    """Two users in independent sessions: an unknown token presented in B's
    session must not revoke A's active sessions nor B's own."""
    user_a = register(db, "iA@t.com", "A", "verysecret1")
    user_b = register(db, "iB@t.com", "B", "verysecret1")
    pair_a = RefreshService.issue(db, settings, user_a)
    pair_b = RefreshService.issue(db, settings, user_b)
    engine = db.get_bind()

    # B's session loads B independently and presents a forged token.
    with Session(bind=engine) as s_b:
        b_user = s_b.get(User, user_b.id)
        res_b = RefreshService.rotate(s_b, settings, b_user, "forged-token-zzz")
        assert res_b.reuse_detected is True
        assert res_b.token is None

    # A's session loads A independently and rotates A's valid token: B's
    # abuse must not have touched A's sessions.
    with Session(bind=engine) as s_a:
        a_user = s_a.get(User, user_a.id)
        res_a = RefreshService.rotate(s_a, settings, a_user, pair_a.token)
        assert res_a.reuse_detected is False
        assert res_a.token is not None

    # Persisted state, exact hashes, active = unrevoked AND unexpired.
    with Session(bind=engine) as s_v:
        b_row = s_v.scalar(
            select(RefreshToken).where(
                RefreshToken.user_id == user_b.id,
                RefreshToken.token_hash == hashlib.sha256(pair_b.token.encode()).hexdigest(),
            )
        )
        assert b_row is not None
        assert b_row.revoked is False  # B's own session survived B's abuse

        a_active = s_v.scalars(
            select(RefreshToken).where(
                RefreshToken.user_id == user_a.id,
                RefreshToken.revoked.is_(False),
                RefreshToken.expires_at > datetime.now(UTC),
            )
        ).all()
        assert len(a_active) == 1
        assert a_active[0].token_hash == hashlib.sha256(res_a.token.encode()).hexdigest()


def test_rate_limiter_sliding_window() -> None:
    t = [0.0]
    limiter = RateLimiter(limit=5, window=60, clock=lambda: t[0])
    for _ in range(5):
        assert limiter.is_allowed("1.2.3.4")
    assert limiter.is_allowed("1.2.3.4") is False  # 6th within window
    assert limiter.is_allowed("9.9.9.9") is True  # other IP unaffected

    t[0] += 61  # window slides past
    assert limiter.is_allowed("1.2.3.4") is True


def test_register_schema_rejects_short_password() -> None:
    with pytest.raises(ValidationError):
        RegisterIn(email="a@b.com", name="A", password="short")
    ok = RegisterIn(email="a@b.com", name="A", password="longenough1")
    assert ok.password == "longenough1"


def test_password_exactly_72_utf8_bytes_hashes_and_verifies() -> None:
    """Exactly 72 UTF-8 bytes sits on the bcrypt limit: it must hash
    cleanly at cost 12 and verify back to True — no error, no truncation."""
    pw = "p" * 72
    assert len(pw.encode("utf-8")) == 72
    hashed = passwords.hash_password(pw)
    assert hashed.startswith("$2b$12$")
    assert passwords.verify_password(pw, hashed) is True


def test_multibyte_password_exactly_72_bytes_hashes_and_verifies() -> None:
    """24 × '€' (3 UTF-8 bytes each) = exactly 72 bytes: valid. 25 × '€'
    = 75 bytes: over the limit."""
    pw = "€" * 24
    assert len(pw.encode("utf-8")) == 72
    hashed = passwords.hash_password(pw)
    assert hashed.startswith("$2b$12$")
    assert passwords.verify_password(pw, hashed) is True


def test_register_rejects_password_over_72_utf8_bytes(db) -> None:
    """Oversized input must be rejected, never silently truncated: no user
    row is created and no hash is derived from the first 72 bytes alone."""
    with pytest.raises(ApiError) as ei:
        register(db, "pw75@t.com", "W", "€" * 25)  # 75 UTF-8 bytes
    assert ei.value.status_code == 422
    assert ei.value.code == "E_422"
    assert db.scalar(select(User).where(User.email == "pw75@t.com")) is None


def test_verify_credentials_rejects_oversized_password(db) -> None:
    """Login must reject oversized passwords with the same 422 E_422
    contract instead of hashing the silently truncated value."""
    user = register(db, "pwok@t.com", "V", "validpass1")
    with pytest.raises(ApiError) as ei:
        verify_credentials(db, "pwok@t.com", "€" * 40)  # 120 bytes > 72
    assert ei.value.status_code == 422
    assert ei.value.code == "E_422"
    # The stored hash is untouched: the real password still verifies.
    assert passwords.verify_password("validpass1", user.password_hash) is True


def test_verify_credentials_oversized_unknown_user_is_422(db) -> None:
    """The byte limit is enforced before credential lookup, so known and
    unknown users are treated identically (no user enumeration)."""
    with pytest.raises(ApiError) as ei:
        verify_credentials(db, "ghost@t.com", "€" * 40)
    assert ei.value.status_code == 422
    assert ei.value.code == "E_422"


def test_register_schema_accepts_ascii_72_bytes_and_rejects_73() -> None:
    """ASCII boundary: 72 bytes accepted, 73 rejected at the schema layer."""
    assert RegisterIn(email="a@b.com", password="a" * 72).password == "a" * 72
    with pytest.raises(ValidationError):
        RegisterIn(email="a@b.com", password="a" * 73)


def test_register_schema_rejects_multibyte_75_bytes() -> None:
    """25 × '€' = 75 UTF-8 bytes: rejected even though 25 characters is
    far below the 128-character outer limit."""
    with pytest.raises(ValidationError):
        RegisterIn(email="a@b.com", password="€" * 25)


def test_login_schema_rejects_oversized_password() -> None:
    """Registration and login enforce the same byte limit."""
    assert LoginIn(email="a@b.com", password="a" * 72).password == "a" * 72
    with pytest.raises(ValidationError):
        LoginIn(email="a@b.com", password="€" * 25)


def test_refresh_rotation_failure_rolls_back_atomically(db, settings):
    """Verify that if the INSERT of the new token fails, the revocation of
    the old token is rolled back, leaving it usable."""
    user = register(db, "err@test.com", "Err", "verysecret1")
    pair = RefreshService.issue(db, settings, user)

    # 1. Setup a trigger to fail any INSERT into refresh_tokens if a control row exists
    db.execute(text("CREATE TABLE _fail_control (id INTEGER PRIMARY KEY)"))
    db.execute(
        text(
            """
        CREATE TRIGGER fail_refresh_insert
        BEFORE INSERT ON refresh_tokens
        WHEN EXISTS (SELECT 1 FROM _fail_control)
        BEGIN
            SELECT RAISE(ABORT, 'forced failure');
        END
    """
        )
    )
    db.execute(text("INSERT INTO _fail_control (id) VALUES (1)"))
    db.commit()

    # 2. Attempt rotation - should fail on INSERT
    with pytest.raises(IntegrityError, match="forced failure"):
        RefreshService.rotate(db, settings, user, pair.token)

    # 3. Verify rollback: old token must NOT be revoked
    # Use a fresh session to ensure we see the actual DB state
    verify_session = Session(bind=db.get_bind())
    try:
        old_hash = hashlib.sha256(pair.token.encode()).hexdigest()
        row = verify_session.scalar(select(RefreshToken).where(RefreshToken.token_hash == old_hash))
        assert row is not None
        assert row.revoked is False

        # 4. Successful retry after removing failure control
        db.execute(text("DELETE FROM _fail_control"))
        db.commit()

        pair_2 = RefreshService.rotate(db, settings, user, pair.token)
        assert pair_2.reuse_detected is False
        assert pair_2.token is not None

        # Verify old is now revoked
        verify_session.expire_all()
        row = verify_session.scalar(select(RefreshToken).where(RefreshToken.token_hash == old_hash))
        assert row.revoked is True
    finally:
        db.execute(text("DROP TRIGGER IF EXISTS fail_refresh_insert"))
        db.execute(text("DROP TABLE IF EXISTS _fail_control"))
        db.commit()
        verify_session.close()


def _concurrency_worker(results, errors, engine, settings, user_id, token, barrier):
    """Thread target: rotate in an independent session, synchronized on the
    barrier. Failures are recorded in ``errors`` (never raised) because they
    originate in worker threads and the main thread must observe them."""
    try:
        with Session(bind=engine) as s:
            u = s.get(User, user_id)
            barrier.wait(timeout=5)
            results.append(RefreshService.rotate(s, settings, u, token))
    except Exception as exc:  # noqa: BLE001 - worker failures surface via ``errors``
        errors.append(exc)


def test_refresh_concurrency_protection(db, settings):
    """Five rounds of two simultaneous refresh requests using independent sessions.
    Exactly one must succeed; the other must trigger reuse detection (revoking all)."""
    user = register(db, "sync@test.com", "Sync", "verysecret1")
    user_id = user.id
    engine = db.get_bind()

    for round_idx in range(5):
        # Issue initial token for this round
        pair = RefreshService.issue(db, settings, user)
        token = pair.token

        barrier = threading.Barrier(2)
        results: list[object] = []
        errors: list[BaseException] = []

        threads = [
            threading.Thread(
                target=_concurrency_worker,
                args=(results, errors, engine, settings, user_id, token, barrier),
            )
            for _ in range(2)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        if errors:
            raise errors[0]

        successes = [r for r in results if not r.reuse_detected]
        reuses = [r for r in results if r.reuse_detected]

        assert len(successes) == 1, f"Round {round_idx}: expected 1 success, got {len(successes)}"
        assert len(reuses) == 1, f"Round {round_idx}: expected 1 reuse detection, got {len(reuses)}"

        # After reuse detection, ALL tokens for this user must be revoked
        with Session(bind=engine) as verify_session:
            all_rows = (
                verify_session.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id))
                .all()
            )
            assert all(r.revoked for r in all_rows), f"Round {round_idx}: expected all tokens revoked"


def test_refresh_stale_session_replay(db, settings):
    """Verify that a stale session seeing an unrevoked token cannot bypass
    the atomic check if the token was already revoked in the DB."""
    user = register(db, "stale@test.com", "Stale", "verysecret1")
    pair = RefreshService.issue(db, settings, user)

    # Session A loads the token
    s_a = Session(bind=db.get_bind())
    row_a = s_a.scalar(select(RefreshToken).where(RefreshToken.user_id == user.id))
    assert row_a is not None
    assert row_a.revoked is False

    # Session B rotates it
    s_b = Session(bind=db.get_bind())
    RefreshService.rotate(s_b, settings, user, pair.token)
    s_b.close()

    # Session A still has row_a in its identity map (stale)
    # But rotate() uses a direct UPDATE which bypasses ORM state.
    res = RefreshService.rotate(s_a, settings, user, pair.token)
    assert res.reuse_detected is True
    assert res.token is None
    s_a.close()
