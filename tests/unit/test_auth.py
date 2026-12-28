import time

import pytest

from smtplb import auth


class TestPassword:
    def test_min_length(self, db):
        with pytest.raises(ValueError):
            auth.set_admin_password(db, "a" * 9)
        assert not auth.has_admin_password(db)
        auth.set_admin_password(db, "a" * 10)
        assert auth.has_admin_password(db)

    def test_unicode_length_counts_characters(self, db):
        with pytest.raises(ValueError):
            auth.set_admin_password(db, "äöü" * 3)
        auth.set_admin_password(db, "äöü" * 4)
        assert auth.verify_admin(db, "äöü" * 4)

    def test_verify(self, db):
        auth.set_admin_password(db, "correct-horse")
        assert auth.verify_admin(db, "correct-horse") is True
        assert auth.verify_admin(db, "correct-horsE") is False
        assert auth.verify_admin(db, "") is False
        assert auth.verify_admin(db, "correct-horse ") is False

    def test_verify_without_password_set(self, db):
        assert auth.verify_admin(db, "") is False
        assert auth.verify_admin(db, "anything") is False

    def test_hash_stored_is_argon2_not_plaintext(self, db):
        auth.set_admin_password(db, "correct-horse")
        h = db.get("admin_hash")
        assert h.startswith("$argon2") and "correct-horse" not in h

    def test_corrupt_hash_is_a_failure_not_an_exception(self, db):
        db.set("admin_hash", "not-a-hash")
        assert auth.verify_admin(db, "whatever") is False

    def test_set_password_drops_all_sessions(self, db):
        auth.set_admin_password(db, "first-password")
        tok = auth.create_session(db)
        assert auth.check_session(db, tok)
        auth.set_admin_password(db, "second-password")
        assert not auth.check_session(db, tok)
        assert auth.verify_admin(db, "second-password") and not auth.verify_admin(db, "first-password")


class TestSessions:
    def test_create_and_check(self, db):
        tok = auth.create_session(db)
        assert len(tok) >= 40
        assert auth.check_session(db, tok) is True

    def test_token_not_stored_in_clear(self, db):
        tok = auth.create_session(db)
        stored = [r["token"] for r in db.q("SELECT token FROM sessions")]
        assert tok not in stored and len(stored) == 1 and len(stored[0]) == 64

    def test_unique_tokens(self, db):
        assert len({auth.create_session(db) for _ in range(20)}) == 20

    @pytest.mark.parametrize("tok", [None, "", "nope", "x" * 43])
    def test_invalid_tokens(self, db, tok):
        auth.create_session(db)
        assert auth.check_session(db, tok) is False

    def test_expired(self, db):
        tok = auth.create_session(db)
        db.x("UPDATE sessions SET expires=?", (int(time.time()) - 1,))
        assert auth.check_session(db, tok) is False

    def test_not_yet_expired(self, db):
        tok = auth.create_session(db)
        db.x("UPDATE sessions SET expires=?", (int(time.time()) + 30,))
        assert auth.check_session(db, tok) is True

    def test_sliding_extension(self, db):
        tok = auth.create_session(db)
        db.x("UPDATE sessions SET expires=?", (int(time.time()) + 3600,))
        assert auth.check_session(db, tok)
        exp = db.one("SELECT expires FROM sessions")["expires"]
        assert abs(exp - (time.time() + auth.SESSION_TTL)) < 5

    def test_fresh_session_not_rewritten(self, db):
        tok = auth.create_session(db)
        before = db.one("SELECT expires FROM sessions")["expires"]
        auth.check_session(db, tok)
        assert db.one("SELECT expires FROM sessions")["expires"] == before

    def test_ttl_is_12h(self, db):
        auth.create_session(db)
        exp = db.one("SELECT expires FROM sessions")["expires"]
        assert abs(exp - (time.time() + 12 * 3600)) < 5

    def test_drop(self, db):
        a, b = auth.create_session(db), auth.create_session(db)
        auth.drop_session(db, a)
        assert not auth.check_session(db, a) and auth.check_session(db, b)

    @pytest.mark.parametrize("tok", [None, "", "unknown"])
    def test_drop_noop(self, db, tok):
        keep = auth.create_session(db)
        auth.drop_session(db, tok)
        assert auth.check_session(db, keep)

    def test_session_survives_new_db_handle_semantics(self, db):
        # Sitzung hängt nur an der DB, nicht an Prozesszustand
        tok = auth.create_session(db)
        assert db.one("SELECT COUNT(*) c FROM sessions")["c"] == 1
        assert auth.check_session(db, tok)


class TestLockout:
    def test_locks_after_five_failures(self):
        for i in range(4):
            auth.note_fail("1.2.3.4")
            assert not auth.locked("1.2.3.4"), i
        auth.note_fail("1.2.3.4")
        assert auth.locked("1.2.3.4")

    def test_per_ip(self):
        for _ in range(5):
            auth.note_fail("1.2.3.4")
        assert auth.locked("1.2.3.4") and not auth.locked("1.2.3.5")

    def test_clear_resets(self):
        for _ in range(5):
            auth.note_fail("1.2.3.4")
        auth.clear_fails("1.2.3.4")
        assert not auth.locked("1.2.3.4")
        auth.clear_fails("never-seen")  # kein Fehler

    def test_old_failures_age_out(self, monkeypatch):
        for _ in range(5):
            auth.note_fail("1.2.3.4")
        assert auth.locked("1.2.3.4")
        real = time.time
        monkeypatch.setattr(auth.time, "time", lambda: real() + auth.FAIL_WINDOW + 1)
        assert not auth.locked("1.2.3.4")
        assert "1.2.3.4" not in auth._fails

    def test_partial_aging(self, monkeypatch):
        real = time.time
        now = real()
        monkeypatch.setattr(auth.time, "time", lambda: now - auth.FAIL_WINDOW + 5)
        for _ in range(3):
            auth.note_fail("9.9.9.9")
        monkeypatch.setattr(auth.time, "time", lambda: now)
        for _ in range(2):
            auth.note_fail("9.9.9.9")
        assert auth.locked("9.9.9.9")
        monkeypatch.setattr(auth.time, "time", lambda: now + 10)   # die ersten 3 sind raus
        assert not auth.locked("9.9.9.9")
