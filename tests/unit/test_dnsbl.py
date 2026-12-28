import socket

import dns.exception
import dns.resolver
import pytest

from smtplb import dnsbl
from smtplb.dnsbl import _lookup, check_ip, public_ip_of, zones_from_settings

KEY = "abcdefghij0123456789"


class Rdata:
    def __init__(self, text):
        self.text = text

    def to_text(self):
        return self.text


class FakeResolver:
    """table: name -> Liste Antworten (str) oder Exception-Instanz/-Klasse."""

    def __init__(self, table=None, default=None):
        self.table, self.default, self.queries = table or {}, default, []

    def resolve(self, name, rdtype="A"):
        self.queries.append((name, rdtype))
        v = self.table.get(name, self.default)
        if v is None:
            raise dns.resolver.NXDOMAIN()
        if isinstance(v, BaseException) or (isinstance(v, type) and issubclass(v, BaseException)):
            raise v
        return [Rdata(x) for x in v]


# ---------- _lookup ----------
class TestLookup:
    def test_name_is_reversed_ip_plus_zone(self):
        r = FakeResolver()
        _lookup("203.0.113.9", "bl.example.org", r)
        assert r.queries == [("9.113.0.203.bl.example.org", "A")]

    def test_nxdomain_is_clean(self):
        assert _lookup("1.2.3.4", "z.test", FakeResolver()) == "clean"

    def test_noanswer_is_clean(self):
        assert _lookup("1.2.3.4", "z.test", FakeResolver(default=dns.resolver.NoAnswer())) == "clean"

    def test_listed_127_0_0_2(self):
        assert _lookup("1.2.3.4", "z.test", FakeResolver(default=["127.0.0.2"])) == "listed"

    @pytest.mark.parametrize("code", ["127.0.0.4", "127.0.1.2", "127.0.0.255", "127.255.254.1"])
    def test_listed_other_127_codes(self, code):
        assert _lookup("1.2.3.4", "z.test", FakeResolver(default=[code])) == "listed"

    @pytest.mark.parametrize("code", ["127.255.255.254", "127.255.255.252", "127.255.255.255"])
    def test_127_255_255_x_is_error(self, code):
        assert _lookup("1.2.3.4", "z.test", FakeResolver(default=[code])) == "error"

    def test_listed_wins_over_error_code_in_same_answer(self):
        assert _lookup("1.2.3.4", "z.test", FakeResolver(default=["127.255.255.254", "127.0.0.2"])) == "listed"

    def test_non_127_answer_is_error(self):
        # Wildcard-DNS / Captive Portal: 192.0.2.1 darf nicht als "gelistet" gelten
        assert _lookup("1.2.3.4", "z.test", FakeResolver(default=["192.0.2.1"])) == "error"

    def test_empty_answer_set_is_clean(self):
        assert _lookup("1.2.3.4", "z.test", FakeResolver(default=[])) == "clean"

    @pytest.mark.parametrize("exc", [dns.resolver.LifetimeTimeout(), dns.resolver.NoNameservers(),
                                     dns.exception.Timeout(), dns.exception.DNSException("x"),
                                     dns.resolver.YXDOMAIN()])
    def test_resolver_failures_are_errors(self, exc):
        assert _lookup("1.2.3.4", "z.test", FakeResolver(default=exc)) == "error"


# ---------- check_ip ----------
class TestCheckIp:
    def test_mixed_results_keep_zone_order(self):
        r = FakeResolver({"4.3.2.1.a.test": ["127.0.0.2"], "4.3.2.1.b.test": dns.resolver.LifetimeTimeout(),
                          "4.3.2.1.d.test": ["127.0.0.9"], "4.3.2.1.e.test": ["127.255.255.254"]})
        zones = [("a.test", "a.test"), ("b.test", "b.test"), ("c.test", "c.test"), ("d.test", "d.test"),
                 ("e.test", "e.test")]
        assert check_ip("1.2.3.4", zones, r) == {"listed": ["a.test", "d.test"], "errors": ["b.test", "e.test"]}

    def test_display_name_differs_from_query_zone(self):
        r = FakeResolver({f"4.3.2.1.{KEY}.zen.dq.spamhaus.net": ["127.0.0.2"]})
        res = check_ip("1.2.3.4", [("zen.spamhaus.org", f"{KEY}.zen.dq.spamhaus.net")], r)
        assert res == {"listed": ["zen.spamhaus.org"], "errors": []}
        assert all(KEY in q[0] for q in r.queries)

    def test_no_zones(self):
        assert check_ip("1.2.3.4", [], FakeResolver()) == {"listed": [], "errors": []}

    def test_all_clean(self):
        zones = [(f"z{i}.test",) * 2 for i in range(20)]       # mehr als max_workers
        r = FakeResolver()
        assert check_ip("1.2.3.4", zones, r) == {"listed": [], "errors": []}
        assert len(r.queries) == 20

    def test_default_resolver_is_made_from_make_resolver(self, monkeypatch):
        sentinel = FakeResolver(default=["127.0.0.2"])
        seen = []
        monkeypatch.setattr(dnsbl, "make_resolver", lambda port: seen.append(port) or (sentinel, False))
        assert check_ip("1.2.3.4", [("a.test", "a.test")], dns_port=5999)["listed"] == ["a.test"]
        assert seen == [5999]


# ---------- Resolver ----------
class TestResolvers:
    def test_local_resolver_only_asks_local_unbound(self):
        r = dnsbl.local_resolver(5999)
        assert r.nameservers == ["127.0.0.1"] and r.port == 5999

    def test_make_resolver_prefers_local(self, monkeypatch):
        local = FakeResolver(default=["x"])
        monkeypatch.setattr(dnsbl, "local_resolver", lambda port, **kw: local)
        assert dnsbl.make_resolver(5999) == (local, False)
        assert local.queries == [(".", "NS")]

    def test_make_resolver_falls_back_to_system(self, monkeypatch):
        local = FakeResolver(default=dns.resolver.LifetimeTimeout())
        monkeypatch.setattr(dnsbl, "local_resolver", lambda port, **kw: local)

        class Sys:
            timeout = lifetime = None
        monkeypatch.setattr(dnsbl.dns.resolver, "Resolver", Sys)
        r, fb = dnsbl.make_resolver()
        assert isinstance(r, Sys) and fb is True and r.lifetime == 6

    def test_make_resolver_without_system_config(self, monkeypatch):
        local = FakeResolver(default=dns.resolver.LifetimeTimeout())
        monkeypatch.setattr(dnsbl, "local_resolver", lambda port, **kw: local)

        def no_conf():
            raise dns.resolver.NoResolverConfiguration()
        monkeypatch.setattr(dnsbl.dns.resolver, "Resolver", no_conf)
        assert dnsbl.make_resolver() == (local, False)


# ---------- public_ip_of ----------
class TestPublicIp:
    def test_explicit_global_ip_wins_without_dns(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("kein DNS erwartet"))
        assert public_ip_of({"host": "mx.example.net", "public_ip": "8.8.4.4"}) == ("8.8.4.4", "")

    @pytest.mark.parametrize("ip", ["10.1.2.3", "192.168.0.5", "127.0.0.1", "172.16.0.9", "169.254.1.1",
                                    "100.64.0.1", "0.0.0.0"])
    def test_private_ip_rejected_with_note(self, ip):
        got, note = public_ip_of({"host": "mx", "public_ip": ip})
        assert got == "" and ip in note and "öffentliche" in note

    def test_ipv6_not_checked(self):
        assert public_ip_of({"host": "mx", "public_ip": "2001:4860:4860::8888"}) == ("", "nur IPv4 wird geprüft")

    def test_resolves_hostname_when_no_explicit_ip(self, monkeypatch):
        calls = []

        def fake(host, port, family):
            calls.append((host, family))
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        monkeypatch.setattr(socket, "getaddrinfo", fake)
        assert public_ip_of({"host": "mx.example.net", "public_ip": ""}) == ("93.184.216.34", "")
        assert calls == [("mx.example.net", socket.AF_INET)]

    def test_resolved_private_ip_rejected(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo",
                            lambda *a, **k: [(socket.AF_INET, 1, 6, "", ("10.0.0.7", 0))])
        ip, note = public_ip_of({"host": "mx", "public_ip": ""})
        assert ip == "" and "10.0.0.7" in note

    def test_unresolvable(self, monkeypatch):
        def boom(*a, **k):
            raise socket.gaierror(-2, "Name or service not known")
        monkeypatch.setattr(socket, "getaddrinfo", boom)
        assert public_ip_of({"host": "nope.invalid", "public_ip": ""}) == ("", "Hostname nicht auflösbar")

    def test_missing_public_ip_key(self, monkeypatch):
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("8.8.8.8", 0))])
        assert public_ip_of({"host": "mx"}) == ("8.8.8.8", "")


# ---------- zones_from_settings ----------
class TestZones:
    @pytest.fixture
    def zdb(self, db):
        db.set("spamhaus_dqs_key", "")
        return db

    def test_defaults_include_spamhaus_as_normal_zone(self, db):
        zs = zones_from_settings(db)
        assert ("zen.spamhaus.org", "zen.spamhaus.org") in zs
        assert len(zs) >= 5 and all(a == b for a, b in zs)

    def test_plain_list_with_separators_case_and_dupes(self, zdb):
        zdb.set("dnsbl_zones", "A.test,  b.test\nc.test A.test\tB.TEST")
        assert zones_from_settings(zdb) == [("a.test", "a.test"), ("b.test", "b.test"), ("c.test", "c.test")]

    def test_invalid_zones_dropped(self, zdb):
        zdb.set("dnsbl_zones", "ok.test bad!zone -x.test x..y {a}.test $z.test ok2.test")
        got = [z for z, _ in zones_from_settings(zdb)]
        assert "ok.test" in got and "ok2.test" in got
        assert not any(set(z) & set("!{}$") for z in got)
        assert "-x.test" not in got

    def test_empty(self, zdb):
        zdb.set("dnsbl_zones", "")
        assert zones_from_settings(zdb) == []

    def test_dqs_key_rewrites_only_spamhaus_zones(self, zdb):
        zdb.set("dnsbl_zones", "zen.spamhaus.org bl.spamcop.net dbl.spamhaus.org")
        zdb.set("spamhaus_dqs_key", f"  {KEY.upper()} ")
        assert zones_from_settings(zdb) == [
            ("zen.spamhaus.org", f"{KEY}.zen.dq.spamhaus.net"),
            ("bl.spamcop.net", "bl.spamcop.net"),
            ("dbl.spamhaus.org", f"{KEY}.dbl.dq.spamhaus.net"),
        ]

    def test_dqs_key_replaces_not_adds(self, zdb):
        zdb.set("dnsbl_zones", "zen.spamhaus.org")
        zdb.set("spamhaus_dqs_key", KEY)
        assert len(zones_from_settings(zdb)) == 1

    def test_dqs_key_without_spamhaus_zone_adds_nothing(self, zdb):
        zdb.set("dnsbl_zones", "bl.spamcop.net")
        zdb.set("spamhaus_dqs_key", KEY)
        assert zones_from_settings(zdb) == [("bl.spamcop.net", "bl.spamcop.net")]

    @pytest.mark.parametrize("key", ["short", "a" * 65, "abc.def.ghi.jkl", "key with space1", "k" * 10 + "\n.evil.test"])
    def test_invalid_key_ignored(self, zdb, key):
        zdb.set("dnsbl_zones", "zen.spamhaus.org")
        zdb.set("spamhaus_dqs_key", key)
        assert zones_from_settings(zdb) == [("zen.spamhaus.org", "zen.spamhaus.org")]

    def test_lookalike_domain_not_rewritten(self, zdb):
        zdb.set("dnsbl_zones", "notspamhaus.org evil.com.spamhaus.org.attacker.test")
        zdb.set("spamhaus_dqs_key", KEY)
        assert all(a == b for a, b in zones_from_settings(zdb))

    def test_key_never_in_display_name(self, zdb):
        zdb.set("dnsbl_zones", "zen.spamhaus.org")
        zdb.set("spamhaus_dqs_key", KEY)
        assert all(KEY not in name for name, _ in zones_from_settings(zdb))


# ---------- RFC-5782-Testeinträge ----------
class TestSanityCheck:
    ZONES = [("good.test", "good.test"), ("wild.test", "wild.test"), ("dead.test", "dead.test"),
             ("rewrite.test", "rewrite.test"), ("dqs", "key.zen.dq.spamhaus.net")]

    def resolver(self):
        return FakeResolver({
            "2.0.0.127.good.test": ["127.0.0.2"],                       # 1.0.0.127 -> NXDOMAIN
            "2.0.0.127.wild.test": ["127.0.0.2"], "1.0.0.127.wild.test": ["127.0.0.2"],  # listet alles
            "2.0.0.127.dead.test": dns.exception.Timeout(),
            "2.0.0.127.rewrite.test": ["127.255.255.254"],              # Abfrage abgelehnt
            "2.0.0.127.key.zen.dq.spamhaus.net": ["127.0.0.2", "127.0.0.10"],
        })

    def test_bad_zones_reported_by_display_name(self):
        r = self.resolver()
        assert dnsbl.sanity_check(self.ZONES, r) == ["wild.test", "dead.test", "rewrite.test"]
        # je Zone genau zwei Abfragen, Abfragezone (DQS) statt Anzeigename
        assert len(r.queries) == 10
        assert ("1.0.0.127.key.zen.dq.spamhaus.net", "A") in r.queries

    def test_nothing_cached_between_calls(self):
        r = self.resolver()
        dnsbl.sanity_check(self.ZONES, r)
        dnsbl.sanity_check(self.ZONES, r)
        assert len(r.queries) == 20

    def test_no_zones(self):
        assert dnsbl.sanity_check([], FakeResolver()) == []
