import time

import pytest

from conftest import add_relay, audit_actions
from smtplb import history, postfix, web
from smtplb.db import DB
from smtplb.selector import plan, warm_step
from test_web import agg, anon, api, app_env  # noqa: F401  (Fixtures)

DAY = 86400


def rows(db):
    return [(r["relay_id"], r["kind"], r["detail"], r["start"], r["end"])
            for r in db.q("SELECT * FROM relay_history ORDER BY id")]


class TestHistory:
    def test_sync_opens_and_closes(self, db):
        a = add_relay(db, "a.example", active=1, dnsbl_listed='["z1","z2"]')
        history.sync(db, 100)
        history.sync(db, 150)       # nichts geändert
        db.x("UPDATE relays SET active=0, blocked=1, block_reason='x', dnsbl_listed='[\"z2\"]'")
        history.sync(db, 200)
        assert set(rows(db)) == {(a, "active", "", 100, 200), (a, "listed", "z1", 100, 200),
                                 (a, "listed", "z2", 100, None), (a, "blocked", "x", 200, None)}
        db.x("DELETE FROM relays")
        history.sync(db, 300)
        assert not db.q("SELECT 1 FROM relay_history WHERE end IS NULL")

    def test_core_changes_are_recorded(self, core, db, mk_relays):
        ids = mk_relays(2)
        core.reconcile()
        core.block(ids[0], "admin", "Test")
        core.unblock(ids[0], "admin")
        kinds = [(r[0], r[1]) for r in rows(db)]
        assert (ids[0], "active") in kinds and (ids[0], "blocked") in kinds and (ids[1], "active") in kinds

    def test_timeline_clips_and_merges_overlaps(self, db):
        a = add_relay(db, "a.example")
        for z, s, e in (("z1", 50, 200), ("z2", 150, 300), ("alt", 1, 40)):
            db.x("INSERT INTO relay_history(relay_id,kind,detail,start,end) VALUES(?,'listed',?,?,?)", (a, z, s, e))
        t = history.timeline(db, 100, 1000)[0]
        assert t["seconds"]["listed"] == 200 and len(t["items"]) == 2 and t["listings"] == 1

    def test_backfill_from_audit(self, tmp_path):
        p = str(tmp_path / "x" / "s.sqlite")
        db = DB(p)
        a = add_relay(db, "a.example", blocked=1, block_reason="Blacklist: z1, z2", dnsbl_listed='["z1","z2"]')
        add_relay(db, "b.example")
        for ts, act, det in ((10, "aktiviert", "a.example"), (20, "gesperrt", "a.example: Blacklist: z1"),
                             (20, "deaktiviert", "a.example"), (30, "freigegeben", "a.example: nicht mehr gelistet"),
                             (40, "gesperrt", "a.example: Blacklist: z1, z2"), (50, "aktiviert", "weg.example")):
            db.x("INSERT INTO audit(ts,actor,action,detail) VALUES(?,'system',?,?)", (ts, act, det))
        db.x("DELETE FROM settings WHERE key='history_backfill'")
        db.conn.close()
        db = DB(p)
        want = {(a, "active", "", 10, 20), (a, "blocked", "Blacklist: z1", 20, 30), (a, "listed", "z1", 20, 30),
                (a, "blocked", "Blacklist: z1, z2", 40, None), (a, "listed", "z1", 40, None),
                (a, "listed", "z2", 40, None)}
        assert set(rows(db)) == want
        history.sync(db, 60)
        history.backfill(db)
        assert set(rows(db)) == want        # nichts doppelt

    def test_api(self, api, app_env):
        rid = add_relay(app_env.db, "a.example", active=1)
        history.sync(app_env.db)
        j = api.get("/api/history", params={"range": "7d"}).json()
        assert j["relays"][0]["id"] == rid and j["relays"][0]["items"][0]["kind"] == "active"
        assert api.get("/api/history", params={"range": "1h"}).status_code == 400


class TestCulprits:
    H = 1_700_000_000 // 3600 * 3600

    def test_spike_ranks_before_steady_volume(self, db):
        for d in range(1, 8):       # jeden Tag 1000 vom Stammkunden, 10 vom späteren Übeltäter
            agg(db, self.H - d * DAY - 3600, "sent", 1000, sender="stamm.de", relay=2)
            agg(db, self.H - d * DAY - 3600, "sent", 10, sender="gehackt.de", relay=2)
        agg(db, self.H - 8 * DAY, "sent", 1, sender="alt.de", relay=2)      # Daten für den ganzen Vergleich
        agg(db, self.H - 3600, "sent", 1000, sender="stamm.de")
        agg(db, self.H - 3600, "sent", 500, sender="gehackt.de")
        agg(db, self.H - 3600, "bounced", 100, sender="gehackt.de")
        agg(db, self.H - 3600, "deferred", 9999, sender="stamm.de")
        agg(db, self.H - 3600, "sent", 9999, sender="anderes-relay.de", relay=2)
        j = history.culprits(db, 1, self.H, 24)
        top, second = j["domains"]
        assert top["name"] == "gehackt.de" and top["flags"] == ["spike", "bounces"] and top["factor"] > 50
        assert second == {"name": "stamm.de", "total": 1000, "bounced": 0, "usual": 1000.0, "factor": 1.0,
                          "flags": [], "share": 1000 / 1600}
        assert j["total"] == 1600 and j["has_base"]

    def test_without_base_nothing_is_new(self, db):
        agg(db, self.H - 3600, "sent", 500, sender="x.de")
        j = history.culprits(db, 1, self.H, 24)
        assert not j["has_base"] and j["domains"][0]["flags"] == []

    def test_api_checks(self, api, app_env):
        rid = add_relay(app_env.db, "a.example")
        assert api.get("/api/culprits", params={"relay": rid}).json()["total"] == 0
        assert api.get("/api/culprits", params={"relay": 99}).status_code == 404
        for bad in ({"hours": 0}, {"hours": 999}, {"until": -1}, {"until": 10**15}):
            assert api.get("/api/culprits", params={"relay": rid, **bad}).status_code == 400


class TestWarmup:
    @pytest.mark.parametrize("age,want", [(0, 10), (0.74, 10), (0.76, 25), (1.6, 50), (2.3, 75), (3, 100), (99, 100)])
    def test_steps(self, age, want):
        assert warm_step({"warm": 1000}, 3, int(1000 + age * DAY))[0] == want

    def test_off_and_pending(self):
        assert warm_step({"warm": 0}, 3, 5) == (100, None) and warm_step({"warm": 5}, 0, 6) == (100, None)
        assert warm_step({"warm": -1}, 3, 5) == (10, None)

    def test_plan_prefers_rested_standby(self):
        def r(i, **kw):
            return {"id": i, "active": 0, "blocked": 0, "healthy": 1, **kw}
        assert plan([r(1, warm=-1), r(2), r(3), r(4)], 50) == [2, 3]
        assert plan([r(1, warm=-1), r(2)], 100) == [1, 2]

    def test_unblocked_relay_ramps_up(self, core, db, postfix, mk_relays, monkeypatch):
        a, b = mk_relays(2)
        db.set("active_percent", 100)
        core.reconcile()
        core.block(a, "admin", "x")
        core.unblock(a, "admin")
        weights = lambda: {r["id"]: r["weight"] for r in postfix.last}
        assert weights() == {a: 10, b: 100}
        now = time.time()
        for days, want in ((1, 25), (2, 50), (2.5, 75), (3.1, 100)):
            monkeypatch.setattr(time, "time", lambda d=days: now + d * DAY)
            core.reconcile()
            assert weights() == {a: want, b: 100}
        assert [x[1] for x in audit_actions(db)][-1] == "hochgefahren"
        assert db.one("SELECT warm FROM relays WHERE id=?", (a,))["warm"] == 0

    def test_off(self, core, db, postfix, mk_relays):
        a, b = mk_relays(2)
        db.set("active_percent", 100), db.set("warmup_days", 0)
        core.reconcile(), core.block(a, "x", "x"), core.unblock(a, "x")
        assert {r["weight"] for r in postfix.last} == {100}
        assert "fährt hoch" not in [x[1] for x in audit_actions(db)]

    def test_randmap_weights(self, cfg):
        def r(i, w):
            return {"id": i, "host": f"r{i}.example", "port": 25, "active": 1, "blocked": 0, "healthy": 1, "weight": w}
        t = postfix.render_main_cf(cfg, [r(1, 10), r(2, 100)])
        line = next(x for x in t.splitlines() if x.startswith("transport_maps"))
        assert line.count("r1.example") == 1 and line.count("r2.example") == 10
        t = postfix.render_main_cf(cfg, [r(1, 100), r(2, 100)])
        assert next(x for x in t.splitlines() if x.startswith("transport_maps")).count("smtp:") == 2


def test_domain_matcher():
    m = web.domain_matcher(["a.org", "*.b.org"])
    assert [m(d) for d in ("a.org", "x.a.org", "b.org", "x.b.org", "y.x.b.org", "xb.org", "(bounce)")] == [
        True, False, False, True, True, False, False]


def test_wildcard_hides_subdomains(api, app_env):
    now = int(time.time())
    for d in ("a.box.org", "b.box.org", "box.org"):
        agg(app_env.db, now - now % 3600, "sent", 2, sender=d)
    assert api.post("/api/networkbox-domains", json={"add": ["*.Box.org"]}).json()["domains"] == ["*.box.org"]
    j = api.get("/api/stats").json()
    assert [x["name"] for x in j["senders"]] == ["box.org"]
    assert j["networkbox"]["senders"] == {"domains": 2, "total": 4}
    for bad in ("*", "*.", "a.*.org", "**.a.org"):
        assert api.post("/api/networkbox-domains", json={"add": [bad]}).status_code == 400
