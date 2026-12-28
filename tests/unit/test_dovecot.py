import hashlib
import os
import re
import stat

import pytest

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from smtplb import dovecot
from smtplb.dovecot import hash_password, hash_password_pbkdf2, write_passwd

FORMAT = re.compile(r"^\{PBKDF2\}\$1\$([A-Za-z0-9]{16})\$(\d+)\$([0-9a-f]{40})$")
ARGON = re.compile(r"^\{ARGON2ID\}(\$argon2id\$v=19\$m=19456,t=2,p=1\$[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+)$")


def test_new_hashes_are_argon2id_with_dovecot_prefix():
    h = hash_password("geheimes-passwort-123")
    m = ARGON.match(h)
    assert m, h
    ph = PasswordHasher()
    assert ph.verify(m.group(1), "geheimes-passwort-123")
    with pytest.raises(VerifyMismatchError):
        ph.verify(m.group(1), "anderes-passwort")
    assert hash_password("geheimes-passwort-123") != h          # zufälliges Salz
    assert "\n" not in h and ":" not in h


def test_hash_format_and_recompute():
    h = hash_password_pbkdf2("geheimes-passwort-123")
    m = FORMAT.match(h)
    assert m, h
    salt, rounds, digest = m.group(1), int(m.group(2)), m.group(3)
    assert rounds == 100_000
    assert hashlib.pbkdf2_hmac("sha1", b"geheimes-passwort-123", salt.encode(), rounds, 20).hex() == digest


def test_hash_custom_rounds_and_unicode():
    h = hash_password_pbkdf2("pässwörd-ß-€-😀", rounds=1000)
    salt, rounds, digest = FORMAT.match(h).groups()
    assert rounds == "1000"
    assert hashlib.pbkdf2_hmac("sha1", "pässwörd-ß-€-😀".encode(), salt.encode(), 1000, 20).hex() == digest


def test_salt_random_and_wrong_password_differs():
    a, b = hash_password_pbkdf2("same-password-1", 10), hash_password_pbkdf2("same-password-1", 10)
    assert a != b
    assert FORMAT.match(a).group(1) != FORMAT.match(b).group(1)
    salt = FORMAT.match(a).group(1)
    other = hashlib.pbkdf2_hmac("sha1", b"other-password-1", salt.encode(), 10, 20).hex()
    assert other != FORMAT.match(a).group(3)


def test_hash_has_no_chars_that_break_passwd_file_lines():
    h = hash_password("a:b\nc")
    assert "\n" not in h and ":" not in h


@pytest.fixture
def pw_cfg(cfg):
    os.makedirs(cfg.run_dir)
    return cfg


def test_write_passwd_content_and_mode(pw_cfg, db):
    db.x("INSERT INTO smtp_users VALUES('zed', '{PBKDF2}$1$s$1$aa', 1)")
    db.x("INSERT INTO smtp_users VALUES('alice@example.com', '{PBKDF2}$1$t$1$bb', 1)")
    write_passwd(pw_cfg, db)
    p = pw_cfg.passwd_file
    assert open(p).read() == "alice@example.com:{PBKDF2}$1$t$1$bb\nzed:{PBKDF2}$1$s$1$aa\n"
    mode = stat.S_IMODE(os.stat(p).st_mode)
    # nie für "andere" lesbar; Backend nutzt 0640 (root:dovecot), ursprünglich war 0600 vorgesehen
    assert mode & 0o007 == 0 and mode & 0o200 and mode & 0o400
    assert mode in (0o600, 0o640)
    assert not os.path.exists(p + ".tmp")


def test_write_passwd_replaces_atomically_and_handles_removal(pw_cfg, db):
    db.x("INSERT INTO smtp_users VALUES('a', 'h1', 1)")
    write_passwd(pw_cfg, db)
    ino1 = os.stat(pw_cfg.passwd_file).st_ino
    db.x("DELETE FROM smtp_users")
    write_passwd(pw_cfg, db)
    assert open(pw_cfg.passwd_file).read() == ""
    assert os.stat(pw_cfg.passwd_file).st_ino != ino1


def test_conf_template_formats(cfg):
    out = dovecot.CONF.format(passwd=cfg.passwd_file, socket=cfg.auth_socket, base_dir="/run/x")
    assert f"{cfg.passwd_file}" in out and f"unix_listener {cfg.auth_socket}" in out
    # Standard für Hashes ohne Präfix; jeder gespeicherte Hash nennt sein Schema selbst
    # ({PBKDF2} aus Version 1.0 funktioniert weiter)
    assert "scheme=ARGON2ID" in out and "base_dir = /run/x" in out


def test_start_removes_stale_base_dir(pw_cfg, db, tmp_path, monkeypatch):
    base = tmp_path / "dovecot-run"
    base.mkdir()
    (base / "master.pid").write_text("10\n")          # Rest eines docker kill
    monkeypatch.setattr(dovecot, "BASE_DIR", str(base))
    started = []
    monkeypatch.setattr(dovecot.subprocess, "Popen", lambda args: started.append(args) or "proc")
    assert dovecot.start(pw_cfg, db) == "proc"
    assert not base.exists()
    assert started == [["dovecot", "-F", "-c", os.path.join(pw_cfg.run_dir, "dovecot.conf")]]
    assert f"base_dir = {base}" in open(os.path.join(pw_cfg.run_dir, "dovecot.conf")).read()


class FakeProc:
    def __init__(self, code=None):
        self.returncode = code

    def poll(self):
        return self.returncode


def test_dovecot_is_restarted_after_crash(pw_cfg, db, monkeypatch):
    procs = [FakeProc(), FakeProc()]
    monkeypatch.setattr(dovecot, "start", lambda cfg, db: procs.pop(0))
    d = dovecot.Dovecot(pw_cfg, db)
    d.start()
    first = d.proc
    assert d.running()
    first.returncode = 1                              # Absturz
    assert not d.running()

    class Stop:  # eine Runde der Überwachung, dann Schluss
        n = 0

        def wait(self, t):
            self.n += 1
            return self.n > 1
    d.supervise(Stop())
    assert d.proc is not first and d.running()
