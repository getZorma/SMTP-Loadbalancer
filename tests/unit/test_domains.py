import json
import time

import dns.exception
import dns.resolver
import pytest

from conftest import add_relay
from smtplb import dnsbl, domains
from smtplb.logparse import Ingest
from test_web import agg, anon, api, app_env  # noqa: F401  (Fixtures)

IP = "203.0.113.5"


class Zone:
    """Resolver-Attrappe: {(Name, Typ): [Texte]}"""

    def __init__(self, **kw):
        self.z = {}

    def add(self, name, rtype, *vals):
        self.z[name, rtype] = vals
        return self

    def resolve(self, name, rtype):
        vals = self.z.get((name, rtype))
        if vals is None:
            raise dns.resolver.NXDOMAIN()
        if vals == ("kaputt",):
            raise dns.exception.Timeout()
        if rtype == "TXT":
            return [type("T", (), {"strings": [v[i:i + 200].encode() for i in range(0, len(v), 200)]}) for v in vals]
        if rtype == "MX":
            return [type("M", (), {"exchange": v + "."}) for v in vals]
        return [type("A", (), {"to_text": lambda self, v=v: v})() for v in vals]


def z(rec):
    return (Zone().add("d.de", "TXT", "anderes", rec).add("d.de", "A", IP).add("d.de", "MX", "mx.d.de").add("mx.d.de", "A", "203.0.113.9")
            .add("ok.de", "TXT", "v=spf1 ip4:203.0.113.0/29 -all").add("nein.de", "TXT", "v=spf1 -all"))


@pytest.mark.parametrize("rec,want", [
    ("v=spf1 -all", "fail"), ("v=spf1 ~all", "softfail"), ("v=spf1 ?all", "neutral"), ("v=spf1", "neutral"),
    ("v=spf1 ip4:203.0.113.5 -all", "pass"), ("v=spf1 ip4:203.0.113.0/24 -all", "pass"), ("v=spf1 ip4:203.0.113.6 -all", "fail"),
    ("v=spf1 a -all", "pass"), ("v=spf1 mx -all", "fail"), ("v=spf1 mx/28 -all", "pass"), ("v=spf1 a:mx.d.de/28 -all", "pass"),
    ("v=spf1 include:ok.de -all", "pass"), ("v=spf1 include:nein.de ~all", "softfail"), ("v=spf1 redirect=ok.de", "pass"),
    ("v=spf1 -ip4:203.0.113.5 +all", "fail"), ("v=spf1 ip6:2001:db8::/32 ip6:2001:db8::1 -all", "fail"), ("V=SPF1 IP4:203.0.113.5 -ALL", "pass"),
    ("v=spf1 exists:ok.de exp=x.de -all", "fail"), ("v=spf1 a/24//64 -all", "pass")])
def test_spf(rec, want):
    assert domains.spf(z(rec), IP, "d.de") == want


@pytest.mark.parametrize("rec", ["v=spf1 include:fehlt.de -all", "v=spf1 ip4:quatsch -all", "v=spf1 blah -all", "v=spf1 include:%{i}.x.de -all",
                                 "v=spf1 include:d.de -all"])
def test_spf_permerror(rec):
    with pytest.raises(domains.PermError):
        domains.spf(z(rec), IP, "d.de")


def test_spf_none_and_temperror():
    assert domains.spf(Zone(), IP, "x.de") == "none"
    with pytest.raises(domains.TempError):
        domains.spf(Zone().add("x.de", "TXT", "kaputt"), IP, "x.de")
    with pytest.raises(domains.PermError):
        domains.spf(Zone().add("x.de", "TXT", "v=spf1 -all", "v=spf1 +all"), IP, "x.de")


def test_dmarc():
    r = Zone().add("_dmarc.firma.de", "TXT", "v=DMARC1; p=reject; sp=quarantine; rua=mailto:x@firma.de")
    assert domains.dmarc(r, "firma.de")["policy"] == "reject"
    assert (domains.dmarc(r, "a.b.firma.de")["policy"], domains.dmarc(r, "a.b.firma.de")["at"]) == ("quarantine", "firma.de")
    assert domains.dmarc(r, "andere.de") == {"policy": ""}


def test_check_and_status(db):
    now = int(time.time())
    db.x("INSERT INTO dkim_seen VALUES('d.de','s1',?,1),('fremd.de','s1',?,1)", (now, now))
    r = z("v=spf1 ip4:203.0.113.5 -all").add("_dmarc.d.de", "TXT", "v=DMARC1; p=none").add("s1._domainkey.d.de", "TXT", "v=DKIM1; k=rsa; p=MIIB" + "A" * 300)
    ips = {1: ("r1", IP), 2: ("r2", "203.0.113.6")}
    out = domains.check(db, r, "d.de", ips)
    assert out["spf"] == {"1": "pass", "2": "fail"} and out["status"] == "bad"
    out = domains.check(db, r, "d.de", {1: ips[1]})
    assert out["status"] == "ok" and out["dkim"] == [{"domain": "d.de", "selector": "s1", "seen": now, "key": True}]
    r.z.pop(("s1._domainkey.d.de", "TXT"))
    assert domains.check(db, r, "d.de", {1: ips[1]})["status"] == "bad"
    db.x("DELETE FROM dkim_seen")
    assert domains.check(db, r, "d.de", {1: ips[1]})["status"] == "warn"
    r.add("d.de", "TXT", "kaputt")
    assert domains.check(db, r, "d.de", ips)["status"] == "unknown"
    assert json.loads(db.one("SELECT result FROM domain_checks")["result"])["status"] == "unknown"


def test_step_checks_due_domains_only(db, cfg, monkeypatch):
    now = int(time.time())
    add_relay(db, "r1.example", public_ip="8.8.8.8")
    for d in ("a.de", "b.de", "box.de", "(bounce)", "[192.0.2.1]"):
        agg(db, now - now % 3600, "sent", 5, sender=d)
    db.set("networkbox_domains", "box.de")
    monkeypatch.setattr(dnsbl, "make_resolver", lambda port: (Zone(), False))
    assert domains.step(cfg, db, now) == 2 and domains.step(cfg, db, now + 60) == 0
    assert domains.step(cfg, db, now + 86401) == 2
    j = domains.listing(db, now)
    assert {i["domain"]: i["result"]["status"] for i in j["items"]} == {"a.de": "bad", "b.de": "bad"} and j["relays"][0]["ip"] == "8.8.8.8"


def test_signatures_are_collected_from_the_log(db):
    pre = "2025-06-15T15:06:40+00:00 lb postfix/cleanup[1]: QQ11QQ: info: header DKIM-Signature: v=1; a=rsa-sha256; d=evil.de; s=x"
    tail = " from c[192.0.2.9]; from=<a@b.de> to=<c@d.de> proto=ESMTP helo=<x>: "
    Ingest(db).process([pre + tail + "dkim d=Firma.DE s=sel1", pre + tail + "dkim d=firma.de s=sel1", pre + tail, pre + tail + "dkim d=a/b s=x"], 1_750_000_000)
    assert [tuple(r) for r in db.q("SELECT domain, selector, count FROM dkim_seen")] == [("firma.de", "sel1", 2)]


def test_api(api, app_env, monkeypatch):
    monkeypatch.setattr(dnsbl, "make_resolver", lambda port: (Zone(), False))
    now = int(time.time())
    agg(app_env.db, now - now % 3600, "sent", 5, sender="a.de")
    j = api.get("/api/domains").json()
    assert j["items"] == [{"domain": "a.de", "count": 5, "ts": None, "result": None}]
    assert api.post("/api/domains/check", json={"domain": "a.de"}).json()["result"]["status"] == "warn"
    assert api.get("/api/domains").json()["items"][0]["result"]["status"] == "warn"
    for bad in ("", "a b", "(bounce)", "nicht-gesehen.de"):
        assert api.post("/api/domains/check", json={"domain": bad}).status_code in (400, 404)
