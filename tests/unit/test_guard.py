import json
import threading
import time
import types

import pytest

from conftest import add_relay, audit_actions
from smtplb import alerts, guard, notify, postfix
from smtplb.logparse import Ingest, classify, parse_line
from test_web import agg, anon, api, app_env  # noqa: F401  (Fixtures)

NOW = 1_750_000_000 // 3600 * 3600 + 1800
H = NOW - 1800


def take(db, n, sender="max@kunde.de", client="192.0.2.9", login="max", ts=NOW, box=()):
    guard.count(db, guard.domain_matcher(box), ts, n, sender, sender.rpartition("@")[2], client, login)


def ev(db):
    return [(e["kind"], e["key"], e["action"], e["count"]) for e in db.q("SELECT * FROM guard_events ORDER BY id")]


class TestCount:
    def test_acceptance_is_counted_once_from_the_log(self, db):
        lines = [f"2025-06-15T15:06:40+00:00 lb postfix/{p}[1]: {m}" for p, m in (
            ("submission/smtpd", "QQ11QQ: client=c[192.0.2.9], sasl_method=PLAIN, sasl_username=Max"),
            ("qmgr", "QQ11QQ: from=<Max@kunde.de>, size=5, nrcpt=40 (queue active)"),
            ("qmgr", "QQ11QQ: from=<Max@kunde.de>, size=5, nrcpt=40 (queue active)"),        # Wiederholung aus der Warteschlange
            ("smtpd", "QQ22QQ: client=c[192.0.2.9]"), ("qmgr", "QQ22QQ: from=<>, size=5, nrcpt=2 (queue active)"),
            ("smtpd", "QQ33QQ: client=localhost[127.0.0.1]"), ("qmgr", "QQ33QQ: from=<r@box.de>, size=5, nrcpt=9 (queue active)"))]
        db.set("networkbox_domains", "box.de")
        Ingest(db).process(lines, NOW)
        assert {(r["kind"], r["key"], r["count"]) for r in db.q("SELECT * FROM intake")} == {
            ("login", "max", 40), ("address", "max@kunde.de", 40), ("ip", "192.0.2.9", 2)}

    def test_keys_that_could_break_a_table_are_not_counted(self, db):
        take(db, 5, sender='"a b"@x.de', client="", login="böse name")
        assert not db.q("SELECT 1 FROM intake")


class TestCheck:
    def test_warns_only_far_above_the_usual_peak(self, db, cfg):
        for d in range(1, 6):
            db.x("INSERT INTO agg_client VALUES(?,'192.0.2.9','max','sent',400)", (H - d * 86400,))
            db.x("INSERT INTO agg_addr VALUES(?,'sender','kunde.de','max@kunde.de',1,'sent',400)", (H - d * 86400,))
        take(db, 1200)
        assert guard.check(db, cfg, NOW) == []
        take(db, 1)
        assert ev(db) == [] and len(guard.check(db, cfg, NOW)) == 2
        assert ev(db) == [("address", "max@kunde.de", "warn", 1201), ("login", "max", "warn", 1201)]
        assert guard.check(db, cfg, NOW + 60) == []             # nicht jede Minute
        assert guard.blocks(db, NOW) == {"login": [], "ip": [], "address": []}

    def test_minimum_window_and_off(self, db, cfg):
        take(db, 500)
        take(db, 5000, ts=NOW - 4000)
        assert guard.check(db, cfg, NOW) == []
        db.set("guard_mode", "off")
        take(db, 5000)
        assert guard.check(db, cfg, NOW) == []

    @pytest.mark.parametrize("mode,ip_action", [("block", "warn"), ("block_ip", "block")])
    def test_block_modes(self, db, cfg, mode, ip_action):
        db.set("guard_mode", mode)
        take(db, 900, login="")
        guard.check(db, cfg, NOW)
        assert {(k, a) for k, _, a, _ in ev(db)} == {("ip", ip_action), ("address", "block")}
        assert guard.blocks(db, NOW)["address"] == ["max@kunde.de"]
        assert guard.blocks(db, NOW + 3600)["address"] == []    # nach der eingestellten Stunde

    def test_release_is_respected_for_an_hour(self, db, cfg, monkeypatch):
        db.set("guard_mode", "block")
        take(db, 900)
        monkeypatch.setattr(time, "time", lambda: NOW + 60)
        guard.check(db, cfg, NOW)
        eid = db.one("SELECT id FROM guard_events WHERE kind='login'")["id"]
        assert guard.release(db, eid, "admin") and not guard.release(db, eid, "admin")
        assert guard.blocks(db)["login"] == [] and guard.check(db, cfg, NOW + 120) == []
        take(db, 900, ts=NOW + 4000)
        assert [e["kind"] for e in guard.check(db, cfg, NOW + 4000)].count("login") == 1

    @pytest.mark.parametrize("entry", ["max", "kunde.de", "max@kunde.de", "192.0.2.0/24", "*.de"])
    def test_exceptions(self, db, cfg, entry):
        db.set("guard_ignore", guard.parse_ignore([entry]))
        take(db, 900), take(db, 900, login="")
        got = {k for k, *_ in map(tuple, [(e["kind"],) for e in guard.check(db, cfg, NOW)])}
        want = {"login", "ip", "address"} - {"max": {"login"}, "192.0.2.0/24": {"ip"}}.get(entry, {"address"})
        assert got == want

    def test_own_mail_is_never_blocked(self, db, cfg):
        db.set("guard_mode", "block_ip")
        take(db, 9000, sender="notify@" + cfg.hostname, client="127.0.0.1", login="")
        assert guard.check(db, cfg, NOW) == []
        guard.add(db, "ip", "127.0.0.1", "block", NOW, "x")
        assert guard.blocks(db, NOW)["ip"] == []


class TestExceptionsAtIntake:
    @pytest.mark.parametrize("entry", ["kunde.de", "192.0.2.0/24", "192.0.2.9", "max", "max@kunde.de"])
    def test_matching_mail_counts_nowhere(self, db, entry):
        """Eine ausgenommene Domain darf auch bei IP und Login nichts auslösen."""
        db.set("guard_ignore", guard.parse_ignore([entry]))
        def mail(q, sender, ip, login):
            sasl = f", sasl_method=PLAIN, sasl_username={login}" if login else ""
            return [f"2025-06-15T15:06:40+00:00 lb postfix/{p}[1]: {m}" for p, m in (
                ("smtpd", f"{q}: client=c[{ip}]{sasl}"), ("qmgr", f"{q}: from=<{sender}>, size=5, nrcpt=9 (queue active)"))]
        Ingest(db).process(mail("QQ11QQ", "Max@kunde.de", "192.0.2.9", "Max") + mail("QQ22QQ", "a@fremd.de", "198.51.100.1", ""), NOW)
        assert {(r["kind"], r["key"]) for r in db.q("SELECT * FROM intake")} == {("ip", "198.51.100.1"), ("address", "a@fremd.de")}

    def test_parse(self):
        assert guard.parse_ignore(["10.1.2.3/8", "2001:DB8::1", "@Firma.de", "*.x.de", "max"]) == "10.0.0.0/8 2001:db8::1 firma.de *.x.de max"
        for bad in ("10.0.0.0/99", "http://x.de", "1.2.3", "*", "a.*.de", "a b", ""):
            with pytest.raises(ValueError):
                guard.parse_ignore([bad])

    def test_new_exception_lifts_automatic_blocks_only(self, api, app_env):
        now = int(time.time())
        guard.add(app_env.db, "address", "a@x.de", "block", now, "system"), guard.add(app_env.db, "address", "b@x.de", "block", now, "admin")
        assert api.put("/api/settings", json={"guard_ignore": ["x.de"]}).status_code == 200
        assert app_env.postfix.blocks["address"] == ["b@x.de"]


def test_blocked_reply_in_log_is_classified():
    msg = ("NOQUEUE: reject: RCPT from c[192.0.2.9]: 450 4.7.1 <max@kunde.de>: Sender address rejected: Sending limit exceeded, "
           "temporarily blocked; from=<max@kunde.de> to=<a@b.de> proto=ESMTP helo=<x>")
    e = parse_line(f"2025-06-15T15:06:40+00:00 lb postfix/smtpd[1]: {msg}", NOW)
    assert e["reason"] == "sender_blocked" and "max@" not in e["detail"]
    assert classify("421 4.7.0 Connection rate limit exceeded: 5") == "rate_limited"


def test_tables(cfg, tmp_path):
    import os
    os.makedirs(cfg.postfix_dir)
    pf = postfix.Postfix(cfg)
    assert pf.apply([], blocks={"login": ["max"], "ip": ["2001:db8::1"], "address": ["a@b.de"]})
    assert open(postfix.block_file(cfg, "login")).read() == "max " + guard.REPLY + "\n"
    assert not pf.apply([], blocks={"login": ["max"], "ip": ["2001:db8::1"], "address": ["a@b.de"]})
    assert pf.apply([]) and open(postfix.block_file(cfg, "ip")).read() == ""


# ---------- Alarme ----------
@pytest.fixture
def al(core, cfg, db, mk_relays, monkeypatch):
    core.ids = mk_relays(2, health_ts=1)
    core.reconcile()
    db.set("notify_email", "admin@example.com")
    core.mails, core.fail = [], False

    def send(cfg, to, subject, text):
        if core.fail:
            raise OSError("weg")
        core.mails.append((subject, text))
    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(time, "time", lambda: core.now)
    core.now = NOW
    core.a = alerts.Alerts(cfg, db, core)

    def step(dt=0):
        core.now += dt
        core.a.step(core.now)
        out, core.mails = [m[0] for m in core.mails], []
        return out
    core.step = step
    return core


class TestAlerts:
    def test_listing_with_culprits_and_all_clear(self, al, db):
        db.x("INSERT INTO agg_addr VALUES(?,'sender','kunde.de','max@kunde.de',?,'sent',900)", (H, al.ids[0]))
        assert al.step() == []
        db.x("UPDATE relays SET dnsbl_listed='[\"z1\"]' WHERE id=?", (al.ids[0],))
        al.a.step(al.now)
        [(subject, text)] = al.mails
        assert subject == "mx1.example.net auf Blacklist (z1)" and "max@kunde.de: 900 Mails" in text
        al.mails = []
        assert al.step(60) == []
        db.x("UPDATE relays SET dnsbl_listed='[\"z1\",\"z2\"]' WHERE id=?", (al.ids[0],))
        assert al.step(60) == ["mx1.example.net auf Blacklist (z1, z2)"]
        db.x("UPDATE relays SET dnsbl_listed='[]'")
        assert al.step(60) == [] and al.step(299) == [] and al.step(2) == ["Entwarnung: mx1.example.net auf Blacklist (z1, z2)"]
        assert al.step(60) == []

    def test_short_problem_is_silent(self, al, db):
        db.x("UPDATE relays SET healthy=0")
        assert al.step() == []
        db.x("UPDATE relays SET healthy=1")
        assert al.step(61) == [] and al.step(400) == []

    def test_outage_and_queue_with_hysteresis(self, al, db, postfix):
        db.x("UPDATE relays SET healthy=0")
        postfix.queue_count_value = 500
        al.step()
        assert al.step(61) == ["KEIN Relay erreichbar"]
        assert al.step(300) == ["Warteschlange voll: 500 Mails"]
        postfix.queue_count_value = 300
        assert al.step(60) == [] and al.step(400) == []        # über der halben Schwelle: noch kein Ende
        postfix.queue_count_value = None
        assert al.step(1) == [] and al.step(301) == ["Entwarnung: Warteschlange voll: 500 Mails"]

    def test_bounces(self, al, db):
        def fill(status, n):
            for _ in range(n):
                db.x("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,sasl_user,detail) "
                     "VALUES(?,'','','',1,?,'',0,0,'','','')", (al.now, status))
        fill("bounced", 49)
        assert al.step() == []
        fill("bounced", 1), fill("sent", 460)
        assert al.step(1) == []         # unter 10 %
        fill("bounced", 5)
        assert al.step(1) == ["Viele unzustellbare Mails: 55 in einer Stunde"]

    def test_retry_and_webhook_independent(self, al, db, monkeypatch):
        hooks = []
        monkeypatch.setattr(alerts, "send_webhook", lambda cfg, *a: hooks.append(a))
        db.set("webhook_type", "slack"), db.set("webhook_url", "https://hooks.example/x")
        al.fail = True
        db.x("UPDATE relays SET dnsbl_listed='[\"z1\"]' WHERE id=?", (al.ids[0],))
        assert al.step() == [] and len(hooks) == 1
        al.fail = False
        assert al.step(30) == [] and al.step(31) == ["mx1.example.net auf Blacklist (z1)"] and len(hooks) == 1

    def test_guard_block_is_applied_and_reported(self, al, db, postfix):
        db.set("guard_mode", "block")
        take(db, 900)
        assert len(al.step()) == 2 and postfix.blocks["login"] == ["max"]
        assert audit_actions(db)[-3][1] in ("Absender gesperrt", "Alarm verschickt")

    def test_nothing_configured_sends_nothing(self, al, db):
        db.set("notify_email", "")
        db.x("UPDATE relays SET dnsbl_listed='[\"z1\"]'")
        assert al.step() == [] and not db.q("SELECT 1 FROM outbox")

    def test_relay_change_reaches_webhook_without_address(self, al, db, cfg):
        db.set("notify_email", ""), db.set("webhook_type", "json"), db.set("webhook_url", "https://x.example/")
        n = notify.Notifier(cfg, db, threading.Event())
        n.step(0)
        al.block(next(r["id"] for r in db.relays() if r["active"]), "x", "x")
        n.step(1), n.step(20)
        [m] = db.q("SELECT * FROM outbox")
        assert m["channel"] == "webhook" and m["subject"].startswith("Relay-Wechsel")


class TestWebhook:
    @pytest.mark.parametrize("a", [("slack", "https://hooks.slack.com/services/x", ""), ("telegram", "123456:" + "A" * 35, "-100123"), ("", "", "")])
    def test_valid(self, a):
        alerts.parse_webhook(*a)

    @pytest.mark.parametrize("a", [("slack", "http://x.de/", ""), ("json", "https://", ""), ("teams", "https://x.de/a b", ""), ("json", "", ""),
                                   ("telegram", "https://x.de", "1"), ("telegram", "123456:" + "A" * 35, "a b")])
    def test_invalid(self, a):
        with pytest.raises(ValueError):
            alerts.parse_webhook(*a)

    @pytest.mark.parametrize("kind", ["slack", "teams", "telegram", "json"])
    def test_payload(self, cfg, monkeypatch, kind):
        seen = []

        class Op:
            def open(self, req, timeout):
                seen.append((req.full_url, json.loads(req.data)))
                import io
                return io.BytesIO(b"ok")
        monkeypatch.setattr(alerts.urllib.request, "build_opener", lambda *a: Op())
        alerts.send_webhook(cfg, kind, "https://x.example/h" if kind != "telegram" else "123:abc", "42", "Betreff <x>", "Zeile\nzwei")
        url, body = seen[0]
        assert "Betreff" in json.dumps(body) and "zwei" in json.dumps(body)
        assert url == ("https://api.telegram.org/bot123:abc/sendMessage" if kind == "telegram" else "https://x.example/h")
        if kind == "slack":
            assert "&lt;x&gt;" in body["text"]


class TestWeekly:
    def test_schedule(self, al, db, monkeypatch):
        db.set("weekly_report", 1)
        mon = int(time.mktime((2025, 6, 16, 7, 0, 0, 0, 0, -1)))
        al.now = mon - 3 * 86400
        assert al.step() == []                      # freitags eingeschaltet: kein Bericht
        al.now = mon
        assert al.step() == []
        [subject] = al.step(3700)
        assert subject.startswith("Wochenbericht") and al.step(3600) == [] and al.step(86400) == []
        assert len(al.step(7 * 86400)) == 1         # Dienstag darauf nachgeholt

    def test_content(self, db, cfg):
        a = add_relay(db, "r1.example")
        agg(db, H - 86400, "sent", 1500, sender="kunde.de", relay=a), agg(db, H - 86400, "sent", 900, sender="box.de", relay=a)
        agg(db, H - 9 * 86400, "sent", 1200, relay=a)
        db.x("INSERT INTO relay_history(relay_id,kind,detail,start,end) VALUES(?,'listed','z1',?,?)", (a, H - 7200, H - 3600))
        db.x("INSERT INTO agg_final VALUES(?,?,'GMX/WEB.DE','sent','',99),(?,?,'GMX/WEB.DE','bounced','other',1)", (H - 3600, a) * 2)
        s, t = alerts.weekly(cfg, db, NOW, guard.domain_matcher(["box.de"]))
        assert s == "Wochenbericht: 2.400 zugestellt, 1 Relays gelistet"
        for x in ("2.400 (+100 % zur Vorwoche)", "r1.example: 2.400 Mails (100 %), gelistet 1 Std.", "z1, 1 Std.", "GMX/WEB.DE: 99,0 % von 100", "kunde.de"):
            assert x in t, t
        assert "box.de" not in t


class TestApi:
    def test_manual_block_and_release(self, api, app_env):
        for bad in ({}, {"kind": "x", "key": "a"}, {"kind": "ip", "key": "127.0.0.1"}, {"kind": "ip", "key": "x"}, {"kind": "address", "key": "x"},
                    {"kind": "login", "key": "a b"}, {"kind": "login", "key": "a", "minutes": -5}, {"kind": "login", "key": "a", "minutes": "x"}):
            assert api.post("/api/guard/block", json=bad).status_code == 400, bad
        assert api.post("/api/guard/block", json={"kind": "ip", "key": "2001:DB8::1", "minutes": 10}).status_code == 200
        assert app_env.postfix.blocks["ip"] == ["2001:db8::1"]
        e = api.get("/api/guard").json()["events"][0]
        assert e["active"] and e["key"] == "2001:db8::1"
        assert api.post(f"/api/guard/{e['id']}/release").status_code == 200 and app_env.postfix.blocks["ip"] == []
        assert api.post(f"/api/guard/{e['id']}/release").status_code == 404

    def test_live_view(self, api, app_env):
        take(app_env.db, 30, ts=int(time.time()))
        t = api.get("/api/guard").json()["top"]
        assert {(x["kind"], x["count"], x["limit"]) for x in t} == {("login", 30, 500), ("address", 30, 500)}

    def test_webhook_secret_stays_secret(self, api, app_env):
        url = "https://hooks.example/geheim"
        assert api.put("/api/settings", json={"webhook_type": "slack"}).status_code == 400
        assert api.put("/api/settings", json={"webhook_type": "slack", "webhook_url": url}).status_code == 200
        s = api.get("/api/settings")
        assert s.json()["webhook_set"] and "geheim" not in s.text and "geheim" not in json.dumps(audit_actions(app_env.db))
        assert api.put("/api/settings", json={"webhook_type": "slack"}).status_code == 200      # Adresse bleibt
        assert app_env.db.get("webhook_url") == url
        assert api.put("/api/settings", json={"webhook_type": "json"}).status_code == 400       # andere Art: neu eingeben
        assert api.put("/api/settings", json={"webhook_type": ""}).status_code == 200 and app_env.db.get("webhook_url") == ""

    def test_ignore_list(self, api):
        assert api.put("/api/settings", json={"guard_ignore": ["A.de", "a.de", "10.0.0.0/8"]}).status_code == 200
        assert api.get("/api/settings").json()["guard_ignore"] == ["a.de", "10.0.0.0/8"]
        assert api.put("/api/settings", json={"guard_ignore": ["a b"]}).status_code == 400

    def test_report_needs_address(self, api):
        assert api.post("/api/report/send").status_code == 400 and api.post("/api/webhook/test").status_code == 400
