import importlib.util
import json
import os
import time

import pytest

from conftest import add_relay, audit_actions
from smtplb import agents, postfix
from smtplb.logparse import Ingest
from test_web import anon, api, app_env  # noqa: F401  (Fixtures)

spec = importlib.util.spec_from_file_location("relay_agent", os.path.join(os.path.dirname(agents.__file__), "agent", "agent.py"))
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)

NOW = 1_750_000_000
BLOCKED = "host gmail-smtp-in.l.google.com[142.250.1.1] said: 550-5.7.1 Our system has detected that this message is likely unsolicited mail"


def line(msg, prog="postfix/smtp", ts="2025-06-15T15:06:40.123456+00:00"):
    return f"{ts} relay1 {prog}[123]: {msg}"


class TestAgentParse:
    def test_delivery(self):
        e = agent.parse(line("4bXyZ1234: to=<max.muster@Firma.DE>, relay=mx.firma.de[192.0.2.1]:25, delay=1.23, "
                             "delays=0.1/0/0.5/0.6, dsn=5.1.1, status=bounced (host mx.firma.de[192.0.2.1] said: 550 5.1.1 "
                             "<max.muster@firma.de>: User unknown (in reply to RCPT TO command))"))
        assert e["q"] == "4bXyZ1234" and e["s"] == "bounced" and e["d"] == "firma.de" and e["m"] == "mx.firma.de"
        assert e["c"] == "5.1.1" and e["t"] == 1750000000 and "muster" not in json.dumps(e)

    def test_classic_timestamp_and_no_relay(self):
        e = agent.parse("Jun 15 15:06:40 relay1 postfix/smtp[1]: ABCDEF12: to=<a@b.de>, relay=none, delay=30, delays=0/0/30/0, "
                        "dsn=4.4.1, status=deferred (connect to b.de[192.0.2.1]:25: Connection timed out)", NOW)
        assert e["m"] == "" and e["s"] == "deferred" and abs(e["t"] - NOW) < 86400

    def test_filter_hop_expired_and_ignored(self):
        e = agent.parse(line("ABCDEF12: to=<a@b.de>, relay=127.0.0.1[127.0.0.1]:10024, delay=1, delays=0/0/0/1, dsn=2.0.0, "
                             "status=sent (250 2.0.0 from MTA(smtp:[127.0.0.1]:10025): 250 2.0.0 Ok: queued as FEDCBA98)"))
        assert (e["s"], e["q"], e["n"]) == ("link", "ABCDEF12", "FEDCBA98")
        assert agent.parse(line("ABCDEF12: from=<a@b.de>, status=expired, returned to sender", "postfix/qmgr"))["s"] == "expired"
        for bad in (line("ABCDEF12: removed", "postfix/qmgr"), line("connect from x[1.2.3.4]", "postfix/smtpd"), "Unsinn status=x",
                    line("ABCDEF12: to=<root@x>, relay=local, delay=1, dsn=2.0.0, status=sent (delivered to mailbox)", "postfix/local")):
            assert agent.parse(bad) is None

    def test_logfile_follows_rotation(self, tmp_path):
        p = tmp_path / "mail.log"
        p.write_text("alt\n")
        f = agent.LogFile(str(p))
        lines, pos = f.read({})
        assert lines == []                      # nichts von vor der Einrichtung
        with open(p, "a") as h:
            h.write("eins\nhalb")
        lines, pos = f.read(pos)
        assert lines == ["eins"]
        with open(p, "a") as h:
            h.write("e\nzwei\n")
        os.rename(p, tmp_path / "mail.log.1")
        p.write_text("drei\n")
        lines, pos = f.read(pos)
        assert lines == ["halbe", "zwei"]
        lines, pos = f.read(pos)
        assert lines == ["drei"]
        p.write_text("v\n")                     # copytruncate
        assert f.read(pos)[0] == ["v"]
        assert f.read({"inode": 1, "off": 5})[0] == ["v"]       # alte Datei weg

    def test_take_respects_size(self):
        e = {"r": "x" * 1000}
        assert 1 <= len(agent.take([e] * 100)) < 60 and len(agent.take([{"r": ""}] * 1000)) == agent.MAX_EVENTS
        assert agent.take([]) == []


class TestClassify:
    @pytest.mark.parametrize("mx,dom,want", [
        ("gmail-smtp-in.l.google.com", "firma.de", "Google"), ("firma-de.mail.protection.outlook.com", "firma.de", "Microsoft"),
        ("", "gmail.com", "Google"), ("mx.firma.de", "gmail.com", "andere"), ("notgoogle.com", "", "andere"),
        ("mx00.kundenserver.de", "x.de", "IONOS"), ("mx00.t-online.de", "", "Telekom"), ("", "", "andere")])
    def test_provider(self, mx, dom, want):
        assert agents.provider(mx, dom) == want

    @pytest.mark.parametrize("text,want", [
        ("550 5.7.1 Service unavailable, Client host [1.2.3.4] blocked using Spamhaus. (S3140)", "reputation"),
        ("421-4.7.0 [1.2.3.4 15] Our system has detected that this message is suspicious due to the very low reputation of the sending IP", "reputation"),
        ("421-4.7.28 Gmail has detected an unusual rate of unsolicited mail originating from your IP address", "rate"),
        ("451 4.7.650 The mail server [1.2.3.4] has been temporarily rate limited due to IP reputation. (S775)", "rate"),
        ("550-5.7.26 This mail has been blocked because the sender is unauthenticated", "auth"),
        ("550 5.1.1 The email account that you tried to reach does not exist", "unknown_user"),
        ("452 4.2.2 The email account that you tried to reach is over quota", "mailbox_full"),
        (BLOCKED, "spam"), ("connect to mx.x.de[192.0.2.1]:25: Connection timed out", "connect"), ("550 nein", "other")])
    def test_categories(self, text, want):
        assert agents.categorize(text) == want


def ev(q="ABCDEF12", s="bounced", **kw):
    return {"t": NOW, "q": q, "s": s, "d": "gmail.com", "m": "gmail-smtp-in.l.google.com", "c": "5.7.1",
            "r": "550 5.7.1 blocked using Spamhaus", "y": 1, **kw}


QUEUE = {"count": 3, "queues": {"deferred": 3}, "oldest": NOW - 60, "size": 10, "domains": [["gmail.com", 3]],
         "reasons": [["said to max@gmail.com", 3]]}


@pytest.fixture
def paired(db):
    rid = add_relay(db, "r1.example")
    return rid, agents.pair(db, agents.new_code(db, rid))[1]


class TestReport:
    def test_code_works_once_and_expires(self, db, paired):
        rid, tok = paired
        assert agents.relay_of(db, tok) == rid and agents.relay_of(db, "x") is None and agents.relay_of(db, "") is None
        code = agents.new_code(db, rid)
        assert agents.relay_of(db, tok) == rid          # alter Schlüssel gilt, bis der Code benutzt wird
        new = agents.pair(db, code)[1]
        assert agents.pair(db, code) is None and agents.relay_of(db, tok) is None and agents.relay_of(db, new) == rid
        code = agents.new_code(db, rid)
        db.x("UPDATE agents SET code_until=1")
        assert agents.pair(db, code) is None and agents.pair(db, "") is None

    def test_result_is_matched_to_the_mail(self, db, paired):
        rid, _ = paired
        db.x("UPDATE relays SET port=25")
        log = ["Q1: client=c[192.0.2.9], sasl_method=PLAIN, sasl_username=max", "Q1: from=<max@kunde.de>, size=5, nrcpt=1 (queue active)"]
        lines = [f"2025-06-15T15:06:40+00:00 lb postfix/{p}[1]: {m.replace('Q1', 'QQ11QQ')}" for p, m in zip(("submission/smtpd", "qmgr"), log)]
        lines.append("2025-06-15T15:06:40+00:00 lb postfix/smtp[1]: QQ11QQ: to=<a@gmail.com>, relay=r1.example[192.0.2.1]:25, delay=1, "
                     "delays=0/0/0/1, dsn=2.0.0, status=sent (250 2.0.0 Ok: queued as ABCDEF12)")
        agents.report(db, rid, {"batch": 1, "events": [ev()], "queue": QUEUE}, NOW)       # Agent ist schneller als das eigene Log
        assert db.one("SELECT known FROM relay_results")["known"] == 0
        Ingest(db).process(lines, NOW)
        r = db.one("SELECT * FROM relay_results")
        assert (r["known"], r["sender"], r["sasl_user"], r["client"]) == (1, "max@kunde.de", "max", "192.0.2.9")
        assert (r["provider"], r["category"]) == ("Google", "reputation")
        # danach, auch über einen Inhaltsfilter
        agents.report(db, rid, {"batch": 2, "events": [{"t": NOW, "q": "ABCDEF12", "s": "link", "n": "FEDCBA98"},
                                                       ev("FEDCBA98", "deferred"), {"t": NOW, "q": "FEDCBA98", "s": "expired"}],
                                "queue": QUEUE}, NOW)
        rows = db.q("SELECT * FROM relay_results ORDER BY id")[1:]
        assert [(x["status"], x["sender_domain"], x["rcpt_domain"], x["category"]) for x in rows] == [
            ("deferred", "kunde.de", "gmail.com", "reputation"), ("bounced", "kunde.de", "gmail.com", "reputation")]

    def test_repeated_batch_counts_once(self, db, paired):
        for _ in range(2):
            agents.report(db, paired[0], {"batch": 7, "events": [ev()], "queue": QUEUE}, NOW)
        assert db.one("SELECT SUM(count) c FROM agg_final")["c"] == 1
        q = agents.info(db, NOW)[paired[0]]
        assert q["online"] and q["queue"]["count"] == 3 and "max@" not in json.dumps(q)
        assert not agents.info(db, NOW + 999)[paired[0]]["online"]

    @pytest.mark.parametrize("body", [
        {"events": "x"}, {"events": [1]}, {"events": [{"q": "ABCDEF12"}]}, {"events": [ev(q="a b")]}, {"events": [ev(s="weg")]},
        {"events": [ev(t="x")]}, {"events": [ev()] * 501}, {"queue": {"count": "x"}}, {"batch": ["x"]}, {"events": [ev(q=5)]}])
    def test_nonsense_stores_nothing(self, db, paired, body):
        with pytest.raises(ValueError):
            agents.report(db, paired[0], {"batch": 1, "queue": QUEUE, "events": [ev()], **body}, NOW)
        assert not db.q("SELECT 1 FROM relay_results")


class TestAvoid:
    def fill(self, db, rid, bad, good, prov="gmail"):
        evs = [ev(f"AAAAAA{i:03}") for i in range(bad)] + [ev(f"BBBBBB{i:03}", "sent", r="250 ok") for i in range(good)]
        agents.report(db, rid, {"batch": 0, "events": evs, "queue": QUEUE}, NOW)

    @pytest.mark.parametrize("bad,good,want", [(10, 5, 1), (9, 0, 0), (10, 40, 0)])
    def test_threshold(self, db, paired, bad, good, want):
        self.fill(db, paired[0], bad, good)
        agents.update_avoid(db, NOW + 5), agents.update_avoid(db, NOW + 9)
        assert len(db.q("SELECT * FROM provider_avoid")) == want == len(audit_actions(db))

    def test_expires_and_can_be_switched_off(self, db, paired):
        self.fill(db, paired[0], 20, 0)
        agents.update_avoid(db, NOW)
        agents.update_avoid(db, NOW + agents.AVOID_SECONDS)
        assert not db.q("SELECT 1 FROM provider_avoid") and audit_actions(db)[-1][1] == "Anbieter wieder freigegeben"
        db.set("provider_avoid", 0)
        agents.update_avoid(db, NOW)
        assert not db.q("SELECT 1 FROM provider_avoid")

    def test_routes_use_other_relays(self, core, db, postfix, mk_relays):
        a, b, c, d = mk_relays(4)
        core.reconcile()                                    # a und b aktiv
        assert postfix.routes == {}
        db.x("INSERT INTO provider_domains VALUES('firma.de','Google',1),('bo\nese x','Google',1)")
        db.x("INSERT INTO provider_avoid VALUES(?,'Google',1,9999999999,'x')", (a,))
        core.reconcile()
        doms, rs = postfix.routes["Google"]
        assert [r["id"] for r in rs] == [b] and "firma.de" in doms and "gmail.com" in doms and len([x for x in doms if " " in x]) == 0
        db.x("INSERT INTO provider_avoid VALUES(?,'Google',1,9999999999,'x')", (b,))
        core.reconcile()
        assert [r["id"] for r in postfix.routes["Google"][1]] == [c, d]     # Reserve springt ein
        db.x("INSERT INTO provider_avoid VALUES(?,'Google',1,9999999999,'x'),(?,'Google',1,9999999999,'x')", (c, d))
        core.reconcile()
        assert postfix.routes == {}                         # keine Alternative

    def test_main_cf(self, cfg):
        os.makedirs(cfg.postfix_dir)
        rs = [{"id": i, "host": f"r{i}.example", "port": 25, "active": i < 3, "blocked": 0, "healthy": 1, "size_limit": 0} for i in (1, 2, 3)]
        pf = postfix.Postfix(cfg)
        routes = {"Google": (["gmail.com", "x.de"], [rs[1]])}
        assert pf.apply(rs, routes=routes)
        text = open(os.path.join(cfg.postfix_dir, "main.cf")).read()
        assert "regexp:" + postfix.route_file(cfg, 0) + ", randmap:{smtp:[r2.example]:25}}, randmap:{smtp:[r1.example]:25, smtp:[r2.example]:25}" in text
        assert open(postfix.route_file(cfg, 0)).read() == "/@gmail\\.com$/ x\n/@x\\.de$/ x\n"
        assert not pf.apply(rs, routes=routes)
        assert pf.apply(rs, routes={"Google": (["gmail.com"], [rs[1]])})    # nur die Tabelle hat sich geändert


class TestWeb:
    def test_full_flow(self, api, anon, app_env):
        rid = add_relay(app_env.db, "r1.example")
        code = api.post(f"/api/relays/{rid}/agent").json()["code"]
        anon.cookies.clear()
        r = anon.post("/api/agent/pair", json={"code": code, "host": "r1"})
        assert r.status_code == 200 and r.json()["relay"] == "r1.example"
        h = {"Authorization": "Bearer " + r.json()["token"]}
        now = int(time.time())
        assert anon.post("/api/agent/report", json={"batch": 1, "events": [ev(t=now)], "queue": QUEUE}, headers=h).status_code == 200
        assert anon.post("/api/agent/report", json={"events": [1]}, headers=h).status_code == 400
        assert anon.post("/api/agent/report", json={}).status_code == 401
        assert anon.get("/api/overview", headers=h).status_code == 401      # der Schlüssel öffnet sonst nichts
        j = api.get("/api/final").json()
        assert j["cells"] == [{"relay_id": rid, "provider": "Google", "status": "bounced", "category": "reputation", "count": 1}]
        assert len(j["items"]) == 1 and j["agents"][str(rid)]["online"] and j["version"] == agent.VERSION
        for f, n in (({"provider": "Google"}, 1), ({"provider": "Microsoft"}, 0), ({"q": "spamhaus"}, 1), ({"category": "rate"}, 0), ({"relay": rid}, 1)):
            assert len(api.get("/api/final", params=f).json()["items"]) == n
        assert api.get("/api/final", params={"category": "x"}).status_code == 400
        assert api.get("/api/overview").json()["relays"][0]["agent"]["queue"]["count"] == 3
        assert api.delete(f"/api/relays/{rid}/agent").status_code == 200
        assert anon.post("/api/agent/report", json={}, headers=h).status_code == 401

    def test_pairing_is_throttled(self, anon):
        codes = [anon.post("/api/agent/pair", json={"code": "falsch"}).status_code for _ in range(7)]
        assert codes == [403] * 5 + [429] * 2

    def test_files_are_public(self, anon):
        assert "def pair" in anon.get("/agent/agent.py").text and anon.get("/agent/install.sh").text.startswith("#!/bin/bash")
        assert anon.get("/agent/config.json").status_code == 404

    def test_manual_retry_waits_a_full_hour(self, api, app_env):
        db, now = app_env.db, int(time.time())
        rid = add_relay(db, "r1.example")
        agents.pair(db, agents.new_code(db, rid))
        agents.report(db, rid, {"batch": 1, "queue": QUEUE, "events": [ev(f"AAAAAA{i:03}", t=now) for i in range(20)]})
        agents.update_avoid(db)
        assert api.delete("/api/avoid", params={"relay": rid, "provider": "Google"}).status_code == 200
        agents.update_avoid(db)
        assert not db.q("SELECT 1 FROM provider_avoid")
