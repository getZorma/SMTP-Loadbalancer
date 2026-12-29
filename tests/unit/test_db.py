import os
import sqlite3
import stat

import pytest

from smtplb.db import DB
from smtplb.logparse import backfill_rejections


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


# ---------- Ablehnungen aus der Version vor den Gründen ----------
HOUR = 1714564800
OLD = """
    CREATE TABLE deliveries (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, qid TEXT NOT NULL,
      sender_domain TEXT NOT NULL, rcpt_domain TEXT NOT NULL, relay_id INTEGER NOT NULL,
      status TEXT NOT NULL, dsn TEXT NOT NULL, delay REAL NOT NULL, size INTEGER NOT NULL,
      client TEXT NOT NULL, sasl_user TEXT NOT NULL, detail TEXT NOT NULL);
    CREATE TABLE agg_client (hour INTEGER NOT NULL, client TEXT NOT NULL, sasl_user TEXT NOT NULL,
      status TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (hour, client, sasl_user, status)) WITHOUT ROWID;
"""
WANT = {("10.0.0.1", "not_whitelisted", "smtp"): 30, ("10.0.0.2", "auth_required", "submission"): 3,
        ("10.0.0.2", "too_large", ""): 2, ("10.0.0.3", "other", ""): 7}


@pytest.fixture
def old_db(tmp_path):
    path = str(tmp_path / "db" / "old.sqlite")
    os.makedirs(os.path.dirname(path))
    c = sqlite3.connect(path)
    c.executescript(OLD)
    rows = [("10.0.0.1", "554 <unknown[10.0.0.1]>: Client host rejected: Access denied")] * 20 \
        + [("10.0.0.2", "554 …@e.f: Recipient address rejected: Access denied")] * 3 \
        + [("10.0.0.2", "552 Message size exceeds fixed limit")] * 2
    c.executemany("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,"
                  f"sasl_user,detail) VALUES({HOUR + 5},'','b.c','e.f',0,'rejected','5.7.1',0,0,?,'',?)", rows)
    c.execute("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,sasl_user,"
              f"detail) VALUES({HOUR + 5},'Q','b.c','e.f',1,'sent','2.0.0',0,0,'10.0.0.1','','250 ok')")
    # 10.0.0.1: über der Begrenzung der Detailzeilen; 10.0.0.3: Detailzeilen schon gelöscht
    c.executemany(f"INSERT INTO agg_client VALUES({HOUR},?,'',?,?)", [
        ("10.0.0.1", "rejected", 30), ("10.0.0.2", "rejected", 5), ("10.0.0.3", "rejected", 7), ("10.0.0.1", "sent", 1)])
    c.commit()
    c.close()
    return path


def rejects(db):
    return {(r["client"], r["reason"], r["service"]): r["count"] for r in db.q("SELECT * FROM agg_reject")}


def test_backfill_old_rejections_once(old_db):
    for _ in range(3):                                                  # jeder weitere Start: nichts doppelt
        db = DB(old_db)
        assert rejects(db) == WANT
        assert db.one("SELECT COUNT(*) c FROM deliveries WHERE status='rejected' AND reason=''")["c"] == 0
        assert db.one("SELECT reason FROM deliveries WHERE status='sent'")["reason"] == ""


def test_backfill_after_crash_between_columns_and_backfill(old_db):
    c = sqlite3.connect(old_db)
    c.execute("ALTER TABLE deliveries ADD COLUMN reason TEXT NOT NULL DEFAULT ''")
    c.execute("ALTER TABLE deliveries ADD COLUMN service TEXT NOT NULL DEFAULT ''")
    c.commit()
    c.close()
    assert rejects(DB(old_db)) == WANT


def test_backfill_adds_only_the_shortfall(old_db):
    """Zwischenzeitlich lief wieder die alte Version: sie zählt nur in agg_client."""
    db = DB(old_db)
    db.x("UPDATE agg_client SET count=count+4 WHERE client='10.0.0.1' AND status='rejected'")
    backfill_rejections(db)
    assert rejects(db) == {**WANT, ("10.0.0.1", "not_whitelisted", "smtp"): 34}


def test_failed_backfill_rolls_back_completely(old_db, monkeypatch):
    from smtplb import logparse
    monkeypatch.setattr(logparse, "REASON_SERVICE", None)               # Abbruch mittendrin
    with pytest.raises(AttributeError):
        DB(old_db)
    monkeypatch.undo()
    assert rejects(DB(old_db)) == WANT
