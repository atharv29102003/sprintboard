"""Auth service: register, credentials, rotating refresh tokens, rate limit (Task 5)."""
from __future__ import annotations

import hashlib
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.config import Settings
from app.models import RefreshToken, User
from app.repositories import boards as boards_repo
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


# ---------------------------------------------------------------------------
# Phase 1D: registration concurrency + email normalization
# ---------------------------------------------------------------------------


def _register_worker(engine, outcome, errors) -> None:
    """Thread target: register ``race@race.com`` in an independent session.

    Worker threads never raise; the main thread asserts on the recorded
    results. Exceptions from the ApiError (loser) branch — including the
    loser's verification query — are recorded in ``errors`` as well."""
    s = Session(bind=engine)
    try:
        user = register(s, "race@race.com", "Racer", "verysecret1")
        outcome.append(("ok", user.email))
    except ApiError as exc:
        # The loser: the service must have rolled the failed transaction
        # back, so this same session can still read the persisted state.
        try:
            rows = s.scalars(select(User)).all()
            outcome.append(("conflict", exc.status_code, exc.code, len(rows)))
        except BaseException as inner:  # noqa: BLE001 - surfaced by the main thread
            errors.append(inner)
    except BaseException as exc:  # noqa: BLE001 - surfaced by the main thread
        errors.append(exc)
    finally:
        s.close()


def test_register_concurrent_duplicate(db, monkeypatch):
    """Two workers race the check-then-insert window on the same email.

    The barrier sits inside a monkeypatched wrapper around password
    hashing, so it fires only AFTER both duplicate lookups have passed
    and BEFORE either INSERT proceeds (a barrier at worker start would
    not exercise the race: the first worker's insert would commit before
    the second's lookup). Asserts: exactly one success, exactly one
    409 E_409_EMAIL_TAKEN, one persisted row in a fresh verification
    session, no unexpected exceptions, and the losing session usable
    after rollback."""
    engine = db.get_bind()
    barrier = threading.Barrier(2)

    original_hash = passwords.hash_password

    def gated_hash(password: str) -> str:
        barrier.wait(timeout=10)
        return original_hash(password)

    monkeypatch.setattr(passwords, "hash_password", gated_hash)

    outcome: list[tuple] = []
    errors: list[BaseException] = []
    threads = [
        threading.Thread(target=_register_worker, args=(engine, outcome, errors))
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "a registration worker did not finish"

    assert not errors, f"unexpected worker exception: {errors}"
    assert sorted(o[0] for o in outcome) == ["conflict", "ok"], f"unexpected outcomes: {outcome}"

    ok = next(o for o in outcome if o[0] == "ok")
    conf = next(o for o in outcome if o[0] == "conflict")
    assert ok[1] == "race@race.com"
    assert conf[1] == 409
    assert conf[2] == "E_409_EMAIL_TAKEN"
    assert conf[3] == 1, "losing session must see the winner's row after rollback"

    # Fresh verification session: exactly one persisted record.
    with Session(bind=engine) as verify:
        rows = verify.scalars(select(User).where(User.email == "race@race.com")).all()
        assert len(rows) == 1


def test_register_unrelated_integrity_failure_re_raises_and_rolls_back(db):
    """An IntegrityError NOT attributable to the email unique index
    (synthesized via a BEFORE INSERT trigger with RAISE(ABORT)) must
    propagate unchanged — never be converted to a 409 — and the failed
    transaction must be rolled back so the session stays usable."""
    register(db, "cls@rel.com", "Cls", "verysecret1")

    db.execute(text("CREATE TABLE _rel_control (id INTEGER PRIMARY KEY)"))
    db.execute(
        text(
            """
            CREATE TRIGGER users_fail_insert
            BEFORE INSERT ON users
            WHEN (SELECT 1 FROM _rel_control)
            BEGIN
                SELECT RAISE(ABORT, 'synthetic unrelated failure');
            END
            """
        )
    )
    db.execute(text("INSERT INTO _rel_control (id) VALUES (1)"))
    db.commit()

    with pytest.raises(IntegrityError, match="synthetic unrelated failure"):
        register(db, "other@rel.com", "O", "verysecret1")

    # The service must have rolled the failed transaction back: this same
    # session works again with no manual rollback (before the fix, the
    # first write below raises PendingRollbackError).
    db.execute(text("DELETE FROM _rel_control"))
    db.commit()
    db.execute(text("DROP TRIGGER users_fail_insert"))
    db.execute(text("DROP TABLE _rel_control"))
    db.commit()

    user = register(db, "other@rel.com", "O", "verysecret1")
    assert user.email == "other@rel.com"


def test_register_operational_failure_re_raises_and_rolls_back(db):
    """A non-Integrity SQLAlchemy commit failure (synthetic
    OperationalError) must propagate unchanged — never be converted to
    a 409 — and the failed transaction must be rolled back so the
    session stays usable (register's ``except SQLAlchemyError``
    branch)."""
    real_commit = db.commit

    def _boom(*args, **kwargs):
        raise OperationalError("synthetic operational failure", {}, None)

    db.commit = _boom
    try:
        with pytest.raises(OperationalError, match="synthetic operational failure"):
            register(db, "op@fail.com", "B", "verysecret1")
    finally:
        db.commit = real_commit

    # Same session, no manual rollback: the service rolled the failed
    # transaction back first, so register now succeeds.
    user = register(db, "op@fail.com", "B", "verysecret1")
    assert user.email == "op@fail.com"


def _synthetic_integrity_error(orig: BaseException) -> IntegrityError:
    """Wrap a synthetic driver exception the way SQLAlchemy surfaces
    real driver errors (``exc.orig``)."""
    return IntegrityError(text("INSERT INTO users (email) VALUES ('x@y.com')"), {}, orig)


class _SyntheticSqliteDriverError(Exception):
    """Stands in for a driver-raised sqlite3.IntegrityError carrying the
    verified driver attributes (sqlite_errorname/sqlite_errorcode)."""

    def __init__(self, message: str, errorname: str | None, code: int | None) -> None:
        super().__init__(message)
        self.sqlite_errorname = errorname
        self.sqlite_errorcode = code


def test_integrity_classification_sqlite_synthetic():
    """The classifier recognizes the verified SQLite signature of the
    users.email unique violation and rejects every other shape."""
    # Verified: driver-raised unique violation on the email index
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _SyntheticSqliteDriverError(
                "UNIQUE constraint failed: users.email", "SQLITE_CONSTRAINT_UNIQUE", 2067
            )
        )
    ) is True

    # NOT NULL on the same column is NOT a duplicate email
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _SyntheticSqliteDriverError(
                "NOT NULL constraint failed: users.email", "SQLITE_CONSTRAINT_NOTNULL", 1299
            )
        )
    ) is False

    # A unique violation on another table's index is NOT a duplicate email
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _SyntheticSqliteDriverError(
                "UNIQUE constraint failed: boards.title", "SQLITE_CONSTRAINT_UNIQUE", 2067
            )
        )
    ) is False

    # Trigger-aborted insert: driver attributes say CONSTRAINT_TRIGGER
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _SyntheticSqliteDriverError(
                "synthetic unrelated failure", "SQLITE_CONSTRAINT_TRIGGER", 1811
            )
        )
    ) is False

    # A manually constructed sqlite3.IntegrityError lacks the driver
    # metadata (sqlite_errorname/sqlite_errorcode are None, per the
    # in-memory probe) — unclassifiable, must NOT be treated as 409.
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(sqlite3.IntegrityError("UNIQUE constraint failed: users.email"))
    ) is False

    # Misleading substring match: a UNIQUE violation on a column whose
    # name merely CONTAINS "users.email" (e.g. users.email_verified)
    # must NOT classify as the email unique violation — exact message
    # match only, no substring matching.
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _SyntheticSqliteDriverError(
                "UNIQUE constraint failed: users.email_verified", "SQLITE_CONSTRAINT_UNIQUE", 2067
            )
        )
    ) is False

    # Composite UNIQUE violation (multi-column index) is not the
    # users.email index violation even though the errorname/code match.
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _SyntheticSqliteDriverError(
                "UNIQUE constraint failed: board_members.board_id, board_members.user_id",
                "SQLITE_CONSTRAINT_UNIQUE",
                2067,
            )
        )
    ) is False

    # Composite UNIQUE violation that CONTAINS users.email (e.g. a
    # hypothetical (email, x) composite): the driver message lists
    # multiple columns, so the exact single-column signature never
    # matches — no substring matching on "users.email".
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _SyntheticSqliteDriverError(
                "UNIQUE constraint failed: users.email, users.password_hash",
                "SQLITE_CONSTRAINT_UNIQUE",
                2067,
            )
        )
    ) is False

    # Right message but wrong driver code is not the verified signature.
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _SyntheticSqliteDriverError("UNIQUE constraint failed: users.email", "SQLITE_CONSTRAINT_UNIQUE", 1555)
        )
    ) is False


class _Psycopg2StyleError(Exception):
    """psycopg2-style structured diagnostics: ``pgcode`` +
    ``diag.constraint_name`` (libpq error diagnostics)."""

    def __init__(self, message: str, pgcode: str | None, constraint: str | None) -> None:
        super().__init__(message)
        self.pgcode = pgcode
        self.diag = SimpleNamespace(constraint_name=constraint, sqlstate=pgcode)


class _Psycopg3StyleError(Exception):
    """psycopg3-style structured diagnostics: ``sqlstate`` +
    ``diag.constraint_name`` (no ``pgcode`` attribute)."""

    def __init__(self, message: str, sqlstate: str | None, constraint: str | None) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate
        self.diag = SimpleNamespace(constraint_name=constraint, sqlstate=sqlstate)


def test_integrity_classification_pg_synthetic():
    """PostgreSQL-style diagnostics (SYNTHETIC unit tests — NOT
    PostgreSQL integration evidence; no PG driver is installed here).
    Structured diagnostics (SQLSTATE + constraint name) are used, never
    message-text parsing: 23505 with the verified constraint
    ``ix_users_email`` is a duplicate email; any other SQLSTATE,
    different constraint, or missing diagnostic is rejected."""
    # psycopg2 style
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _Psycopg2StyleError(
                'duplicate key value violates unique constraint "ix_users_email"',
                "23505",
                "ix_users_email",
            )
        )
    ) is True
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _Psycopg2StyleError(
                'duplicate key value violates unique constraint "ix_refresh_tokens_token_hash"',
                "23505",
                "ix_refresh_tokens_token_hash",
            )
        )
    ) is False
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _Psycopg2StyleError(
                'permission denied for table "users"', "23503", "ix_users_email"
            )
        )
    ) is False
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _Psycopg2StyleError(
                'duplicate key value violates unique constraint "ix_users_email"',
                "23505",
                None,
            )
        )
    ) is False
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _Psycopg2StyleError("constraint violation", None, "ix_users_email")
        )
    ) is False

    # psycopg3 style (sqlstate + diag.constraint_name, no pgcode)
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _Psycopg3StyleError(
                'duplicate key value violates unique constraint "ix_users_email"',
                "23505",
                "ix_users_email",
            )
        )
    ) is True
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _Psycopg3StyleError(
                'duplicate key value violates unique constraint "ix_users_email"',
                "23505",
                None,
            )
        )
    ) is False
    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _Psycopg3StyleError(
                'null value in column "email" violates not-null constraint',
                "23502",
                "ix_users_email",
            )
        )
    ) is False

    # A top-level ``constraint_name`` attribute (no ``diag``) must NOT
    # classify as a duplicate: the classifier requires
    # ``diag.constraint_name`` only, with no top-level fallback.
    class _TopLevelConstraintError(Exception):
        def __init__(self, message: str, sqlstate: str | None) -> None:
            super().__init__(message)
            self.sqlstate = sqlstate
            self.constraint_name = "ix_users_email"

    assert auth._is_duplicate_email_error(
        _synthetic_integrity_error(
            _TopLevelConstraintError(
                'duplicate key value violates unique constraint "ix_users_email"',
                "23505",
            )
        )
    ) is False


def test_get_user_by_email_normalizes_case_and_whitespace(db):
    """Repository lookups normalize exactly like registration does
    (strip + lowercase): a padded, case-variant email resolves to the
    stored identity."""
    register(db, "Guest@Members.com", "G", "verysecret1")
    found = boards_repo.get_user_by_email(db, "  GUEST@MEMBERS.com  ")
    assert found is not None
    assert found.email == "guest@members.com"


def test_register_case_variant_duplicate_is_409(db):
    register(db, "Case@Dup.com", "C", "verysecret1")
    with pytest.raises(ApiError) as ei:
        register(db, "CASE@dup.com", "C2", "verysecret1")
    assert ei.value.status_code == 409
    assert ei.value.code == "E_409_EMAIL_TAKEN"


def test_verify_credentials_case_variant_login(db):
    """Login accepts the equivalent normalized email."""
    register(db, "Login@X.com", "L", "verysecret1")
    user = verify_credentials(db, "  LOGIN@x.com ", "verysecret1")
    assert user.email == "login@x.com"


def test_plus_and_dotted_addresses_remain_distinct(db):
    """No provider aliasing: plus-addresses and dot variations are
    separate identities (Gmail-style collapsing must not happen)."""
    for i, e in enumerate(
        ["john.doe@ex.com", "johndoe@ex.com", "john+ops@ex.com", "john.doe+tag@ex.com"]
    ):
        register(db, e, f"N{i}", "verysecret1")
    with Session(bind=db.get_bind()) as s:
        emails = {u.email for u in s.scalars(select(User)).all()}
    assert emails == {
        "john.doe@ex.com",
        "johndoe@ex.com",
        "john+ops@ex.com",
        "john.doe+tag@ex.com",
    }


def test_unicode_email_normalization_round_trip(db):
    """Unicode local parts round-trip through lowercase normalization
    without additional case folding (no provider aliasing)."""
    register(db, "Ünïcö@ex.com", "U", "verysecret1")
    user = verify_credentials(db, "ÜNÏCÖ@EX.com", "verysecret1")
    assert user.email == "ünïcö@ex.com"
