import json
import time

import pytest

from conftest import add_relay, audit_actions
from smtplb import dnsbl, health
from smtplb.core import label


def by_id(db, rid):
    return next(r for r in db.relays() if r["id"] == rid)


def active_ids(db):
    return [r["id"] for r in db.relays() if r["active"]]


def actions(db, action=None):
    rows = audit_actions(db)
    return [r for r in rows if action is None or r[1] == action]


def test_label():
    assert label({"host": "a.example", "port": 25}) == "a.example"
    assert label({"host": "a.example", "port": 2525}) == "a.example:2525"


# ---------- reconcile ----------
class TestReconcile:
    def test_activates_half_and_audits(self, core, db, postfix, mk_relays):
        ids = mk_relays(4)
        core.reconcile()
        assert active_ids(db) == ids[:2]
        assert all(by_id(db, i)["active_since"] for i in ids[:2])
        assert all(by_id(db, i)["active_since"] is None for i in ids[2:])
        acts = actions(db, "aktiviert")
        assert [a[2] for a in acts] == ["mx1.example.net", "mx2.example.net"]
        assert all(a[0] == "system" for a in acts)
        assert len(postfix.applied) == 1
        assert [r["active"] for r in postfix.last] == [1, 1, 0, 0]  # apply sieht den neuen Stand

    def test_second_reconcile_is_quiet(self, core, db, postfix, mk_relays):
        mk_relays(4)
        core.reconcile()
        n = len(audit_actions(db))
        since = [r["active_since"] for r in db.relays()]
        core.reconcile()
        assert len(audit_actions(db)) == n
        assert [r["active_since"] for r in db.relays()] == since
        assert len(postfix.applied) == 2  # apply() selbst erkennt unveränderte Config

    def test_no_relays(self, core, postfix):
        core.reconcile()
        assert postfix.applied == [[]]

    def test_port_in_audit_label(self, core, db):
        add_relay(db, "mx.example.net", 2525)
        core.reconcile()
        assert actions(db, "aktiviert")[0][2] == "mx.example.net:2525"

    def test_unhealthy_replaced_and_no_rotation_on_recovery(self, core, db, mk_relays):
        r1, r2, r3, r4 = mk_relays(4)
        core.reconcile()
        db.x("UPDATE relays SET healthy=0 WHERE id=?", (r1,))
        core.reconcile()
        assert active_ids(db) == [r2, r3]
        assert actions(db, "deaktiviert")[0][2] == "mx1.example.net"
        db.x("UPDATE relays SET healthy=1 WHERE id=?", (r1,))
        core.reconcile()
        assert active_ids(db) == [r2, r3]   # r1 ist zurück, kein Rotieren

    def test_percent_change(self, core, db, mk_relays):
        ids = mk_relays(4)
        for pct, want in ((100, 4), (75, 3), (25, 1), (50, 2)):
            db.set("active_percent", pct)
            core.reconcile()
            assert len(active_ids(db)) == want, pct
        # beim Schrumpfen fällt der zuletzt aktivierte weg: 1 ist der älteste und bleibt
        db.set("active_percent", 25)
        core.reconcile()
        assert active_ids(db) == [ids[0]]

    def test_all_blocked_deactivates_everything(self, core, db, postfix, mk_relays):
        mk_relays(3)
        core.reconcile()
        db.x("UPDATE relays SET blocked=1")
        core.reconcile()
        assert active_ids(db) == []
        assert all(r["active_since"] is None for r in db.relays())
        assert all(not r["active"] for r in postfix.last)

    def test_all_unhealthy_unblocked_stays_active(self, core, db, mk_relays):
        mk_relays(4)
        db.x("UPDATE relays SET healthy=0")
        core.reconcile()
        assert len(active_ids(db)) == 2

    def test_relay_deleted_is_dropped(self, core, db, mk_relays):
        ids = mk_relays(2)
        core.reconcile()
        db.x("DELETE FROM relays WHERE id=?", (ids[0],))
        core.reconcile()
        assert active_ids(db) == [ids[1]]


# ---------- block / unblock ----------
class TestBlock:
    def test_block_active_replaces_with_standby(self, core, db, mk_relays):
        r1, r2, r3, r4 = mk_relays(4)
        core.reconcile()
        core.block(r1, "admin", "Wartung")
        r = by_id(db, r1)
        assert (r["blocked"], r["block_reason"], r["block_auto"], r["active"]) == (1, "Wartung", 0, 0)
        assert r["block_until"] is None and r["block_ts"]
        assert active_ids(db) == [r2, r3]
        assert ("admin", "gesperrt", "mx1.example.net: Wartung") in audit_actions(db)

    def test_block_with_until_in_audit_and_stored(self, core, db, mk_relays):
        (r1,) = mk_relays(1)
        until = int(time.time()) + 3600
        core.block(r1, "admin", "x", until=until)
        assert by_id(db, r1)["block_until"] == until
        assert " bis " in actions(db, "gesperrt")[0][2]

    def test_reason_truncated(self, core, db, mk_relays):
        (r1,) = mk_relays(1)
        core.block(r1, "admin", "x" * 1000)
        assert len(by_id(db, r1)["block_reason"]) == 300

    def test_block_auto_flag(self, core, db, mk_relays):
        r1, _ = mk_relays(2)
        core.block(r1, "system", "Blacklist: x", auto=True)
        assert by_id(db, r1)["block_auto"] == 1

    def test_block_unknown_relay(self, core):
        with pytest.raises(KeyError):
            core.block(999, "admin", "x")

    def test_unblock_clears_everything(self, core, db, mk_relays):
        r1, r2 = mk_relays(2)
        core.block(r1, "system", "Blacklist: x", until=int(time.time()) + 999, auto=True)
        core.unblock(r1, "admin", "geklärt")
        r = by_id(db, r1)
        assert (r["blocked"], r["block_reason"], r["block_until"], r["block_auto"], r["block_ts"]) \
            == (0, "", None, 0, None)
        assert ("admin", "freigegeben", "mx1.example.net: geklärt") in audit_actions(db)

    def test_unblock_without_reason_has_plain_label(self, core, db, mk_relays):
        (r1,) = mk_relays(1)
        core.block(r1, "admin", "x")
        core.unblock(r1, "admin")
        assert ("admin", "freigegeben", "mx1.example.net") in audit_actions(db)

    def test_unblock_unknown_relay(self, core):
        with pytest.raises(KeyError):
            core.unblock(42, "admin")

    def test_unblocked_relay_does_not_steal_active_slot(self, core, db, mk_relays):
        r1, r2, r3, r4 = mk_relays(4)
        core.reconcile()
        core.block(r1, "admin", "x")
        core.unblock(r1, "admin")
        assert active_ids(db) == [r2, r3]

    def test_timed_block_expires_on_reconcile(self, core, db, mk_relays):
        r1, r2 = mk_relays(2)
        core.block(r1, "admin", "kurz", until=int(time.time()) + 3600)
        core.reconcile()
        assert by_id(db, r1)["blocked"] == 1  # noch nicht abgelaufen
        db.x("UPDATE relays SET block_until=? WHERE id=?", (int(time.time()) - 1, r1))
        core.reconcile()
        r = by_id(db, r1)
        assert r["blocked"] == 0 and r["block_until"] is None and r["block_reason"] == ""
        assert ("system", "freigegeben", "mx1.example.net: Sperre abgelaufen") in audit_actions(db)

    def test_block_until_equal_now_expires(self, core, db, mk_relays):
        r1, _ = mk_relays(2)
        core.block(r1, "admin", "x")
        db.x("UPDATE relays SET block_until=? WHERE id=?", (int(time.time()), r1))
        core.reconcile()
        assert by_id(db, r1)["blocked"] == 0

    def test_block_without_until_never_expires(self, core, db, mk_relays):
        r1, _ = mk_relays(2)
        core.block(r1, "admin", "x")
        core.reconcile()
        assert by_id(db, r1)["blocked"] == 1

    def test_block_already_in_the_past_expires_immediately(self, core, db, mk_relays):
        # core.block selbst prüft das nicht (web.py tut es); reconcile räumt es dann sofort ab
        r1, _ = mk_relays(2)
        core.block(r1, "admin", "x", until=int(time.time()) - 10)
        assert by_id(db, r1)["blocked"] == 0

    def test_expired_auto_block_is_also_released(self, core, db, mk_relays):
        r1, _ = mk_relays(2)
        core.block(r1, "system", "Blacklist: x", until=int(time.time()) + 100, auto=True)
        db.x("UPDATE relays SET block_until=? WHERE id=?", (int(time.time()) - 1, r1))
        core.reconcile()
        assert by_id(db, r1)["blocked"] == 0 and by_id(db, r1)["block_auto"] == 0


# ---------- check_health ----------
class TestHealth:
    @pytest.fixture
    def script(self, monkeypatch):
        """script[(host)] = Liste von (ok, msg, ip); wird pro probe() abgearbeitet."""
        calls = []
        state = {}

        def fake(host, port, helo, timeout=10.0, deadline=None, protocols="all"):
            calls.append((host, port, helo, protocols))
            seq = state[host]
            return seq.pop(0) if len(seq) > 1 else seq[0]
        monkeypatch.setattr(health, "probe", fake)
        fake.calls, fake.state = calls, state
        return fake

    OK = (True, "ok", "192.0.2.1", 0)
    BAD = (False, "Connection refused", "", 0)

    def test_probe_args(self, core, db, mk_relays, script):
        add_relay(db, "mx.example.net", 2525)
        script.state["mx.example.net"] = [self.OK]
        core.check_health()
        core.cfg.inet_protocols = "ipv6"             # im Dashboard geändert: die nächste Prüfung benutzt es
        core.check_health()
        assert script.calls == [("mx.example.net", 2525, "relay.example.org", "all"),
                                ("mx.example.net", 2525, "relay.example.org", "ipv6")]

    def test_one_failure_is_not_enough(self, core, db, mk_relays, script):
        (r1, _) = mk_relays(2)
        script.state.update({"mx1.example.net": [self.BAD, self.OK], "mx2.example.net": [self.OK]})
        assert core.check_health() is False
        r = by_id(db, r1)
        assert (r["healthy"], r["health_fails"], r["health_msg"]) == (1, 1, "Connection refused")

    def test_two_consecutive_failures_mark_down_and_replace(self, core, db, mk_relays, script):
        r1, r2, r3, r4 = mk_relays(4)
        core.reconcile()
        script.state.update({"mx1.example.net": [self.BAD], "mx2.example.net": [self.OK],
                             "mx3.example.net": [self.OK], "mx4.example.net": [self.OK]})
        assert core.check_health() is False
        assert core.check_health() is True
        assert by_id(db, r1)["healthy"] == 0
        assert active_ids(db) == [r2, r3]
        assert ("system", "nicht erreichbar", "mx1.example.net: Connection refused") in audit_actions(db)

    def test_interleaved_success_resets_failures(self, core, db, mk_relays, script):
        (r1,) = mk_relays(1)
        script.state["mx1.example.net"] = [self.BAD, self.OK, self.BAD, self.OK, self.BAD]
        for _ in range(5):
            core.check_health()
        assert by_id(db, r1)["healthy"] == 1
        assert actions(db, "nicht erreichbar") == []

    def test_recovery_needs_two_successes(self, core, db, mk_relays, script):
        (r1,) = mk_relays(1)
        db.x("UPDATE relays SET healthy=0, health_fails=5, health_ts=1 WHERE id=?", (r1,))
        script.state["mx1.example.net"] = [self.OK, self.BAD, self.OK, self.OK]
        core.check_health()                       # ok  -> noch down
        assert by_id(db, r1)["healthy"] == 0
        core.check_health()                       # bad -> Zähler zurück
        core.check_health()                       # ok  -> 1 Erfolg
        assert by_id(db, r1)["healthy"] == 0
        assert core.check_health() is True        # ok  -> 2 Erfolge in Folge
        assert by_id(db, r1)["healthy"] == 1
        assert len(actions(db, "wieder erreichbar")) == 1

    def test_failing_while_down_stays_down_without_extra_audit(self, core, db, mk_relays, script):
        (r1,) = mk_relays(1)
        script.state["mx1.example.net"] = [self.BAD]
        for _ in range(5):
            core.check_health()
        assert by_id(db, r1)["healthy"] == 0
        assert len(actions(db, "nicht erreichbar")) == 1

    def test_last_ip_kept_when_probe_returns_none(self, core, db, mk_relays, script):
        (r1,) = mk_relays(1)
        script.state["mx1.example.net"] = [self.OK, self.BAD]
        core.check_health()
        assert by_id(db, r1)["last_ip"] == "192.0.2.1"
        core.check_health()
        assert by_id(db, r1)["last_ip"] == "192.0.2.1"

    def test_health_ts_set(self, core, db, mk_relays, script):
        (r1,) = mk_relays(1)
        script.state["mx1.example.net"] = [self.OK]
        core.check_health()
        assert abs(by_id(db, r1)["health_ts"] - time.time()) < 5

    def test_relay_deleted_during_probe_is_skipped(self, core, db, mk_relays, monkeypatch):
        (r1, r2) = mk_relays(2)

        def fake(host, port, helo, **kw):
            db.x("DELETE FROM relays WHERE id=?", (r1,))
            return True, "ok", "", 0
        monkeypatch.setattr(health, "probe", fake)
        core.check_health()
        assert [r["id"] for r in db.relays()] == [r2]


# ---------- check_dnsbl ----------
class TestDnsbl:
    @pytest.fixture
    def env(self, core, db, monkeypatch):
        db.set("dnsbl_zones", "z1.test z2.test")
        db.set("spamhaus_dqs_key", "")
        e = type("E", (), {})()
        e.results = {}          # ip -> {"listed": [...], "errors": [...]}
        e.checked = []
        e.core, e.db = core, db

        def public_ip_of(relay):
            return relay["public_ip"], "" if relay["public_ip"] else "keine IP"

        def check_ip(ip, zones, *a, **kw):
            e.checked.append(ip)
            e.resolvers.append((a, kw))
            return e.results.get(ip, {"listed": [], "errors": []})
        e.resolvers = []
        e.fallback = False
        e.sentinel = object()
        e.make_resolver_calls = []

        def make_resolver(*a, **kw):
            e.make_resolver_calls.append(a)
            return e.sentinel, e.fallback
        monkeypatch.setattr(dnsbl, "public_ip_of", public_ip_of)
        monkeypatch.setattr(dnsbl, "check_ip", check_ip)
        monkeypatch.setattr(dnsbl, "make_resolver", make_resolver)   # kein Netzwerk im Test
        e.bad = []                  # Zonen, die den RFC-5782-Test nicht bestehen
        e.sanity_calls = []

        def sanity_check(zones, resolver):
            e.sanity_calls.append([z[0] for z in zones])
            return list(e.bad)
        monkeypatch.setattr(dnsbl, "sanity_check", sanity_check)

        def relays(n, healthy=True):
            ids = [add_relay(db, f"mx{i}.example.net", public_ip=f"198.51.100.{i}",
                             healthy=int(healthy), health_ts=1) for i in range(1, n + 1)]
            core.reconcile()
            return ids
        e.relays = relays
        return e

    @staticmethod
    def listed(*names):
        return {"listed": list(names), "errors": []}

    def test_auto_block_at_threshold_1(self, env):
        r1, r2, r3, r4 = env.relays(4)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        r = by_id(env.db, r1)
        assert (r["blocked"], r["block_auto"], r["block_reason"]) == (1, 1, "Blacklist: z1.test")
        assert r["dnsbl_listed"] == ["z1.test"]
        assert "198.51.100.1" in r["dnsbl_note"]
        assert active_ids(env.db) == [r2, r3]
        assert ("system", "gesperrt", "mx1.example.net: Blacklist: z1.test") in audit_actions(env.db)
        assert all(not by_id(env.db, i)["blocked"] for i in (r2, r3, r4))

    def test_threshold_2_needs_two_listings(self, env):
        r1, r2 = env.relays(2)
        env.db.set("dnsbl_threshold", 2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 0
        assert by_id(env.db, r1)["dnsbl_listed"] == ["z1.test"]
        env.results["198.51.100.1"] = self.listed("z1.test", "z2.test")
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 1
        assert by_id(env.db, r1)["block_reason"] == "Blacklist: z1.test, z2.test"

    def test_threshold_zero_behaves_like_one(self, env):
        r1, _ = env.relays(2)
        env.db.set("dnsbl_threshold", 0)
        env.core.check_dnsbl()                      # nichts gelistet -> darf nicht sperren
        assert by_id(env.db, r1)["blocked"] == 0

    def test_never_blocks_last_available_relay(self, env):
        r1, r2 = env.relays(2)
        env.db.x("UPDATE relays SET blocked=1, block_reason='manuell' WHERE id=?", (r2,))
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        r = by_id(env.db, r1)
        assert r["blocked"] == 0
        assert r["dnsbl_listed"] == ["z1.test"]  # Status wird trotzdem angezeigt

    def test_unhealthy_others_do_not_count_as_available(self, env):
        r1, r2 = env.relays(2)
        env.db.x("UPDATE relays SET healthy=0 WHERE id=?", (r2,))
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 0

    def test_single_relay_never_blocked(self, env):
        (r1,) = env.relays(1)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 0

    def test_all_listed_leaves_exactly_one_available(self, env):
        ids = env.relays(3)
        for i in (1, 2, 3):
            env.results[f"198.51.100.{i}"] = self.listed("z1.test")
        env.core.check_dnsbl()
        blocked = [r["id"] for r in env.db.relays() if r["blocked"]]
        assert len(blocked) == 2
        assert active_ids(env.db) == [ids[2]]

    def test_auto_unblock_when_clean_again(self, env):
        r1, r2 = env.relays(2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 1
        env.results["198.51.100.1"] = self.listed()
        env.core.check_dnsbl()
        r = by_id(env.db, r1)
        assert r["blocked"] == 0 and r["block_auto"] == 0 and r["dnsbl_listed"] == []
        assert ("system", "freigegeben", "mx1.example.net: nicht mehr gelistet") in audit_actions(env.db)

    def test_no_auto_unblock_when_all_zones_errored(self, env):
        r1, r2 = env.relays(2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        env.results["198.51.100.1"] = {"listed": [], "errors": ["z1.test", "z2.test"]}
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 1
        assert "keine Antwort von: z1.test, z2.test" in by_id(env.db, r1)["dnsbl_note"]

    def test_auto_unblock_with_partial_errors(self, env):
        r1, r2 = env.relays(2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        env.results["198.51.100.1"] = {"listed": [], "errors": ["z2.test"]}
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 0

    def test_manual_block_untouched(self, env):
        r1, r2 = env.relays(2)
        env.core.block(r1, "admin", "Wartung")
        env.core.check_dnsbl()      # sauber
        assert by_id(env.db, r1)["blocked"] == 1 and by_id(env.db, r1)["block_auto"] == 0
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()      # gelistet: bleibt manuell gesperrt, Grund bleibt
        r = by_id(env.db, r1)
        assert (r["blocked"], r["block_auto"], r["block_reason"]) == (1, 0, "Wartung")

    def test_timed_manual_block_untouched_by_dnsbl(self, env):
        r1, _ = env.relays(2)
        env.core.block(r1, "admin", "x", until=int(time.time()) + 1000)
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 1

    def test_disabled(self, env):
        r1, _ = env.relays(2)
        env.db.set("dnsbl_enabled", 0)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        assert env.checked == []
        assert by_id(env.db, r1)["blocked"] == 0
        assert by_id(env.db, r1)["dnsbl_ts"] is None

    def test_auto_block_disabled_only_records(self, env):
        r1, _ = env.relays(2)
        env.db.set("dnsbl_auto_block", 0)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        r = by_id(env.db, r1)
        assert r["blocked"] == 0 and r["dnsbl_listed"] == ["z1.test"] and r["dnsbl_ts"]

    @pytest.mark.parametrize("setting,value,why", [
        ("dnsbl_auto_block", 0, "automatische Sperre ausgeschaltet"),
        ("dnsbl_enabled", 0, "Blacklist-Prüfung ausgeschaltet"),
        ("dnsbl_zones", "", "keine Blacklists konfiguriert"),
    ])
    def test_switching_automation_off_releases_auto_blocks(self, env, setting, value, why):
        r1, r2, r3 = env.relays(3)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        env.core.block(r2, "admin", "Wartung")
        assert by_id(env.db, r1)["block_auto"] == 1
        env.db.set(setting, value)
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 0
        assert by_id(env.db, r2)["blocked"] == 1             # manuelle Sperre bleibt
        assert actions(env.db, "freigegeben") == [("system", "freigegeben", f"mx1.example.net: {why}")]
        env.core.check_dnsbl()                              # kein zweiter Protokolleintrag
        assert len(actions(env.db, "freigegeben")) == 1

    def test_unresolvable_ip_records_note_and_skips_lookup(self, env):
        add_relay(env.db, "nopub.example.net")          # ohne public_ip
        env.core.check_dnsbl()
        r = env.db.relays()[0]
        assert env.checked == []
        assert r["dnsbl_listed"] == [] and r["dnsbl_note"] == "keine IP" and r["dnsbl_ts"]

    def test_no_zones_configured(self, env):
        r1, _ = env.relays(2)
        env.db.set("dnsbl_zones", "")
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        assert env.checked == []
        assert by_id(env.db, r1)["dnsbl_note"] == "keine Listen konfiguriert"

    def test_uses_local_resolver_on_configured_port(self, env):
        env.core.cfg.dns_port = 5999
        env.relays(2)
        env.core.check_dnsbl()
        assert env.make_resolver_calls == [(5999,)]       # genau einmal pro Lauf, nicht pro Relay
        assert all(a and a[0] is env.sentinel for a, _ in env.resolvers)

    def test_resolver_fallback_is_noted_not_fatal(self, env):
        r1, _ = env.relays(2)
        env.fallback = True
        env.core.check_dnsbl()
        assert "System-Resolver" in by_id(env.db, r1)["dnsbl_note"]

    def test_stale_listing_cleared_when_clean(self, env):
        r1, _ = env.relays(2)
        env.db.set("dnsbl_auto_block", 0)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        env.results["198.51.100.1"] = self.listed()
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["dnsbl_listed"] == []


# ---------- Wartung ----------
def test_maintenance_loop_prunes_old_rows(core, db, postfix):
    now = int(time.time())
    old, fresh = now - 200 * 86400, now - 3600
    db.x("INSERT INTO agg_hour VALUES(?,1,'a','b','sent',1,1)", (old,))
    db.x("INSERT INTO agg_hour VALUES(?,1,'a','b','sent',1,1)", (fresh,))
    db.x("INSERT INTO agg_client VALUES(?, 'c','u','sent',1)", (old,))
    db.x("INSERT INTO agg_addr VALUES(?,'rcpt','b','x@b',1,'sent',1), (?,'rcpt','b','x@b',1,'sent',1)", (old, fresh))
    db.x("INSERT INTO agg_reject VALUES(?,'other','smtp','c',1), (?,'other','smtp','c',1)", (old, fresh))
    db.x("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,"
         "sasl_user,detail) VALUES(?,'q','a','b',1,'sent','2.0.0',0,0,'','','')", (now - 30 * 86400,))
    db.x("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,"
         "sasl_user,detail) VALUES(?,'q','a','b',1,'sent','2.0.0',0,0,'','','')", (fresh,))
    db.x("INSERT INTO sessions(token, expires) VALUES('old', ?)", (now - 5,))
    db.x("INSERT INTO sessions(token, expires) VALUES('live', ?)", (now + 500,))
    db.x("INSERT INTO queue_meta(qid,ts) VALUES('stale', ?)", (now - 9 * 86400,))
    postfix.rotate_log = core.stop_event.set  # eine Runde, dann Schluss
    core.maintenance_loop()
    assert [r["hour"] for r in db.q("SELECT hour FROM agg_hour")] == [fresh]
    assert db.q("SELECT * FROM agg_client") == []
    assert [r["hour"] for r in db.q("SELECT hour FROM agg_addr")] == [fresh]
    assert [r["hour"] for r in db.q("SELECT hour FROM agg_reject")] == [fresh]
    assert [r["ts"] for r in db.q("SELECT ts FROM deliveries")] == [fresh]
    assert [r["token"] for r in db.q("SELECT token FROM sessions")] == ["live"]
    assert db.q("SELECT * FROM queue_meta") == []


# ---------- Blacklist: Fehler, Testeintrag, Übersteuerung ----------
class TestDnsblRobustness:
    env = TestDnsbl.env
    listed = TestDnsbl.listed

    def test_dns_error_keeps_previous_listing_and_block(self, env):
        r1, r2 = env.relays(2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 1
        # z1 antwortet nicht, z2 sauber: alter Stand von z1 gilt weiter -> keine Freigabe
        env.results["198.51.100.1"] = {"listed": [], "errors": ["z1.test"]}
        env.core.check_dnsbl()
        r = by_id(env.db, r1)
        assert r["blocked"] == 1 and r["dnsbl_listed"] == ["z1.test"]
        assert actions(env.db, "freigegeben") == []
        env.results["198.51.100.1"] = self.listed()          # z1 wieder erreichbar und sauber
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 0 and by_id(env.db, r1)["dnsbl_listed"] == []

    def test_dns_error_does_not_invent_listing(self, env):
        r1, _ = env.relays(2)
        env.results["198.51.100.1"] = {"listed": ["z2.test"], "errors": ["z1.test"]}
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["dnsbl_listed"] == ["z2.test"]

    def test_effective_listing_counts_towards_threshold(self, env):
        r1, _ = env.relays(2)
        env.db.set("dnsbl_threshold", 2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        env.results["198.51.100.1"] = {"listed": ["z2.test"], "errors": ["z1.test"]}
        env.core.check_dnsbl()
        r = by_id(env.db, r1)
        assert r["dnsbl_listed"] == ["z1.test", "z2.test"] and r["blocked"] == 1

    def test_failed_sanity_check_zone_counts_as_error(self, env):
        r1, r2 = env.relays(2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 1
        # z2 beantwortet plötzlich alles mit 127.0.0.2 (Wildcard): darf nicht alle sperren
        env.bad = ["z2.test"]
        env.results["198.51.100.1"] = self.listed("z1.test", "z2.test")
        env.results["198.51.100.2"] = self.listed("z2.test")
        env.core.check_dnsbl()
        assert by_id(env.db, r2)["blocked"] == 0 and by_id(env.db, r2)["dnsbl_listed"] == []
        assert by_id(env.db, r1)["dnsbl_listed"] == ["z1.test"]
        assert "Testeintrag" in by_id(env.db, r2)["dnsbl_note"] and "z2.test" in by_id(env.db, r2)["dnsbl_note"]
        assert env.sanity_calls[-1] == ["z1.test", "z2.test"]
        # alle Zonen kaputt: nichts wird freigegeben
        env.bad = ["z1.test", "z2.test"]
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 1 and by_id(env.db, r1)["dnsbl_listed"] == ["z1.test"]

    def test_others_must_have_been_probed(self, env):
        r1, r2 = env.relays(2)
        env.db.x("UPDATE relays SET health_ts=NULL WHERE id=?", (r2,))   # neu, noch nie geprüft
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 0

    def test_manual_unblock_overrides_until_listing_changes(self, env):
        r1, r2 = env.relays(2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        env.core.unblock(r1, "admin", manual=True)
        r = by_id(env.db, r1)
        assert r["blocked"] == 0 and r["dnsbl_ignore"] == ["z1.test"]
        assert actions(env.db, "Auto-Sperre übersteuert")[0][0] == "admin"
        env.core.check_dnsbl()                               # gleiche Listung: bleibt frei
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 0
        env.results["198.51.100.1"] = self.listed("z1.test", "z2.test")   # neue Liste dazu
        env.core.check_dnsbl()
        r = by_id(env.db, r1)
        assert r["blocked"] == 1 and r["block_auto"] == 1 and r["dnsbl_ignore"] == []
        assert ("system", "Übersteuerung beendet", "mx1.example.net: zusätzlich gelistet auf z2.test") \
            in audit_actions(env.db)

    def test_override_ends_when_delisted(self, env):
        r1, r2 = env.relays(2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        env.core.unblock(r1, "admin", manual=True)
        env.results["198.51.100.1"] = self.listed()
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["dnsbl_ignore"] == []
        assert ("system", "Übersteuerung beendet", "mx1.example.net: nicht mehr gelistet") in audit_actions(env.db)
        env.results["198.51.100.1"] = self.listed("z1.test")             # später wieder gelistet
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 1

    def test_override_survives_dns_error(self, env):
        r1, r2 = env.relays(2)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        env.core.unblock(r1, "admin", manual=True)
        env.results["198.51.100.1"] = {"listed": [], "errors": ["z1.test"]}
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["dnsbl_ignore"] == ["z1.test"] and by_id(env.db, r1)["blocked"] == 0

    def test_system_unblock_and_unlisted_manual_unblock_set_no_override(self, env):
        r1, r2 = env.relays(2)
        env.core.block(r1, "admin", "Wartung")
        env.core.unblock(r1, "admin", manual=True)
        assert by_id(env.db, r1)["dnsbl_ignore"] == []
        assert actions(env.db, "Auto-Sperre übersteuert") == []

    def test_expired_timed_block_becomes_auto_block_when_listed(self, env):
        r1, r2 = env.relays(2)
        env.core.block(r1, "admin", "Wartung", until=int(time.time()) + 100)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()                               # gelistet, aber manuell gesperrt
        env.db.x("UPDATE relays SET block_until=? WHERE id=?", (int(time.time()) - 1, r1))
        env.core.reconcile()
        r = by_id(env.db, r1)
        assert (r["blocked"], r["block_auto"], r["block_until"], r["block_reason"]) == \
            (1, 1, None, "Blacklist: z1.test")
        assert actions(env.db, "freigegeben") == []
        assert any("jetzt automatisch gesperrt" in a[2] for a in actions(env.db, "gesperrt"))
        env.results["198.51.100.1"] = self.listed()          # später sauber -> Automatik gibt frei
        env.core.check_dnsbl()
        assert by_id(env.db, r1)["blocked"] == 0

    @pytest.mark.parametrize("setting,value", [("dnsbl_auto_block", 0), ("dnsbl_enabled", 0),
                                               ("dnsbl_threshold", 2), ("dnsbl_zones", "")])
    def test_expired_timed_block_released_when_automation_would_not_block(self, env, setting, value):
        r1, r2 = env.relays(2)
        env.core.block(r1, "admin", "Wartung", until=int(time.time()) + 100)
        env.results["198.51.100.1"] = self.listed("z1.test")
        env.core.check_dnsbl()
        env.db.set(setting, value)
        env.db.x("UPDATE relays SET block_until=? WHERE id=?", (int(time.time()) - 1, r1))
        env.core.reconcile()
        assert by_id(env.db, r1)["blocked"] == 0
        assert ("system", "freigegeben", "mx1.example.net: Sperre abgelaufen") in audit_actions(env.db)


# ---------- Erreichbarkeit: neue Relays, SIZE ----------
class TestHealthNewRelays:
    def test_first_probe_decides_for_new_relay(self, core, db, monkeypatch):
        r1 = add_relay(db, "new.example.net", healthy=0)
        r2 = add_relay(db, "typo.example.net", healthy=0)
        res = {"new.example.net": (True, "ok", "192.0.2.5", 0), "typo.example.net": (False, "Name unbekannt", "", 0)}
        monkeypatch.setattr(health, "probe", lambda h, p, helo, **kw: res[h])
        core.check_health()
        assert by_id(db, r1)["healthy"] == 1 and by_id(db, r1)["health_ts"]
        assert by_id(db, r2)["healthy"] == 0
        assert ("system", "nicht erreichbar", "typo.example.net: Name unbekannt") in audit_actions(db)
        assert actions(db, "wieder erreichbar") == []
        # danach gilt wieder die Regel "zwei in Folge"
        res["typo.example.net"] = (True, "ok", "192.0.2.6", 0)
        core.check_health()
        assert by_id(db, r2)["healthy"] == 0
        core.check_health()
        assert by_id(db, r2)["healthy"] == 1

    def test_only_probes_given_relays(self, core, db, monkeypatch):
        ids = [add_relay(db, f"mx{i}.example.net") for i in range(3)]
        seen = []
        monkeypatch.setattr(health, "probe",
                            lambda h, p, helo, **kw: seen.append(h) or (True, "ok", "", 0))
        core.check_health(only=[ids[1]])
        assert seen == ["mx1.example.net"]
        assert by_id(db, ids[0])["health_ts"] is None

    def test_size_stored_and_kept_on_failure(self, core, db, monkeypatch):
        r1 = add_relay(db, "mx.example.net")
        res = [(True, "ok", "192.0.2.1", 10485760)]
        monkeypatch.setattr(health, "probe", lambda *a, **k: res[0])
        core.check_health()
        assert by_id(db, r1)["size_limit"] == 10485760
        res[0] = (False, "timeout", "", 0)
        core.check_health()
        assert by_id(db, r1)["size_limit"] == 10485760      # letzter bekannter Wert bleibt
        res[0] = (True, "ok", "192.0.2.1", 0)                # Relay kündigt kein Limit mehr an
        core.check_health()
        assert by_id(db, r1)["size_limit"] == 0

    def test_edited_during_probe_is_skipped(self, core, db, monkeypatch):
        r1 = add_relay(db, "old.example.net")

        def fake(*a, **k):
            db.x("UPDATE relays SET host='new.example.net', healthy=0, health_ts=NULL WHERE id=?", (r1,))
            return True, "ok", "192.0.2.1", 0
        monkeypatch.setattr(health, "probe", fake)
        core.check_health()
        r = by_id(db, r1)
        assert r["healthy"] == 0 and r["health_ts"] is None   # Ergebnis gehörte zum alten Host


def test_reconcile_passes_relay_tls(core, db, postfix, mk_relays):
    mk_relays(2)
    core.reconcile()
    assert postfix.tls[-1] == "may"
    db.set("relay_tls", "verify")
    core.reconcile()
    assert postfix.tls[-1] == "verify"


def test_fallback_to_auto_blocked_when_last_free_relay_goes_down(core, db, mk_relays):
    r1, r2, r3 = mk_relays(3)
    core.reconcile()
    core.block(r1, "system", "Blacklist: z", auto=True)
    core.block(r2, "admin", "Wartung")
    assert active_ids(db) == [r3]
    db.x("UPDATE relays SET healthy=0 WHERE id=?", (r3,))
    core.reconcile()
    assert active_ids(db) == [r1]                    # gelistet, aber erreichbar; nie das manuell gesperrte
    db.x("UPDATE relays SET healthy=1 WHERE id=?", (r3,))
    core.reconcile()
    assert active_ids(db) == [r3]
