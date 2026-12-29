"""Gemeinsame Fixtures. Kein Netzwerk, kein Postfix/Dovecot, nur tmp-Verzeichnisse."""
import os
import sys

import pytest

APP = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "app"))
if APP not in sys.path:
    sys.path.insert(0, APP)

from smtplb import auth  # noqa: E402
from smtplb.config import Config  # noqa: E402
from smtplb.core import Core  # noqa: E402
from smtplb.db import DB  # noqa: E402


class StubPostfix:
    """Zeichnet apply()-Aufrufe auf, ohne etwas zu schreiben."""

    def __init__(self):
        self.applied = []
        self.tls = []
        self.queue_count_value = 0
        self.flushed = 0
        self.rotated = 0
        self.start_failed = False

    def apply(self, relays, relay_tls="may", routes=None, blocks=None):
        self.routes, self.blocks = routes, blocks
        self.applied.append([dict(r) for r in relays])
        self.tls.append(relay_tls)
        return True

    @property
    def last(self):
        return self.applied[-1]

    def queue(self, limit=200):
        return {"count": self.queue_count_value, "items": []}

    def queue_count(self):
        return self.queue_count_value

    def flush(self):
        self.flushed += 1

    def rotate_log(self):
        self.rotated += 1


@pytest.fixture(autouse=True)
def _fast_argon2(monkeypatch):
    """Argon2 mit Minimalkosten: gleiche Logik, Tests bleiben schnell."""
    from argon2 import PasswordHasher
    monkeypatch.setattr(auth, "_ph", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))


@pytest.fixture(autouse=True)
def _reset_auth_state():
    auth._fails.clear()
    yield
    auth._fails.clear()


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "db").mkdir()
    return Config(data_dir=str(tmp_path), hostname="relay.example.org",
                  mynetworks=["127.0.0.0/8", "::1/128"], postfix_dir=str(tmp_path / "postfix"),
                  run_dir=str(tmp_path / "run"), trusted_proxies=[])


@pytest.fixture
def db():
    return DB(":memory:")


@pytest.fixture
def postfix():
    return StubPostfix()


@pytest.fixture
def core(cfg, db, postfix):
    return Core(cfg, db, postfix)


def add_relay(db, host, port=25, public_ip="", **cols):
    cur = db.x("INSERT INTO relays(host,port,public_ip) VALUES(?,?,?)", (host, port, public_ip))
    rid = cur.lastrowid
    for k, v in cols.items():
        db.x(f"UPDATE relays SET {k}=? WHERE id=?", (v, rid))
    return rid


def audit_actions(db):
    return [(r["actor"], r["action"], r["detail"]) for r in db.q("SELECT * FROM audit ORDER BY id")]


@pytest.fixture
def mk_relays(db):
    def make(n, **cols):
        return [add_relay(db, f"mx{i}.example.net", **cols) for i in range(1, n + 1)]
    return make
