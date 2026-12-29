import smtplib
import threading

import pytest

from conftest import audit_actions
from smtplb import notify
from test_web import anon, api, app_env  # noqa: F401  (Fixtures)

TO = "admin@example.com"


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "send", lambda cfg, to, subject, text: out.append((to, subject, text)))
    return out


@pytest.fixture
def env(core, cfg, db, mk_relays):
    core.ids = mk_relays(4, health_ts=1)
    core.reconcile()
    db.set("notify_email", TO)
    core.n = notify.Notifier(cfg, db, threading.Event())
    core.n.step(0)
    return core


@pytest.mark.parametrize("v", ["", None, " a@b.de ", "a.b+c@sub.example.com"])
def test_valid_address(v):
    assert notify.parse_address(v) == (v or "").strip()


@pytest.mark.parametrize("v", ["x", "a@b", "a@b.de,c@d.de", "a@b.de\nBcc: x@y.de", "<a@b.de>", "ä@b.de", "a b@c.de",
                               5, ["a@b.de"], "a@" + "b" * 250 + ".de", "a@-b.de"])
def test_invalid_address(v):
    with pytest.raises(ValueError):
        notify.parse_address(v)


def test_blacklist_change_sends_one_mail_after_settling(env, db, sent):
    env.block(env.ids[0], "system", "Blacklist: zen.spamhaus.org", auto=True)
    env.n.step(10)
    env.n.step(20)
    assert sent == []                                   # noch keine 15 s unverändert
    env.block(env.ids[1], "system", "Blacklist: b.test", auto=True)
    env.n.step(24)
    env.n.step(38)
    assert sent == []
    env.n.step(39)
    env.n.step(100)
    [(to, subject, text)] = sent
    assert to == TO
    assert subject == ("Relay-Wechsel: nicht mehr aktiv: mx1.example.net, mx2.example.net; "
                       "neu aktiv: mx3.example.net, mx4.example.net")
    assert "mx1.example.net: gesperrt (Blacklist: zen.spamhaus.org)" in text
    assert "mx3.example.net: aktiv" in text and "relay.example.org" in text
    assert audit_actions(db)[-1][1] == "Benachrichtigung verschickt"


def test_unreachable_and_deleted(env, db, sent):
    db.x("UPDATE relays SET healthy=0, health_msg='Zeit\nüberschritten' WHERE id=?", (env.ids[0],))
    db.x("DELETE FROM relays WHERE id=?", (env.ids[1],))
    env.reconcile()
    env.n.step(10)
    env.n.step(30)
    assert "mx1.example.net: nicht erreichbar (Zeit überschritten)" in sent[0][2]
    assert "mx2.example.net: gelöscht" in sent[0][2]


def test_reverted_or_standby_change_is_silent(env, sent):
    env.block(env.ids[3], "admin", "Reserve")
    env.n.step(10)
    env.n.step(60)
    env.db.x("UPDATE relays SET active=0 WHERE id=?", (env.ids[0],))
    env.n.step(65)
    env.db.x("UPDATE relays SET active=1 WHERE id=?", (env.ids[0],))
    env.n.step(70)
    env.n.step(200)
    assert sent == []


def test_no_active_relay(env, sent):
    for i in env.ids:
        env.block(i, "admin", "alle")
    env.n.step(10)
    env.n.step(30)
    assert "KEIN Relay aktiv" in sent[0][1]


def test_without_address_nothing_accumulates(env, db, sent):
    db.set("notify_email", "")
    env.block(env.ids[0], "admin", "x")
    env.n.step(10)
    env.n.step(60)
    db.set("notify_email", TO)
    env.n.step(65)
    env.n.step(100)
    assert sent == []


def test_survives_restart(env, cfg, db, sent):
    env.block(env.ids[0], "admin", "x")
    n = notify.Notifier(cfg, db, threading.Event())     # neuer Prozess
    n.step(0)
    n.step(20)
    assert len(sent) == 1


def test_retry_with_backoff(env, db, monkeypatch):
    calls = []

    def fail(*a):
        calls.append(a)
        if len(calls) < 3:
            raise ConnectionRefusedError("nein") if len(calls) == 1 else smtplib.SMTPServerDisconnected("weg")
    monkeypatch.setattr(notify, "send", fail)
    env.block(env.ids[0], "admin", "x")
    for t, n in ((10, 0), (30, 1), (80, 1), (90, 2), (200, 2), (210, 3), (9999, 3)):
        env.n.step(t)
        assert len(calls) == n, t


@pytest.mark.parametrize("proto,host", [("all", "127.0.0.1"), ("ipv6", "::1")])
def test_send_builds_message(cfg, monkeypatch, proto, host):
    got = {}

    class Fake:
        def __init__(self, h, port, **kw):
            got.update(host=h, port=port)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def send_message(self, m, from_addr, to_addrs):
            got.update(m=m, frm=from_addr, to=to_addrs)
    monkeypatch.setattr(notify.smtplib, "SMTP", Fake)
    cfg.inet_protocols = proto
    notify.send(cfg, TO, "Prüfung", "Grüße\n")
    assert (got["host"], got["port"], got["frm"], got["to"]) == (host, cfg.smtp_port, "notify@relay.example.org", [TO])
    assert got["m"]["From"] == "notify@relay.example.org" and got["m"]["Auto-Submitted"] == "auto-generated"
    raw = got["m"].as_bytes()
    assert raw.isascii() and got["m"].get_content().strip() == "Grüße"


def test_custom_sender(api, app_env, monkeypatch):
    got = []

    class Fake:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def send_message(self, m, from_addr, to_addrs):
            got.append((from_addr, m["From"]))
    monkeypatch.setattr(smtplib, "SMTP", Fake)

    def test_mail():
        assert api.post("/api/notify/test").status_code == 200
        return got.pop()
    api.put("/api/settings", json={"notify_email": TO, "notify_from": " Alarm@firma.de "})
    j = api.get("/api/settings").json()
    assert (j["notify_from"], j["notify_sender"], j["notify_default"]) == ("Alarm@firma.de", "Alarm@firma.de", "notify@relay.example.org")
    assert test_mail() == ("Alarm@firma.de", "Alarm@firma.de")
    from smtplb import guard
    assert guard.ignored(app_env.db, app_env.cfg)("address", "alarm@firma.de")
    r = api.put("/api/settings", json={"notify_from": "a@b.de\nBcc: x@y.de"})
    assert r.status_code == 400 and r.json()["detail"].startswith("Absenderadresse")
    assert test_mail()[0] == "Alarm@firma.de"
    api.put("/api/settings", json={"notify_from": ""})
    assert test_mail()[0] == "notify@relay.example.org"
