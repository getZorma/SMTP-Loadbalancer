import os
import sqlite3
import stat

import pytest

from smtplb.db import DB


def test_new_columns_and_indexes(tmp_path):
    db = DB(str(tmp_path / "db" / "x.sqlite"))
    cols = {r["name"] for r in db.q("PRAGMA table_info(relays)")}
    assert {"dnsbl_ignore", "size_limit"} <= cols
    names = {r["name"] for r in db.q("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"deliveries_ts_rs", "deliveries_relay_err", "deliveries_rejected"} <= names
    assert db.get("relay_tls") == "may"


def test_migrates_version_1_0_database(tmp_path):
    path = str(tmp_path / "db" / "old.sqlite")
    os.makedirs(os.path.dirname(path))
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE relays (id INTEGER PRIMARY KEY AUTOINCREMENT, host TEXT NOT NULL, port INTEGER NOT NULL DEFAULT 25,
          public_ip TEXT NOT NULL DEFAULT '', blocked INTEGER NOT NULL DEFAULT 0, block_reason TEXT NOT NULL DEFAULT '',
          block_until INTEGER, block_auto INTEGER NOT NULL DEFAULT 0, block_ts INTEGER,
          healthy INTEGER NOT NULL DEFAULT 1, health_fails INTEGER NOT NULL DEFAULT 0,
          health_oks INTEGER NOT NULL DEFAULT 0, health_msg TEXT NOT NULL DEFAULT '', health_ts INTEGER,
          last_ip TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 0, active_since INTEGER,
          dnsbl_listed TEXT NOT NULL DEFAULT '[]', dnsbl_note TEXT NOT NULL DEFAULT '', dnsbl_ts INTEGER,
          UNIQUE(host, port));
        CREATE TABLE sessions (token TEXT PRIMARY KEY, expires INTEGER NOT NULL);
        CREATE TABLE queue_meta (qid TEXT PRIMARY KEY, ts INTEGER NOT NULL, client TEXT NOT NULL DEFAULT '',
          sasl_user TEXT NOT NULL DEFAULT '', sender_domain TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL DEFAULT 0);
        INSERT INTO relays(host) VALUES('mx.example.net');
        INSERT INTO sessions VALUES('alt', 9999999999);
    """)
    c.commit()
    c.close()
    db = DB(path)
    r = db.relays()[0]
    assert r["dnsbl_ignore"] == [] and r["size_limit"] == 0 and r["healthy"] == 1
    assert db.one("SELECT created FROM sessions")["created"] == 0     # alte Sitzung: Lebensdauer abgelaufen
    assert "counted" in {x["name"] for x in db.q("PRAGMA table_info(queue_meta)")}
    DB(path)                                                          # zweiter Start: nichts doppelt


def test_permissions(tmp_path):
    old = os.umask(0o022)
    path = str(tmp_path / "db" / "x.sqlite")
    db = DB(path)
    db.x("INSERT INTO audit(ts,actor,action) VALUES(1,'a','b')")      # -wal entsteht
    assert stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) == 0o700
    for f in (path, path + "-wal", path + "-shm"):
        if os.path.exists(f):
            assert stat.S_IMODE(os.stat(f).st_mode) & 0o077 == 0, f
    os.chmod(os.path.dirname(path), 0o755)                             # wird beim Start korrigiert
    DB(path)
    assert stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) == 0o700
    os.umask(old)


class FailingCommit:
    """Verbindung, deren COMMIT einmal fehlschlägt (z. B. SQLITE_FULL, SQLITE_BUSY)."""

    def __init__(self, conn):
        self.conn, self.fail = conn, True

    def execute(self, sql, *a):
        if sql == "COMMIT" and self.fail:
            self.fail = False
            raise sqlite3.OperationalError("database or disk is full")
        return self.conn.execute(sql, *a)

    def __getattr__(self, name):
        return getattr(self.conn, name)


def test_failed_commit_rolls_back():
    db = DB(":memory:")
    db.conn = FailingCommit(db.conn)
    with pytest.raises(sqlite3.OperationalError):
        with db.tx():
            db.x("INSERT INTO audit(ts,actor,action) VALUES(1,'a','verloren')")
    assert not db.conn.in_transaction
    with db.tx():                                                      # neue, eigene Transaktion
        db.x("INSERT INTO audit(ts,actor,action) VALUES(2,'a','bleibt')")
    assert [r["action"] for r in db.q("SELECT action FROM audit")] == ["bleibt"]
