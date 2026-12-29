import calendar
import json
import os
import re
import stat
import time
import types

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from conftest import add_relay, audit_actions
from smtplb import __version__, auth, dnsbl, health, web
from smtplb.core import Core
from smtplb.web import INT_SETTINGS, create_app

PASSWORD = "correct-horse-battery"
HDR = {"X-Requested-With": "smtplb"}
# die beiden /api/agent/-Pfade prüfen Code bzw. Schlüssel des Agenten selbst (test_agents.py)
PUBLIC = {"/api/health", "/api/me", "/api/login", "/api/logout", "/api/agent/pair", "/api/agent/report"}
HOSTILE_HOSTS = ["a b", "a{b}", "a,b", "a\nb", "a$b", "a;b", "", " ", "-a", "a/b", "a:b", "ä.de", "a" * 300,
                 "a..b\n.", "a'b", "a\"b"]


@pytest.fixture
def app_env(cfg, db, postfix, tmp_path, monkeypatch):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html>dashboard</html>")
    (static / "app.js").write_text("console.log(1)")
    monkeypatch.setattr(web, "STATIC", str(static))
    os.makedirs(cfg.run_dir, exist_ok=True)
    core = Core(cfg, db, postfix)
    auth.set_admin_password(db, PASSWORD)
    app = create_app(cfg, db, core)
    probed = []
    app.state.probe_soon = probed.append      # keine echte SMTP-Prüfung im Test
    env = types.SimpleNamespace(cfg=cfg, db=db, core=core, postfix=postfix, app=app, static=static,
                                probed=probed)
    return env


@pytest.fixture
def anon(app_env):
    return TestClient(app_env.app)


@pytest.fixture
def api(app_env):
    """Angemeldeter Client mit CSRF-Header."""
    c = TestClient(app_env.app)
    tok = auth.create_session(app_env.db)
    c.cookies.set(web.COOKIE, tok)
    c.headers.update(HDR)
    return c


@pytest.fixture
def relay_ids(app_env):
    return [add_relay(app_env.db, f"mx{i}.example.net", public_ip=f"198.51.100.{i}") for i in range(1, 5)]


def client_from(app, ip):
    """TestClient mit anderer Absender-IP (scope["client"])."""
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = dict(scope, client=(ip, 4711))
        await app(scope, receive, send)
    return TestClient(wrapped)


# ---------- Zugriffsschutz ----------
def concrete(path):
    return re.sub(r"\{(\w+)\}", lambda m: "1" if m[1] != "name" else "x", path)


def api_routes(app):
    for r in app.routes:
        if isinstance(r, APIRoute) and r.path.startswith("/api/"):
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                yield m, r.path


def test_route_inventory_not_empty(app_env):
    paths = {p for _, p in api_routes(app_env.app)}
    assert {"/api/overview", "/api/relays", "/api/stats", "/api/settings", "/api/smtp-users"} <= paths
    assert len(list(api_routes(app_env.app))) >= 20


def test_every_protected_endpoint_returns_401_when_anonymous(app_env, anon):
    checked = 0
    for method, path in api_routes(app_env.app):
        if path in PUBLIC:
            continue
        r = anon.request(method, concrete(path), json={}, headers=HDR)
        assert r.status_code == 401, (method, path, r.status_code)
        checked += 1
    assert checked >= 15


def test_anonymous_without_csrf_header_still_401_not_403(app_env, anon):
    for method, path in api_routes(app_env.app):
        if path not in PUBLIC and method != "GET":
            assert anon.request(method, concrete(path), json={}).status_code == 401, (method, path)


def test_public_endpoints_open(anon):
    assert anon.get("/api/health").json() == {"ok": True, "app": "smtplb", "version": __version__,
                                              "hostname": "relay.example.org", "settings_in_db": True}
    me = anon.get("/api/me").json()
    # Benutzername erst nach der Anmeldung
    assert me["authenticated"] is False and me["password_set"] is True and me["user"] is None


def test_me_shows_user_when_authenticated(api):
    me = api.get("/api/me").json()
    assert me["authenticated"] is True and me["user"] == "admin"


def test_garbage_and_expired_cookies_are_401(app_env, anon):
    anon.cookies.set(web.COOKIE, "garbage")
    assert anon.get("/api/overview").status_code == 401
    tok = auth.create_session(app_env.db)
    app_env.db.x("UPDATE sessions SET expires=?", (int(time.time()) - 1,))
    c2 = TestClient(app_env.app)
    c2.cookies.set(web.COOKIE, tok)
    assert c2.get("/api/overview").status_code == 401


def test_mutating_requests_need_csrf_header(app_env, relay_ids):
    bad_headers = [{}, {"X-Requested-With": "XMLHttpRequest"}, {"X-Requested-With": ""}]
    c = TestClient(app_env.app)
    c.cookies.set(web.COOKIE, auth.create_session(app_env.db))
    n = 0
    for method, path in api_routes(app_env.app):
        if path in PUBLIC or method == "GET":
            continue
        for h in bad_headers:
            r = c.request(method, concrete(path), json={}, headers=h)
            assert r.status_code == 403, (method, path, h, r.status_code)
            n += 1
    assert n >= 30
    assert len(app_env.db.relays()) == 4          # nichts wurde verändert
    assert app_env.db.q("SELECT * FROM smtp_users") == []


def test_get_requests_do_not_need_csrf_header(app_env):
    c = TestClient(app_env.app)
    c.cookies.set(web.COOKIE, auth.create_session(app_env.db))
    assert c.get("/api/overview").status_code == 200


def test_security_headers(api, anon):
    r = api.get("/api/overview")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["referrer-policy"] == "no-referrer"
    assert anon.get("/").headers["x-frame-options"] == "DENY"


# ---------- Login ----------
class TestLogin:
    def login(self, c, pw=PASSWORD, user="admin", **kw):
        return c.post("/api/login", json={"username": user, "password": pw}, **kw)

    def test_success_sets_session_cookie(self, anon, app_env):
        r = self.login(anon)
        assert r.status_code == 200 and r.json() == {"ok": True}
        sc = r.headers["set-cookie"].lower()
        assert web.COOKIE in sc and "httponly" in sc and "samesite=strict" in sc and "path=/" in sc
        assert "secure" not in sc                      # über http
        assert anon.get("/api/me").json()["authenticated"] is True
        assert ("admin", "angemeldet", "testclient") in audit_actions(app_env.db)

    def test_secure_flag_behind_https_proxy(self, anon):
        r = self.login(anon, headers={"X-Forwarded-Proto": "https"})
        assert "secure" in r.headers["set-cookie"].lower()

    @pytest.mark.parametrize("user,pw", [("admin", "wrong"), ("root", PASSWORD), ("", ""), ("admin", "")])
    def test_wrong_credentials(self, anon, app_env, user, pw):
        r = self.login(anon, pw, user)
        assert r.status_code == 401
        assert web.COOKIE not in r.headers.get("set-cookie", "")
        assert any(a[1] == "Anmeldung fehlgeschlagen" for a in audit_actions(app_env.db))

    def test_missing_fields_and_non_dict(self, anon):
        assert anon.post("/api/login", json={}).status_code == 401
        assert anon.post("/api/login", json=["x"]).status_code == 422

    def test_no_password_set_means_no_login(self, app_env, anon):
        app_env.db.x("DELETE FROM settings WHERE key='admin_hash'")
        assert self.login(anon, "").status_code == 401
        assert self.login(anon, "anything").status_code == 401
        assert anon.get("/api/me").json()["password_set"] is False

    def test_lockout_after_five_failures(self, anon):
        for _ in range(5):
            assert self.login(anon, "wrong").status_code == 401
        r = self.login(anon, PASSWORD)           # richtig, aber gesperrt
        assert r.status_code == 429
        assert anon.get("/api/me").json()["authenticated"] is False

    def test_four_failures_then_success_resets_counter(self, anon):
        for _ in range(4):
            self.login(anon, "wrong")
        assert self.login(anon).status_code == 200
        for _ in range(4):
            assert self.login(anon, "wrong").status_code == 401
        assert self.login(anon).status_code == 200

    def test_lockout_is_per_ip_with_trusted_proxy(self, app_env):
        app_env.cfg.trusted_proxies = ["10.0.0.5"]
        anon = client_from(app_env.app, "10.0.0.5")
        for _ in range(5):
            anon.post("/api/login", json={"username": "admin", "password": "x"},
                      headers={"X-Forwarded-For": "203.0.113.1"})
        assert anon.post("/api/login", json={"username": "admin", "password": PASSWORD},
                         headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 429
        assert anon.post("/api/login", json={"username": "admin", "password": PASSWORD},
                         headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 200

    def test_trusted_proxy_uses_last_forwarded_entry(self, app_env):
        # Der Proxy hängt die echte Client-IP hinten an; was der Client vorne mitschickt, zählt nicht
        app_env.cfg.trusted_proxies = ["10.0.0.5"]
        anon = client_from(app_env.app, "10.0.0.5")
        for i in range(5):
            anon.post("/api/login", json={"username": "admin", "password": "x"},
                      headers={"X-Forwarded-For": f"6.6.6.{i}, 203.0.113.1"})
        r = anon.post("/api/login", json={"username": "admin", "password": PASSWORD},
                      headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.1"})
        assert r.status_code == 429

    def test_forwarded_header_ignored_from_untrusted_peer(self, app_env, anon):
        assert app_env.cfg.trusted_proxies == []
        for i in range(5):
            anon.post("/api/login", json={"username": "admin", "password": "x"},
                      headers={"X-Forwarded-For": f"10.9.9.{i}"})
        r = anon.post("/api/login", json={"username": "admin", "password": PASSWORD},
                      headers={"X-Forwarded-For": "10.9.9.200"})
        assert r.status_code == 429          # Spoofing von XFF umgeht die Sperre nicht

    def test_trusted_proxies_accept_cidr(self, app_env):
        app_env.cfg.trusted_proxies = ["172.18.0.0/16", "fd00::/8"]
        for peer in ("172.18.3.4", "fd00::1", "::ffff:172.18.0.9"):
            auth._fails.clear()
            c = client_from(app_env.app, peer)
            c.post("/api/login", json={"username": "admin", "password": "x"},
                   headers={"X-Forwarded-For": "203.0.113.7"})
            assert set(auth._fails) == {"203.0.113.7"}, peer

    def test_untrusted_peer_and_bad_forwarded_value(self, app_env, caplog):
        app_env.cfg.trusted_proxies = ["172.18.0.0/16"]
        c = client_from(app_env.app, "172.19.0.1")           # knapp daneben
        with caplog.at_level("WARNING", logger="smtplb.web"):
            for _ in range(3):
                c.post("/api/login", json={"username": "admin", "password": "x"},
                       headers={"X-Forwarded-For": "203.0.113.7"})
        assert set(auth._fails) == {"172.19.0.1"}
        warnings = [r for r in caplog.records if "vertrauten Proxys" in r.getMessage()]
        assert len(warnings) == 1                                          # einmal, nicht pro Anfrage
        auth._fails.clear()
        c = client_from(app_env.app, "172.18.0.2")
        c.post("/api/login", json={"username": "admin", "password": "x"},
               headers={"X-Forwarded-For": "kein-ip%eth0"})
        assert set(auth._fails) == {"172.18.0.2"}                          # ungültig -> Proxy-IP

    def test_attempt_counted_before_verification(self, app_env, anon, monkeypatch):
        """Parallele Fehlversuche: nie mehr als MAX_FAILS Passwortprüfungen pro IP."""
        import threading
        verified, gate = [], threading.Event()
        real = auth.verify_admin

        def slow(db, pw, h=None):
            verified.append(pw)
            gate.wait(5)
            return real(db, pw)
        monkeypatch.setattr(auth, "verify_admin", slow)
        codes = []
        ths = [threading.Thread(target=lambda: codes.append(self.login(TestClient(app_env.app), "wrong").status_code))
               for _ in range(20)]
        for t in ths:
            t.start()
        time.sleep(1.0)
        gate.set()
        for t in ths:
            t.join(10)
        assert len(verified) == auth.MAX_FAILS
        assert sorted(codes) == [401] * 5 + [429] * 15

    def test_argon2_verifications_are_bounded(self, app_env, monkeypatch):
        import threading
        active, peak, lock = [0], [0], threading.Lock()

        class SlowPH:
            def verify(self, h, pw):
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                time.sleep(0.2)
                with lock:
                    active[0] -= 1
                return False
        monkeypatch.setattr(auth, "_ph", SlowPH())
        ths = [threading.Thread(target=auth.verify_admin, args=(app_env.db, "x")) for _ in range(8)]
        for t in ths:
            t.start()
        for t in ths:
            t.join(10)
        assert peak[0] == auth.MAX_PARALLEL_VERIFY

    def test_session_has_absolute_lifetime(self, app_env, monkeypatch):
        tok = auth.create_session(app_env.db)
        t0 = time.time()
        # alle 11 Stunden benutzt: gleitet weiter, aber nie über 7 Tage hinaus
        for h in range(11, 7 * 24, 11):
            monkeypatch.setattr(auth.time, "time", lambda h=h: t0 + h * 3600)
            assert auth.check_session(app_env.db, tok), h
        exp = app_env.db.one("SELECT expires, created FROM sessions")
        assert exp["expires"] <= exp["created"] + auth.SESSION_MAX
        monkeypatch.setattr(auth.time, "time", lambda: t0 + auth.SESSION_MAX + 1)
        assert not auth.check_session(app_env.db, tok)

    def test_logout_invalidates_session(self, api):
        assert api.get("/api/me").json()["authenticated"] is True
        r = api.post("/api/logout")
        assert r.status_code == 200
        assert TestClient(api.app).get("/api/me").json()["authenticated"] is False
        api.cookies.clear()
        assert api.get("/api/overview").status_code == 401

    def test_logout_drops_server_side_session(self, app_env, api):
        tok = api.cookies.get(web.COOKIE)
        api.post("/api/logout")
        assert not auth.check_session(app_env.db, tok)

    def test_session_cookie_value_is_not_the_stored_value(self, app_env, anon):
        self.login(anon)
        tok = anon.cookies.get(web.COOKIE)
        assert tok and tok not in [r["token"] for r in app_env.db.q("SELECT token FROM sessions")]


class TestPassword:
    def test_change(self, app_env, api):
        r = api.post("/api/password", json={"current": PASSWORD, "new": "another-long-password"})
        assert r.status_code == 200
        assert api.get("/api/overview").status_code == 401           # Sitzungen weg
        c = TestClient(app_env.app)
        assert c.post("/api/login", json={"username": "admin", "password": PASSWORD}).status_code == 401
        assert c.post("/api/login", json={"username": "admin", "password": "another-long-password"}).status_code == 200

    def test_wrong_current(self, api):
        r = api.post("/api/password", json={"current": "nope", "new": "another-long-password"})
        assert r.status_code == 400
        assert api.get("/api/overview").status_code == 200

    def test_new_too_short(self, api, app_env):
        r = api.post("/api/password", json={"current": PASSWORD, "new": "short"})
        assert r.status_code == 400 and "10" in r.json()["detail"]
        assert auth.verify_admin(app_env.db, PASSWORD)

    def test_missing_fields(self, api):
        assert api.post("/api/password", json={}).status_code == 400


# ---------- Relays ----------
class TestRelays:
    def test_add_normalizes_and_reconciles(self, api, app_env):
        r = api.post("/api/relays", json={"host": " MX.Example.NET ", "port": "2525", "public_ip": "2001:0db8::1"})
        assert r.status_code == 200
        (row,) = app_env.db.relays()
        assert (row["host"], row["port"], row["public_ip"], row["active"]) == ("mx.example.net", 2525, "2001:db8::1", 1)
        assert ("admin", "Relay angelegt", "mx.example.net:2525") in audit_actions(app_env.db)
        assert app_env.postfix.applied
        assert app_env.core.wake_dnsbl.is_set()

    def test_add_defaults(self, api, app_env):
        api.post("/api/relays", json={"host": "mx.example.net"})
        row = app_env.db.relays()[0]
        assert (row["port"], row["public_ip"]) == (25, "")

    @pytest.mark.parametrize("host", HOSTILE_HOSTS)
    def test_add_rejects_hostile_host(self, api, app_env, host):
        r = api.post("/api/relays", json={"host": host})
        assert r.status_code == 400, repr(host)
        assert app_env.db.relays() == []

    def test_add_missing_host(self, api):
        assert api.post("/api/relays", json={}).status_code == 400

    def test_add_null_host_rejected(self, api, app_env):
        assert api.post("/api/relays", json={"host": None}).status_code == 400
        assert app_env.db.relays() == []

    @pytest.mark.parametrize("port", [0, -1, 65536, 99999, "abc", "", None, [], {}, "25; evil"])
    def test_add_rejects_bad_port(self, api, app_env, port):
        r = api.post("/api/relays", json={"host": "mx.example.net", "port": port})
        assert r.status_code == 400, repr(port)
        assert app_env.db.relays() == []

    @pytest.mark.parametrize("port,ok", [(1, True), (65535, True), ("587", True)])
    def test_add_port_bounds(self, api, port, ok):
        assert (api.post("/api/relays", json={"host": "mx.example.net", "port": port}).status_code == 200) is ok

    @pytest.mark.parametrize("ip", ["1.2.3", "1.2.3.256", "abc", "1.2.3.4/24", "1.2.3.4 ", "1.2.3.4;x", "::g"])
    def test_add_rejects_bad_ip(self, api, app_env, ip):
        r = api.post("/api/relays", json={"host": "mx.example.net", "public_ip": ip})
        if ip == "1.2.3.4 ":                 # Leerraum wird abgeschnitten
            assert r.status_code == 200
        else:
            assert r.status_code == 400, ip
            assert app_env.db.relays() == []

    def test_duplicate_is_409(self, api, app_env):
        assert api.post("/api/relays", json={"host": "mx.example.net"}).status_code == 200
        assert api.post("/api/relays", json={"host": "MX.example.net", "port": 25}).status_code == 409
        assert api.post("/api/relays", json={"host": "mx.example.net", "port": "25"}).status_code == 409
        assert api.post("/api/relays", json={"host": "mx.example.net", "port": 26}).status_code == 200
        assert len(app_env.db.relays()) == 2

    def test_edit(self, api, app_env, relay_ids):
        r = api.put(f"/api/relays/{relay_ids[0]}", json={"host": "new.example.net", "port": 587, "public_ip": "8.8.8.8"})
        assert r.status_code == 200
        row = app_env.db.relays()[0]
        assert (row["host"], row["port"], row["public_ip"]) == ("new.example.net", 587, "8.8.8.8")
        assert any(a[1] == "Relay geändert" for a in audit_actions(app_env.db))

    def test_edit_to_duplicate_409_keeps_row(self, api, app_env, relay_ids):
        r = api.put(f"/api/relays/{relay_ids[0]}", json={"host": "mx2.example.net"})
        assert r.status_code == 409
        assert app_env.db.relays()[0]["host"] == "mx1.example.net"

    def test_edit_validation_and_404(self, api, relay_ids):
        assert api.put(f"/api/relays/{relay_ids[0]}", json={"host": "a b"}).status_code == 400
        assert api.put("/api/relays/999", json={"host": "x.example.net"}).status_code == 404
        assert api.put("/api/relays/abc", json={"host": "x.example.net"}).status_code == 422

    def test_edit_same_values_ok(self, api, relay_ids):
        assert api.put(f"/api/relays/{relay_ids[0]}", json={"host": "mx1.example.net", "public_ip": "198.51.100.1"}).status_code == 200

    def test_delete(self, api, app_env, relay_ids):
        app_env.core.reconcile()
        first_active = [r["id"] for r in app_env.db.relays() if r["active"]]
        assert api.delete(f"/api/relays/{first_active[0]}").status_code == 200
        assert len(app_env.db.relays()) == 3
        assert len([r for r in app_env.db.relays() if r["active"]]) == 2       # 50 % von 3 -> 2
        assert api.delete(f"/api/relays/{first_active[0]}").status_code == 404
        assert any(a[1] == "Relay gelöscht" for a in audit_actions(app_env.db))

    def test_block_and_unblock(self, api, app_env, relay_ids):
        app_env.core.reconcile()
        r = api.post(f"/api/relays/{relay_ids[0]}/block", json={"reason": "  Wartung  "})
        assert r.status_code == 200
        row = app_env.db.relays()[0]
        assert (row["blocked"], row["block_reason"], row["block_auto"], row["block_until"], row["active"]) == (1, "Wartung", 0, None, 0)
        assert api.post(f"/api/relays/{relay_ids[0]}/unblock").status_code == 200
        assert app_env.db.relays()[0]["blocked"] == 0
        assert ("admin", "gesperrt", "mx1.example.net: Wartung") in audit_actions(app_env.db)

    def test_block_null_reason_gets_default(self, api, app_env, relay_ids):
        api.post(f"/api/relays/{relay_ids[0]}/block", json={"reason": None})
        assert app_env.db.relays()[0]["block_reason"] == "manuell gesperrt"

    def test_block_default_reason(self, api, app_env, relay_ids):
        api.post(f"/api/relays/{relay_ids[0]}/block", json={})
        assert app_env.db.relays()[0]["block_reason"] == "manuell gesperrt"
        api.post(f"/api/relays/{relay_ids[1]}/block", json={"reason": "   "})
        assert app_env.db.relays()[1]["block_reason"] == "manuell gesperrt"

    def test_block_until_future(self, api, app_env, relay_ids):
        until = int(time.time()) + 3600
        assert api.post(f"/api/relays/{relay_ids[0]}/block", json={"until": until}).status_code == 200
        assert app_env.db.relays()[0]["block_until"] == until
        assert api.post(f"/api/relays/{relay_ids[1]}/block", json={"until": str(until)}).status_code == 200
        assert app_env.db.relays()[1]["block_until"] == until
        assert api.post(f"/api/relays/{relay_ids[2]}/block", json={"until": None}).status_code == 200
        assert app_env.db.relays()[2]["block_until"] is None

    @pytest.mark.parametrize("delta", [-1, -3600, 0])
    def test_block_until_not_in_future_is_400(self, api, app_env, relay_ids, delta):
        r = api.post(f"/api/relays/{relay_ids[0]}/block", json={"until": int(time.time()) + delta})
        assert r.status_code == 400
        assert app_env.db.relays()[0]["blocked"] == 0

    @pytest.mark.parametrize("until", ["tomorrow", "", [], {}, "1e3x"])
    def test_block_until_garbage_is_400(self, api, relay_ids, until):
        assert api.post(f"/api/relays/{relay_ids[0]}/block", json={"until": until}).status_code == 400

    def test_block_unknown_404(self, api):
        assert api.post("/api/relays/99/block", json={}).status_code == 404
        assert api.post("/api/relays/99/unblock").status_code == 404

    def test_block_all_relays_leaves_nothing_active(self, api, app_env, relay_ids):
        for rid in relay_ids:
            api.post(f"/api/relays/{rid}/block", json={})
        assert not any(r["active"] for r in app_env.db.relays())
        assert "static:" in __import__("smtplb.postfix", fromlist=["x"]).render_main_cf(
            app_env.cfg, app_env.postfix.last)

    def test_check_endpoint(self, api, app_env, relay_ids, monkeypatch):
        monkeypatch.setattr(health, "probe", lambda h, p, helo, **kw: (True, "ok", "198.51.100.77", 0))
        assert api.post("/api/check").status_code == 200
        assert app_env.db.relays()[0]["last_ip"] == "198.51.100.77"
        assert app_env.core.wake_dnsbl.is_set()


# ---------- Übersicht ----------
class TestOverview:
    def seed(self, db, relay_id, status, n, age=60, **kw):
        now = int(time.time())
        for i in range(n):
            db.x("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,"
                 "sasl_user,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (now - age, f"Q{relay_id}{status}{i}", "a.org", "b.org", relay_id, status, "2.0.0", 0, 0, "", "",
                  kw.get("detail", "")))

    def test_empty(self, api):
        j = api.get("/api/overview").json()
        assert j["relays"] == [] and j["total_h1"] == 0 and j["target_active"] == 0 and j["queue"] == 0

    def test_shares_sum_to_one(self, api, app_env, relay_ids):
        app_env.core.reconcile()
        r1, r2, r3, r4 = relay_ids
        self.seed(app_env.db, r1, "sent", 3)
        self.seed(app_env.db, r2, "sent", 1)
        self.seed(app_env.db, r3, "sent", 3, age=7200)           # nur h24
        self.seed(app_env.db, r4, "deferred", 5)                 # zählt nicht in die Verteilung
        self.seed(app_env.db, 0, "sent", 50)                     # unbekanntes Relay zählt nicht
        j = api.get("/api/overview").json()
        by = {r["id"]: r for r in j["relays"]}
        assert j["total_h1"] == 4 and j["total_h24"] == 7
        assert by[r1]["share_h1"] == pytest.approx(0.75) and by[r2]["share_h1"] == pytest.approx(0.25)
        assert sum(r["share_h1"] for r in j["relays"]) == pytest.approx(1)
        assert sum(r["share_h24"] for r in j["relays"]) == pytest.approx(1)
        assert by[r3]["share_h1"] == 0 and by[r3]["share_h24"] == pytest.approx(3 / 7)
        assert by[r4]["h1"] == {"deferred": 5}
        assert by[r1]["h24"] == {"sent": 3}

    def test_shares_zero_without_sent(self, api, app_env, relay_ids):
        self.seed(app_env.db, relay_ids[0], "deferred", 2)
        j = api.get("/api/overview").json()
        assert all(r["share_h1"] == 0 and r["share_h24"] == 0 for r in j["relays"])

    def test_states_target_and_extras(self, api, app_env, relay_ids, postfix):
        postfix.queue_count_value = 7
        app_env.core.reconcile()
        app_env.core.block(relay_ids[0], "admin", "x")
        app_env.db.x("UPDATE relays SET healthy=0, health_msg='refused' WHERE id=?", (relay_ids[3],))
        app_env.core.reconcile()
        now = int(time.time())
        for t, n in ((now, 2), (now - 3 * 86400, 1)):        # genaue Zahl aus agg_reject, nicht aus den Detailzeilen
            app_env.db.x("INSERT INTO agg_reject VALUES(?,'other','smtp','10.0.0.1',?)", (t - t % 3600, n))
        self.seed(app_env.db, 0, "rejected", 1)
        j = api.get("/api/overview").json()
        states = {r["id"]: r["state"] for r in j["relays"]}
        assert states[relay_ids[0]] == "blocked" and states[relay_ids[3]] == "down"
        assert set(states.values()) <= {"blocked", "down", "active", "standby"}
        assert sum(1 for s in states.values() if s == "active") == 2
        assert j["queue"] == 7 and j["target_active"] == 2 and j["active_percent"] == 50
        assert j["rejected_h24"] == 2 and j["dnsbl_enabled"] is True
        blocked = next(r for r in j["relays"] if r["state"] == "blocked")
        assert blocked["block_reason"] == "x" and blocked["block_auto"] is False

    def test_last_error(self, api, app_env, relay_ids):
        self.seed(app_env.db, relay_ids[0], "sent", 1)
        j = api.get("/api/overview").json()
        assert j["relays"][0]["last_error"] is None
        self.seed(app_env.db, relay_ids[0], "bounced", 1, detail="550 nope")
        j = api.get("/api/overview").json()
        assert j["relays"][0]["last_error"]["detail"] == "550 nope"

    def test_label_for_nondefault_port(self, api, app_env):
        add_relay(app_env.db, "mx.example.net", 2525)
        assert api.get("/api/overview").json()["relays"][0]["label"] == "mx.example.net:2525"


# ---------- Statistik ----------
def berlin(y, mo, d, h=0, mi=0):
    """Lokale Zeit Europe/Berlin (per POSIX-TZ gesetzt) -> Epoch."""
    return int(time.mktime((y, mo, d, h, mi, 0, 0, 0, -1)))


@pytest.fixture
def berlin_tz(monkeypatch):
    monkeypatch.setenv("TZ", "CET-1CEST,M3.5.0,M10.5.0/3")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def freeze(monkeypatch, now):
    monkeypatch.setattr(web, "time", types.SimpleNamespace(time=lambda: now, localtime=time.localtime,
                                                           mktime=time.mktime))


def agg(db, hour, status="sent", count=1, relay=1, sender="a.org", rcpt="b.org", bytes_=0):
    db.x("INSERT INTO agg_hour VALUES(?,?,?,?,?,?,?)", (hour, relay, sender, rcpt, status, count, bytes_))


def bucket(j, t):
    return next(b for b in j["timeline"] if b["t"] == t)


class TestStats:
    NOW = calendar.timegm((2024, 5, 15, 12, 30, 0))          # 14:30 CEST

    @pytest.fixture(autouse=True)
    def clock(self, berlin_tz, monkeypatch):
        freeze(monkeypatch, self.NOW)

    @pytest.mark.parametrize("rng,n,bucket_kind", [("24h", 24, "hour"), ("7d", 168, "hour"),
                                                   ("30d", 30, "day"), ("90d", 90, "day")])
    def test_bucket_counts(self, api, rng, n, bucket_kind):
        j = api.get("/api/stats", params={"range": rng}).json()
        assert j["range"] == rng and j["bucket"] == bucket_kind and len(j["timeline"]) == n
        ts = [b["t"] for b in j["timeline"]]
        assert ts == sorted(set(ts)) and j["since"] == ts[0]
        assert all(set(b) == {"t", "sent", "deferred", "bounced", "rejected"} for b in j["timeline"])
        assert j["totals"] == {"sent": 0, "deferred": 0, "bounced": 0, "rejected": 0, "bytes": 0}

    def test_default_range_is_24h(self, api):
        assert len(api.get("/api/stats").json()["timeline"]) == 24

    @pytest.mark.parametrize("rng", ["1h", "", "365d", "24H", "7 d"])
    def test_invalid_range(self, api, rng):
        assert api.get("/api/stats", params={"range": rng}).status_code == 400

    def test_hourly_buckets_align_to_full_hours_and_cover_now(self, api):
        j = api.get("/api/stats", params={"range": "24h"}).json()
        ts = [b["t"] for b in j["timeline"]]
        assert all(t % 3600 == 0 for t in ts)
        assert ts[-1] == self.NOW - self.NOW % 3600          # aktuelle Stunde ist der letzte Eimer
        assert all(b - a == 3600 for a, b in zip(ts, ts[1:]))
        assert j["until"] == ts[-1] + 3600

    def test_hourly_totals_and_bucket_assignment(self, api, app_env):
        cur = self.NOW - self.NOW % 3600
        agg(app_env.db, cur, "sent", 5, bytes_=1000)
        agg(app_env.db, cur, "sent", 2, relay=2, sender="c.org", bytes_=500)
        agg(app_env.db, cur, "deferred", 3)
        agg(app_env.db, cur - 3600, "bounced", 4)
        agg(app_env.db, cur - 3600, "rejected", 1, relay=0)
        first = cur - 23 * 3600
        agg(app_env.db, first, "sent", 7)
        agg(app_env.db, first - 3600, "sent", 100)           # außerhalb -> ignoriert
        j = api.get("/api/stats", params={"range": "24h"}).json()
        assert bucket(j, cur)["sent"] == 7 and bucket(j, cur)["deferred"] == 3
        assert bucket(j, cur - 3600)["bounced"] == 4 and bucket(j, cur - 3600)["rejected"] == 1
        assert bucket(j, first)["sent"] == 7
        assert j["timeline"][0]["t"] == first
        assert j["totals"] == {"sent": 14, "deferred": 3, "bounced": 4, "rejected": 1, "bytes": 1500}
        assert sum(b["sent"] for b in j["timeline"]) == j["totals"]["sent"]

    def test_7d_hourly(self, api, app_env):
        cur = self.NOW - self.NOW % 3600
        agg(app_env.db, cur - 6 * 86400 - 3600 * 12, "sent", 9)    # innerhalb der 168 h
        agg(app_env.db, cur - 8 * 86400, "sent", 50)                # außerhalb
        j = api.get("/api/stats", params={"range": "7d"}).json()
        assert j["totals"]["sent"] == 9 and len(j["timeline"]) == 168

    def test_daily_bucket_boundaries_use_local_midnight(self, api, app_env):
        today0 = berlin(2024, 5, 15)
        yday0 = berlin(2024, 5, 14)
        agg(app_env.db, today0, "sent", 2)               # 00:00 lokal heute -> heute
        agg(app_env.db, today0 - 3600, "sent", 3)        # 23:00 gestern -> gestern
        agg(app_env.db, today0 + 13 * 3600, "sent", 1)   # 13:00 heute -> heute
        agg(app_env.db, yday0, "deferred", 4)            # genau gestern 00:00
        j = api.get("/api/stats", params={"range": "30d"}).json()
        assert j["bucket"] == "day"
        assert j["timeline"][-1]["t"] == today0 and j["timeline"][-2]["t"] == yday0
        assert bucket(j, today0)["sent"] == 3
        assert bucket(j, yday0)["sent"] == 3 and bucket(j, yday0)["deferred"] == 4
        assert j["until"] == berlin(2024, 5, 16)
        assert j["since"] == berlin(2024, 4, 16)
        assert j["totals"]["sent"] == 6

    def test_daily_first_bucket_and_cutoff(self, api, app_env):
        first = berlin(2024, 4, 16)
        agg(app_env.db, first, "sent", 1)
        agg(app_env.db, first - 3600, "sent", 99)         # Tag davor: raus
        j = api.get("/api/stats", params={"range": "30d"}).json()
        assert bucket(j, first)["sent"] == 1 and j["totals"]["sent"] == 1

    def test_90d_daily(self, api, app_env):
        agg(app_env.db, berlin(2024, 2, 17, 5), "sent", 4)       # 88 Tage zurück -> erster/zweiter Eimer
        j = api.get("/api/stats", params={"range": "90d"}).json()
        assert len(j["timeline"]) == 90 and j["totals"]["sent"] == 4
        assert sum(b["sent"] for b in j["timeline"]) == 4
        assert j["timeline"][0]["t"] == berlin(2024, 2, 16)
        assert bucket(j, berlin(2024, 2, 17))["sent"] == 4

    def test_daily_across_dst_change(self, api, app_env, monkeypatch):
        now = calendar.timegm((2024, 4, 5, 10, 0, 0))
        freeze(monkeypatch, now)
        d_before, d_switch, d_after = berlin(2024, 3, 30), berlin(2024, 3, 31), berlin(2024, 4, 1)
        assert d_after - d_switch == 23 * 3600                       # Sommerzeit-Tag ist 23 h lang
        agg(app_env.db, d_switch, "sent", 1)                         # 00:00 lokal
        agg(app_env.db, d_switch + 22 * 3600, "sent", 2)             # 22:00 lokal (letzte Stunde des Tages)
        agg(app_env.db, d_after, "sent", 4)
        agg(app_env.db, d_switch - 3600, "sent", 8)                  # 23:00 am 30.3.
        j = api.get("/api/stats", params={"range": "30d"}).json()
        assert len(j["timeline"]) == 30
        assert len({b["t"] for b in j["timeline"]}) == 30
        assert bucket(j, d_switch)["sent"] == 3 and bucket(j, d_after)["sent"] == 4
        assert bucket(j, d_before)["sent"] == 8

    def test_relay_filter(self, api, app_env):
        cur = self.NOW - self.NOW % 3600
        agg(app_env.db, cur, "sent", 5, relay=1, bytes_=10)
        agg(app_env.db, cur, "sent", 2, relay=2, bytes_=20)
        j = api.get("/api/stats", params={"range": "24h", "relay": 2}).json()
        assert j["totals"]["sent"] == 2 and j["totals"]["bytes"] == 20
        assert j["relays"] == [] and j["clients"] == []
        assert bucket(j, cur)["sent"] == 2
        j0 = api.get("/api/stats", params={"range": "24h", "relay": 0}).json()
        assert j0["totals"]["sent"] == 0
        assert api.get("/api/stats", params={"relay": "x"}).status_code == 422

    def test_top_lists_relays_clients(self, api, app_env):
        cur = self.NOW - self.NOW % 3600
        add_relay(app_env.db, "mx1.example.net")                      # id 1
        agg(app_env.db, cur, "sent", 5, relay=1, sender="s1.org", rcpt="r1.org")
        agg(app_env.db, cur, "deferred", 1, relay=1, sender="s1.org", rcpt="r1.org")
        agg(app_env.db, cur, "sent", 9, relay=77, sender="s2.org", rcpt="r1.org")   # gelöschtes Relay
        agg(app_env.db, cur, "rejected", 3, relay=0, sender="s3.org", rcpt="r3.org")
        app_env.db.x("INSERT INTO agg_client VALUES(?,?,?,?,?)", (cur, "10.0.0.1", "alice", "sent", 4))
        app_env.db.x("INSERT INTO agg_client VALUES(?,?,?,?,?)", (cur, "10.0.0.1", "bob", "sent", 2))
        app_env.db.x("INSERT INTO agg_client VALUES(?,?,?,?,?)", (cur, "10.0.0.2", "", "rejected", 7))
        app_env.db.x("INSERT INTO agg_client VALUES(?,?,?,?,?)", (cur - 100 * 86400, "old", "", "sent", 99))
        j = api.get("/api/stats", params={"range": "24h"}).json()
        assert [s["name"] for s in j["senders"]] == ["s2.org", "s1.org", "s3.org"]
        assert j["senders"][1] == {"name": "s1.org", "sent": 5, "deferred": 1, "bounced": 0, "rejected": 0, "total": 6}
        assert j["recipients"][0]["name"] == "r1.org" and j["recipients"][0]["total"] == 15
        rel = {r["id"]: r for r in j["relays"]}
        assert set(rel) == {1, 77}                                    # Relay 0 (abgelehnt) nicht dabei
        assert rel[1]["name"] == "mx1.example.net" and rel[77]["name"] == "gelöschtes Relay"
        assert rel[1]["sent"] == 5 and rel[1]["total"] == 6
        cl = {(c["name"], c["sasl_user"]): c for c in j["clients"]}
        assert set(cl) == {("10.0.0.1", "alice"), ("10.0.0.1", "bob"), ("10.0.0.2", "")}
        assert cl[("10.0.0.2", "")]["rejected"] == 7
        assert j["clients"][0]["name"] == "10.0.0.2"                  # absteigend nach total

    def test_top_lists_limited_to_15(self, api, app_env):
        cur = self.NOW - self.NOW % 3600
        for i in range(20):
            agg(app_env.db, cur, "sent", i + 1, sender=f"s{i:02d}.org")
        j = api.get("/api/stats", params={"range": "24h"}).json()
        assert len(j["senders"]) == 15 and j["senders"][0]["name"] == "s19.org"

    def test_unknown_status_ignored_in_timeline(self, api, app_env):
        cur = self.NOW - self.NOW % 3600
        agg(app_env.db, cur, "weird", 5)
        j = api.get("/api/stats", params={"range": "24h"}).json()
        assert j["totals"]["sent"] == 0 and bucket(j, cur) == {"t": cur, "sent": 0, "deferred": 0, "bounced": 0, "rejected": 0}


# ---------- Zustellungen ----------
class TestDeliveries:
    @pytest.fixture
    def rows(self, app_env):
        db = app_env.db
        add_relay(db, "mx1.example.net")        # id 1
        add_relay(db, "mx2.example.net", 2525)  # id 2
        now = int(time.time())
        data = [
            ("Q000001", "abc.example", "gmail.com", 1, "sent", "192.0.2.1", "alice@x.org"),
            ("Q000002", "axc.example", "gmx.de", 2, "deferred", "192.0.2.2", ""),
            ("Q000003", "a_c.example", "web.de", 1, "bounced", "192.0.2.3", "bob"),
            ("Q000004", "evil.org", "100%.example", 0, "rejected", "192.0.2.4", ""),
            ("Q000005", "Upper.Example", "gmail.com", 2, "sent", "192.0.2.5", ""),
        ]
        for i, (qid, s, r, rid, st, cl, sasl) in enumerate(data):
            db.x("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,"
                 "sasl_user,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (now - i, qid, s, r, rid, st, "2.0.0", 0, 0, cl, sasl, ""))
        return app_env

    def qids(self, api, **params):
        r = api.get("/api/deliveries", params=params)
        assert r.status_code == 200, r.text
        return [i["qid"] for i in r.json()["items"]]

    def test_newest_first_and_relay_names(self, api, rows):
        j = api.get("/api/deliveries").json()
        assert [i["qid"] for i in j["items"]] == ["Q000005", "Q000004", "Q000003", "Q000002", "Q000001"]
        names = {i["qid"]: i["relay"] for i in j["items"]}
        assert names == {"Q000001": "mx1.example.net", "Q000002": "mx2.example.net:2525", "Q000003": "mx1.example.net",
                         "Q000004": "", "Q000005": "mx2.example.net:2525"}
        assert j["detail_retention_days"] == 14

    @pytest.mark.parametrize("status,want", [
        ("sent", {"Q000001", "Q000005"}), ("deferred", {"Q000002"}), ("bounced", {"Q000003"}),
        ("rejected", {"Q000004"}), ("problems", {"Q000002", "Q000003", "Q000004"}),
        ("", {"Q000001", "Q000002", "Q000003", "Q000004", "Q000005"}),
        ("bogus", {"Q000001", "Q000002", "Q000003", "Q000004", "Q000005"}),
    ])
    def test_status_filter(self, api, rows, status, want):
        assert set(self.qids(api, status=status)) == want

    def test_relay_filter(self, api, rows):
        assert set(self.qids(api, relay=1)) == {"Q000001", "Q000003"}
        assert set(self.qids(api, relay=0)) == {"Q000004"}
        assert self.qids(api, relay=99) == []

    def test_combined_filters(self, api, rows):
        assert self.qids(api, relay=1, status="sent") == ["Q000001"]
        assert self.qids(api, status="problems", q="web.de") == ["Q000003"]

    @pytest.mark.parametrize("q,want", [
        ("gmail", {"Q000001", "Q000005"}), ("GMAIL", {"Q000001", "Q000005"}), ("  gmx  ", {"Q000002"}),
        ("192.0.2.3", {"Q000003"}), ("bob", {"Q000003"}), ("alice@x", {"Q000001"}), ("q000004", {"Q000004"}),
        ("upper", {"Q000005"}), ("nomatch", set()),
    ])
    def test_search_fields(self, api, rows, q, want):
        assert set(self.qids(api, q=q)) == want

    def test_percent_and_underscore_are_not_wildcards(self, api, rows):
        # '_' / '%' werden escaped: sie matchen nur sich selbst
        assert self.qids(api, q="a_c") == ["Q000003"]  # nur die Zeile mit literalem '_' (nicht abc/axc)
        assert self.qids(api, q="a%c") == []
        assert self.qids(api, q="g_ail") == []
        assert self.qids(api, q="g%l.com") == []
        assert self.qids(api, q="ab_") == []
        assert self.qids(api, q="_xc") == []
        assert self.qids(api, q="a\\c") == []

    def test_wildcard_only_query_matches_only_literals(self, api, rows):
        assert self.qids(api, q="%") == ["Q000004"]     # Empfängerdomain "100%.example"
        assert self.qids(api, q="_") == ["Q000003"]     # Absenderdomain "a_c.example"
        for q in ("%%", "__", "%_%", "\\"):
            assert self.qids(api, q=q) == [], q

    def test_sql_injection_attempts_are_inert(self, api, rows):
        for q in ["'; DROP TABLE deliveries;--", "\" OR 1=1 --", "x' OR '1'='1", "\\"]:
            r = api.get("/api/deliveries", params={"q": q})
            assert r.status_code == 200 and r.json()["items"] == []
        assert api.get("/api/deliveries").json()["items"]

    def test_limit_clamped(self, api, rows):
        assert len(self.qids(api, limit=2)) == 2
        assert len(self.qids(api, limit=0)) == 1
        assert len(self.qids(api, limit=-5)) == 1
        assert len(self.qids(api, limit=10**9)) == 5
        assert api.get("/api/deliveries", params={"limit": "x"}).status_code == 422

    def test_limit_upper_bound(self, api, app_env):
        db = app_env.db
        with db.tx():
            for i in range(1100):
                db.x("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,"
                     "sasl_user,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (i, f"Q{i}", "a", "b", 0, "sent", "", 0, 0, "", "", ""))
        assert len(api.get("/api/deliveries", params={"limit": 5000}).json()["items"]) == 1000


# ---------- Queue / Audit ----------
def test_queue(api, postfix):
    postfix.queue_count_value = 3
    assert api.get("/api/queue").json() == {"count": 3, "items": []}


def test_queue_flush(api, app_env, postfix):
    assert api.post("/api/queue/flush").status_code == 200
    assert postfix.flushed == 1
    assert any(a[1] == "Warteschlange angestoßen" for a in audit_actions(app_env.db))


def test_audit_list_and_limit(api, app_env):
    for i in range(5):
        app_env.db.audit("t", f"a{i}")
    items = api.get("/api/audit", params={"limit": 3}).json()["items"]
    assert [i["action"] for i in items] == ["a4", "a3", "a2"]
    assert len(api.get("/api/audit", params={"limit": 0}).json()["items"]) == 1
    assert len(api.get("/api/audit", params={"limit": 10**6}).json()["items"]) == 5


# ---------- Einstellungen ----------
class TestSettings:
    def test_get(self, api, app_env):
        j = api.get("/api/settings").json()
        assert j["active_percent"] == 50 and j["dnsbl_enabled"] == 1 and j["retention_days"] == 90
        assert "zen.spamhaus.org" in j["dnsbl_zones"].split()
        assert j["spamhaus_dqs_key_set"] is False
        assert j["mynetworks"] == []                    # Loopback ist implizit und wird nicht gezeigt
        assert (j["smtp_port"], j["submission_port"]) == (25, 587)
        assert (j["http_port"], j["http_bind"]) == (8443, "0.0.0.0")
        assert (j["mail_hostname"], j["trusted_proxies"], j["message_size_limit"]) == \
            ("relay.example.org", [], 52428800)
        assert (j["inet_protocols"], j["admin_user"]) == ("all", "admin")
        assert set(INT_SETTINGS) <= set(j)

    @pytest.mark.parametrize("key", sorted(INT_SETTINGS))
    def test_bounds(self, api, app_env, key):
        lo, hi = INT_SETTINGS[key]
        assert api.put("/api/settings", json={key: lo}).status_code == 200
        assert app_env.db.get_int(key) == lo
        assert api.put("/api/settings", json={key: hi}).status_code == 200
        assert app_env.db.get_int(key) == hi
        for bad in (lo - 1, hi + 1):
            r = api.put("/api/settings", json={key: bad})
            assert r.status_code == 400 and key in r.json()["detail"]
            assert app_env.db.get_int(key) == hi              # unverändert
        for garbage in ("abc", None, [], "1.5x", ""):
            assert api.put("/api/settings", json={key: garbage}).status_code == 400, garbage

    def test_bad_value_rejects_whole_request_atomically_enough(self, api, app_env):
        r = api.put("/api/settings", json={"active_percent": 75, "retention_days": 0})
        assert r.status_code == 400
        # Reihenfolge der Validierung: active_percent wurde schon geschrieben oder nicht – beides darf nicht
        # zu einem ungültigen Wert führen
        assert 1 <= app_env.db.get_int("retention_days") <= 3650

    def test_numeric_strings_accepted(self, api, app_env):
        assert api.put("/api/settings", json={"active_percent": "75"}).status_code == 200
        assert app_env.db.get_int("active_percent") == 75

    def test_percent_change_reconciles_and_audits(self, api, app_env, relay_ids):
        app_env.core.reconcile()
        assert sum(r["active"] for r in app_env.db.relays()) == 2
        api.put("/api/settings", json={"active_percent": 100})
        assert sum(r["active"] for r in app_env.db.relays()) == 4
        assert ("admin", "Einstellungen geändert", "active_percent=100") in audit_actions(app_env.db)
        api.put("/api/settings", json={"active_percent": 25})
        assert sum(r["active"] for r in app_env.db.relays()) == 1
        assert app_env.core.wake_dnsbl.is_set()

    def test_noop_change_not_audited(self, api, app_env):
        n = len(audit_actions(app_env.db))
        api.put("/api/settings", json={"active_percent": 50})
        assert len(audit_actions(app_env.db)) == n

    def test_unknown_keys_ignored(self, api, app_env):
        assert api.put("/api/settings", json={"admin_hash": "x", "relays_seeded": "x", "foo": 1}).status_code == 200
        assert app_env.db.get("admin_hash") != "x"
        assert auth.verify_admin(app_env.db, PASSWORD)

    def test_zones_normalised(self, api, app_env):
        assert api.put("/api/settings", json={"dnsbl_zones": " A.test, b.test\nc.test "}).status_code == 200
        assert app_env.db.get("dnsbl_zones") == "a.test b.test c.test"
        assert api.get("/api/settings").json()["dnsbl_zones"] == "a.test b.test c.test"

    @pytest.mark.parametrize("zones", ["bad!zone", "a.test {x}", "-a.test", "a..b$", "zone.test;evil", "ä.test"])
    def test_invalid_zones_rejected(self, api, app_env, zones):
        before = app_env.db.get("dnsbl_zones")
        r = api.put("/api/settings", json={"dnsbl_zones": zones})
        assert r.status_code == 400
        assert app_env.db.get("dnsbl_zones") == before

    def test_zones_can_be_emptied(self, api, app_env):
        assert api.put("/api/settings", json={"dnsbl_zones": ""}).status_code == 200
        assert app_env.db.get("dnsbl_zones") == ""

    def test_spamhaus_zone_is_a_normal_zone(self, api, app_env):
        assert api.put("/api/settings", json={"dnsbl_zones": "zen.spamhaus.org dbl.spamhaus.org"}).status_code == 200
        assert dnsbl.zones_from_settings(app_env.db)[0] == ("zen.spamhaus.org", "zen.spamhaus.org")

    def test_dqs_key_set_never_echoed(self, api, app_env):
        key = "abcdefghij0123456789"
        assert api.put("/api/settings", json={"spamhaus_dqs_key": f" {key.upper()} "}).status_code == 200
        assert app_env.db.get("spamhaus_dqs_key") == key
        j = api.get("/api/settings").json()
        assert j["spamhaus_dqs_key_set"] is True and key not in json.dumps(j)
        assert key not in json.dumps(api.get("/api/audit").json())
        assert any(a[2] == "spamhaus_dqs_key gesetzt" for a in audit_actions(app_env.db))
        assert api.put("/api/settings", json={"spamhaus_dqs_key": ""}).status_code == 200
        assert api.get("/api/settings").json()["spamhaus_dqs_key_set"] is False
        assert any(a[2] == "spamhaus_dqs_key entfernt" for a in audit_actions(app_env.db))

    @pytest.mark.parametrize("key", ["short", "x" * 65, "abc.def.ghi.jkl", "abc def ghi jkl", "a" * 10 + "\n"])
    def test_invalid_dqs_key(self, api, app_env, key):
        r = api.put("/api/settings", json={"spamhaus_dqs_key": key})
        if key.endswith("\n"):        # strip() entfernt den Zeilenumbruch -> gültig
            assert r.status_code == 200
        else:
            assert r.status_code == 400 and app_env.db.get("spamhaus_dqs_key") == ""

    def test_non_dict_body(self, api):
        assert api.put("/api/settings", json=[1]).status_code == 422

    def test_null_zones_rejected_or_ignored(self, api, app_env):
        api.put("/api/settings", json={"dnsbl_zones": None})
        assert "none" not in app_env.db.get("dnsbl_zones").split()


# ---------- SMTP-Benutzer ----------
class TestSmtpUsers:
    PW = "twelve-chars-pw"

    def test_create_list_delete(self, api, app_env):
        assert api.post("/api/smtp-users", json={"username": "Alice@Example.com", "password": self.PW}).status_code == 200
        items = api.get("/api/smtp-users").json()["items"]
        assert [i["username"] for i in items] == ["alice@example.com"]
        assert set(items[0]) == {"username", "created"}                 # kein Hash in der Antwort
        h = app_env.db.one("SELECT hash FROM smtp_users")["hash"]
        assert re.fullmatch(r"\{ARGON2ID\}\$argon2id\$v=19\$m=19456,t=2,p=1\$\S+", h) and self.PW not in h
        content = open(app_env.cfg.passwd_file).read()
        assert content == f"alice@example.com:{h}\n"
        assert stat.S_IMODE(os.stat(app_env.cfg.passwd_file).st_mode) & 0o007 == 0
        assert ("admin", "SMTP-Benutzer angelegt", "alice@example.com") in audit_actions(app_env.db)
        assert api.delete("/api/smtp-users/alice@example.com").status_code == 200
        assert open(app_env.cfg.passwd_file).read() == ""
        assert api.delete("/api/smtp-users/alice@example.com").status_code == 404

    def test_update_changes_hash_and_audit_text(self, api, app_env):
        api.post("/api/smtp-users", json={"username": "bob", "password": self.PW})
        h1 = app_env.db.one("SELECT hash FROM smtp_users")["hash"]
        api.post("/api/smtp-users", json={"username": "bob", "password": "another-twelve-pw"})
        rows = app_env.db.q("SELECT hash FROM smtp_users")
        assert len(rows) == 1 and rows[0]["hash"] != h1
        assert ("admin", "SMTP-Benutzer geändert", "bob") in audit_actions(app_env.db)

    @pytest.mark.parametrize("name", ["", " ", "a b", "a:b", "a/b", "-a", ".a", "@a", "a\nb", "a" * 65, "ä", "a;b", "a,b",
                                      "a{b}", "a$b", "a#b", "a'b", "a\"b", "a\\b", "a%b", "a*b"])
    def test_invalid_usernames(self, api, app_env, name):
        r = api.post("/api/smtp-users", json={"username": name, "password": self.PW})
        assert r.status_code == 400, repr(name)
        assert app_env.db.q("SELECT * FROM smtp_users") == []

    @pytest.mark.parametrize("name", ["a", "a.b_c-d+e@f.org", "0abc", "a" * 64])
    def test_valid_usernames(self, api, name):
        assert api.post("/api/smtp-users", json={"username": name, "password": self.PW}).status_code == 200

    @pytest.mark.parametrize("pw,ok", [("x" * 11, False), ("x" * 12, True), ("", False), ("äöü" * 3, False), ("äöü" * 4, True)])
    def test_password_length(self, api, pw, ok):
        r = api.post("/api/smtp-users", json={"username": "u", "password": pw})
        assert (r.status_code == 200) is ok
        assert ok or r.status_code == 400

    def test_username_can_never_inject_into_passwd_file(self, api, app_env):
        api.post("/api/smtp-users", json={"username": "evil:{PLAIN}x\nroot", "password": self.PW})
        api.post("/api/smtp-users", json={"username": "ok", "password": self.PW})
        lines = open(app_env.cfg.passwd_file).read().splitlines()
        assert len(lines) == 1 and lines[0].startswith("ok:{ARGON2ID}$argon2id$")

    def test_null_username_rejected(self, api, app_env):
        r = api.post("/api/smtp-users", json={"username": None, "password": self.PW})
        assert r.status_code == 400 and app_env.db.q("SELECT * FROM smtp_users") == []

    def test_delete_unknown_404_and_missing_fields(self, api):
        assert api.delete("/api/smtp-users/nobody").status_code == 404
        assert api.post("/api/smtp-users", json={}).status_code == 400


# ---------- Statische Dateien ----------
def test_index_served_without_login(anon):
    r = anon.get("/")
    assert r.status_code == 200 and "dashboard" in r.text
    assert r.headers["cache-control"] == "no-cache"


def test_static_served_and_no_traversal(app_env, anon):
    assert anon.get("/static/app.js").status_code == 200
    (app_env.static.parent / "secret.txt").write_text("geheim")
    for p in ("/static/../secret.txt", "/static/%2e%2e/secret.txt", "/static/..%2fsecret.txt"):
        r = anon.get(p)
        assert r.status_code in (400, 404) and "geheim" not in r.text, p


def test_docs_and_openapi_disabled(anon):
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert anon.get(p).status_code == 404


# ---------- Robustheit gegen absurde Zahlen ----------
class TestHugeNumbers:
    @pytest.fixture
    def tolerant(self, app_env, api):
        c = TestClient(app_env.app, raise_server_exceptions=False)
        c.cookies.update(api.cookies)
        c.headers.update(HDR)
        return c

    @pytest.mark.parametrize("until", [10**20, 10**18])
    def test_block_until_absurdly_far_in_future(self, tolerant, app_env, relay_ids, until):
        r = tolerant.post(f"/api/relays/{relay_ids[0]}/block", json={"until": until})
        assert r.status_code in (200, 400)
        if r.status_code == 400:
            assert app_env.db.relays()[0]["blocked"] == 0

    def test_huge_relay_filter(self, tolerant):
        assert tolerant.get("/api/stats", params={"relay": 10**20}).status_code < 500
        assert tolerant.get("/api/deliveries", params={"relay": 10**20}).status_code < 500

    @pytest.mark.parametrize("raw", ["1e999", "-1e999"])
    def test_infinite_json_numbers_are_400_not_500(self, tolerant, app_env, relay_ids, raw):
        # json.loads("1e999") -> inf; int(inf) -> OverflowError
        hdr = {"Content-Type": "application/json"}
        r = tolerant.post("/api/relays", content=f'{{"host": "mx9.example.net", "port": {raw}}}', headers=hdr)
        assert r.status_code == 400
        r = tolerant.post(f"/api/relays/{relay_ids[0]}/block", content=f'{{"until": {raw}}}', headers=hdr)
        assert r.status_code == 400 and app_env.db.relays()[0]["blocked"] == 0
        r = tolerant.put("/api/settings", content=f'{{"active_percent": {raw}}}', headers=hdr)
        assert r.status_code == 400 and app_env.db.get("active_percent") == "50"


# ---------- Größe des Request-Bodys ----------
class TestBodyLimit:
    def test_content_length_over_limit_is_413_without_reading(self, anon):
        r = anon.post("/api/login", content=b"x" * (web.MAX_BODY + 1),
                      headers={"Content-Type": "application/json"})
        assert r.status_code == 413
        assert r.json()["detail"] == "Anfrage zu groß"

    def test_chunked_body_counted(self, anon):
        def gen():
            for _ in range(100):
                yield b"x" * 4096                    # 400 KiB ohne Content-Length
        r = anon.post("/api/login", content=gen(), headers={"Content-Type": "application/json"})
        assert r.status_code == 413

    def test_bogus_content_length(self, anon):
        r = anon.post("/api/login", content=b"{}", headers={"Content-Type": "application/json",
                                                            "Content-Length": "abc"})
        assert r.status_code in (400, 413)

    def test_normal_requests_unaffected(self, api, anon):
        body = {"username": "admin", "password": PASSWORD, "pad": "y" * 60000}
        assert anon.post("/api/login", json=body).status_code == 200
        assert api.get("/api/overview").status_code == 200
        r = api.post("/api/relays", json={"host": "mx.example.net"})
        assert r.status_code == 200 and r.headers["x-frame-options"] == "DENY"


# ---------- Relays: Erreichbarkeit unbekannt bis zur ersten Prüfung ----------
class TestRelayProbing:
    def test_new_relay_starts_unhealthy_and_is_probed(self, api, app_env):
        api.post("/api/relays", json={"host": "tpyo.example.net"})
        r = app_env.db.relays()[0]
        assert r["healthy"] == 0 and r["health_ts"] is None
        assert app_env.probed == [r["id"]]
        st = api.get("/api/overview").json()["relays"][0]
        assert st["state"] == "down" and st["healthy"] is False

    def test_edit_host_resets_health_and_size_and_probes(self, api, app_env, relay_ids):
        app_env.db.x("UPDATE relays SET healthy=1, health_fails=1, health_oks=9, health_msg='ok', health_ts=5, "
                     "size_limit=1000, dnsbl_listed='[\"z1\"]', dnsbl_ignore='[\"z1\"]' WHERE id=?", (relay_ids[0],))
        api.put(f"/api/relays/{relay_ids[0]}", json={"host": "mx1.example.net", "public_ip": "198.51.100.1"})
        r = app_env.db.relays()[0]                           # nichts Wesentliches geändert
        assert (r["healthy"], r["health_oks"], r["size_limit"], r["dnsbl_ignore"]) == (1, 9, 1000, ["z1"])
        assert app_env.probed == []
        api.put(f"/api/relays/{relay_ids[0]}", json={"host": "mx1.example.net", "port": 2525,
                                                     "public_ip": "198.51.100.1"})
        r = app_env.db.relays()[0]
        assert (r["healthy"], r["health_fails"], r["health_oks"], r["health_msg"], r["health_ts"],
                r["size_limit"]) == (0, 0, 0, "", None, 0)
        assert r["dnsbl_listed"] == ["z1"]                   # gleicher Host und IP
        assert app_env.probed == [relay_ids[0]]
        api.put(f"/api/relays/{relay_ids[0]}", json={"host": "other.example.net", "port": 2525})
        r = app_env.db.relays()[0]
        assert r["dnsbl_listed"] == [] and r["dnsbl_ignore"] == []
        assert app_env.probed == [relay_ids[0]] * 2

    def test_probe_soon_runs_check_health_for_that_relay(self, app_env, relay_ids, monkeypatch):
        import threading
        seen, done = [], threading.Event()

        def fake(host, port, helo, **kw):
            seen.append(host)
            done.set()
            return True, "ok", "192.0.2.9", 2048
        monkeypatch.setattr(health, "probe", fake)
        app_env.db.x("UPDATE relays SET healthy=0 WHERE id=?", (relay_ids[1],))
        create_app(app_env.cfg, app_env.db, app_env.core).state.probe_soon(relay_ids[1])
        assert done.wait(5)
        for _ in range(50):
            if app_env.db.relays()[1]["healthy"]:
                break
            time.sleep(0.05)
        r = app_env.db.relays()[1]
        assert seen == ["mx2.example.net"] and r["healthy"] == 1 and r["size_limit"] == 2048

    @pytest.mark.parametrize("ip", ["fe80::1%eth0", "fe80::1%1", "192.0.2.1%x"])
    def test_zone_ids_rejected(self, api, app_env, ip):
        assert api.post("/api/relays", json={"host": "mx.example.net", "public_ip": ip}).status_code == 400
        assert app_env.db.relays() == []


class TestOverviewNotices:
    def test_in_use_and_notice_for_fallback(self, api, app_env, relay_ids):
        db = app_env.db
        db.x("UPDATE relays SET health_ts=1")
        app_env.core.reconcile()
        for rid in relay_ids[:2]:
            app_env.core.block(rid, "system", "Blacklist: z1", auto=True)
        app_env.core.block(relay_ids[2], "admin", "Wartung")
        db.x("UPDATE relays SET healthy=0 WHERE id=?", (relay_ids[3],))
        app_env.core.reconcile()
        rel = {r["id"]: r for r in api.get("/api/overview").json()["relays"]}
        a, b, m, d = (rel[i] for i in relay_ids)
        assert a["state"] == b["state"] == "blocked" and a["in_use"] and b["in_use"]
        assert a["notice"] == "aktiv trotz Sperre – kein anderes Relay erreichbar"
        assert not m["in_use"] and m["notice"] == ""
        assert d["state"] == "down" and not d["in_use"] and d["notice"] == ""
        # das letzte freie Relay kommt zurück: die gesperrten werden wieder abgelöst
        db.x("UPDATE relays SET healthy=1 WHERE id=?", (relay_ids[3],))
        app_env.core.reconcile()
        rel = {r["id"]: r for r in api.get("/api/overview").json()["relays"]}
        assert [rel[i]["in_use"] for i in relay_ids] == [False, False, False, True]

    def test_down_but_in_use_distinguished_from_idle_down(self, api, app_env, relay_ids):
        app_env.db.x("UPDATE relays SET healthy=0")
        app_env.core.reconcile()
        rel = api.get("/api/overview").json()["relays"]
        assert [r["state"] for r in rel] == ["down"] * 4
        assert [r["in_use"] for r in rel] == [True, True, False, False]
        assert rel[0]["notice"].startswith("nicht erreichbar, wird aber weiter benutzt")
        assert rel[2]["notice"] == ""

    def test_size_and_queue_fields(self, api, app_env, relay_ids, postfix):
        app_env.db.x("UPDATE relays SET size_limit=10485760 WHERE id=?", (relay_ids[0],))
        app_env.core.reconcile()
        postfix.queue_count_value = None                     # Spool nicht lesbar
        j = api.get("/api/overview").json()
        assert j["relays"][0]["size_limit"] == 10485760
        assert j["message_size_limit"] == 10485760 and j["message_size_limit_config"] == 52428800
        assert j["queue"] is None


def test_overview_queries_use_indexes(app_env):
    db = app_env.db
    plan1 = " ".join(r["detail"] for r in db.q(
        "EXPLAIN QUERY PLAN SELECT relay_id, status, COUNT(*) c FROM deliveries "
        "INDEXED BY deliveries_ts_rs WHERE ts>=? GROUP BY relay_id, status", (0,)))
    assert "SEARCH deliveries USING COVERING INDEX deliveries_ts_rs (ts>?)" in plan1
    src = open(web.__file__).read()                         # genau diese Abfragen benutzt overview()
    assert '"INDEXED BY deliveries_ts_rs WHERE ts>=? GROUP BY relay_id, status"' in src
    assert "WHERE relay_id=? AND status!='sent' \"\n" in src
    plan2 = " ".join(r["detail"] for r in db.q(
        "EXPLAIN QUERY PLAN SELECT ts, detail FROM deliveries WHERE relay_id=? AND status!='sent' "
        "ORDER BY id DESC LIMIT 1", (1,)))
    assert "deliveries_relay_err" in plan2 and "TEMP B-TREE" not in plan2


def test_queue_error_passed_through(api, postfix, monkeypatch):
    monkeypatch.setattr(postfix, "queue", lambda limit=200: {"count": None, "items": [], "error": "kaputt"})
    assert api.get("/api/queue").json() == {"count": None, "items": [], "error": "kaputt"}


class TestRelayTls:
    def test_default_and_change(self, api, app_env, relay_ids, postfix):
        assert api.get("/api/settings").json()["relay_tls"] == "may"
        assert api.put("/api/settings", json={"relay_tls": "encrypt"}).status_code == 200
        assert app_env.db.get("relay_tls") == "encrypt" and postfix.tls[-1] == "encrypt"
        assert ("admin", "Einstellungen geändert", "relay_tls=encrypt") in audit_actions(app_env.db)
        assert api.get("/api/settings").json()["relay_tls"] == "encrypt"
        api.put("/api/settings", json={"relay_tls": "verify"})
        assert postfix.tls[-1] == "verify"

    @pytest.mark.parametrize("v", ["secure", "none", "", None, 1, "MAY"])
    def test_invalid(self, api, app_env, v):
        assert api.put("/api/settings", json={"relay_tls": v}).status_code == 400
        assert app_env.db.get("relay_tls") == "may"


def test_manual_unblock_via_api_sets_override(api, app_env, relay_ids):
    app_env.db.x("UPDATE relays SET dnsbl_listed='[\"z1.test\"]' WHERE id=?", (relay_ids[0],))
    app_env.core.block(relay_ids[0], "system", "Blacklist: z1.test", auto=True)
    api.post(f"/api/relays/{relay_ids[0]}/unblock")
    r = app_env.db.relays()[0]
    assert r["blocked"] == 0 and r["dnsbl_ignore"] == ["z1.test"]
    assert api.get("/api/overview").json()["relays"][0]["dnsbl_ignore"] == ["z1.test"]


# ---------- Server-Einstellungen (seit 1.3 in der Datenbank statt .env) ----------
class FakeRun:
    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kw):
        self.calls.append(args)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")


@pytest.fixture
def live(cfg, db, tmp_path, monkeypatch):
    """App mit echter Postfix-Klasse (schreibt main.cf ins tmp-Verzeichnis), Subprozesse abgefangen."""
    from smtplb import postfix as postfix_mod
    from smtplb import settings
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html></html>")
    monkeypatch.setattr(web, "STATIC", str(static))
    os.makedirs(cfg.postfix_dir)
    os.makedirs(cfg.run_dir, exist_ok=True)
    settings.init(cfg, db, environ={"MAIL_HOSTNAME": "relay.example.org", "TRUSTED_PROXIES": "",
                                    "MYNETWORKS": ""})
    cfg.trusted_proxies = []                # wie im cfg-Fixture: kein Proxy vertraut
    db.set("trusted_proxies", "")
    pf = postfix_mod.Postfix(cfg)
    run = FakeRun()
    monkeypatch.setattr(pf, "_run", run)
    monkeypatch.setattr(pf, "schedule_flush", lambda: None)
    core = Core(cfg, db, pf)
    core.reconcile()
    pf.started = True                       # wie nach postfix.start()
    auth.set_admin_password(db, PASSWORD)
    app = create_app(cfg, db, core)
    app.state.probe_soon = lambda rid: None
    c = TestClient(app)
    c.cookies.set(web.COOKIE, auth.create_session(db))
    c.headers.update(HDR)
    return types.SimpleNamespace(cfg=cfg, db=db, core=core, pf=pf, run=run, app=app, api=c)


def main_cf(env):
    out = {}
    for line in open(os.path.join(env.cfg.postfix_dir, "main.cf")).read().splitlines():
        if " = " in line and not line.startswith("#"):
            k, v = line.split(" = ", 1)
            out[k] = v
        elif line.endswith(" ="):
            out[line[:-2]] = ""
    return out


class TestServerSettings:
    def test_hostname_rerenders_main_cf_and_reloads(self, live):
        assert main_cf(live)["myhostname"] == "relay.example.org"
        r = live.api.put("/api/settings", json={"mail_hostname": "New-LB.Example.COM"})
        assert r.status_code == 200 and r.json() == {"ok": True}
        assert main_cf(live)["myhostname"] == "new-lb.example.com"
        assert live.run.calls == [("postfix", "reload")]
        assert live.api.get("/api/settings").json()["mail_hostname"] == "new-lb.example.com"
        assert live.api.get("/api/health").json()["hostname"] == "new-lb.example.com"
        assert live.db.get("mail_hostname") == "new-lb.example.com"
        assert ("admin", "Einstellungen geändert", "mail_hostname: relay.example.org → new-lb.example.com") \
            in audit_actions(live.db)

    def test_health_probe_uses_new_hostname(self, live, monkeypatch):
        from conftest import add_relay as add
        add(live.db, "mx1.example.net")
        helos = []
        monkeypatch.setattr(health, "probe", lambda h, p, helo, **k: helos.append(helo) or (True, "ok", "", 0))
        live.api.put("/api/settings", json={"mail_hostname": "lb2.example.com"})
        live.core.check_health()
        assert helos == ["lb2.example.com"]

    @pytest.mark.parametrize("value", ["10.0.0.0/8\n192.168.0.0/16", ["10.0.0.0/8", "192.168.0.0/16"],
                                       "10.0.0.0/8, 192.168.0.0/16", "127.0.0.1/8 10.0.0.0/8 192.168.0.0/16"])
    def test_mynetworks_list_or_string(self, live, value):
        assert live.api.put("/api/settings", json={"mynetworks": value}).status_code == 200
        assert main_cf(live)["mynetworks"] == "127.0.0.0/8 [::1]/128 10.0.0.0/8 192.168.0.0/16"
        assert live.api.get("/api/settings").json()["mynetworks"] == ["10.0.0.0/8", "192.168.0.0/16"]
        assert live.api.get("/api/overview").json()["mynetworks"] == ["10.0.0.0/8", "192.168.0.0/16"]
        assert live.api.put("/api/settings", json={"mynetworks": ""}).status_code == 200
        assert main_cf(live)["mynetworks"] == "127.0.0.0/8 [::1]/128"
        assert any(a[2] == "mynetworks: 10.0.0.0/8, 192.168.0.0/16 → (leer)" for a in audit_actions(live.db))

    def test_size_limit(self, live):
        assert live.api.put("/api/settings", json={"message_size_limit": 20 * 1024 * 1024}).status_code == 200
        assert main_cf(live)["message_size_limit"] == "20971520"
        j = live.api.get("/api/settings").json()
        assert j["message_size_limit"] == j["message_size_limit_effective"] == 20971520
        assert live.api.get("/api/overview").json()["message_size_limit_config"] == 20971520
        assert any("message_size_limit: 52428800 (50 MiB) → 20971520 (20 MiB)" == a[2]
                   for a in audit_actions(live.db))

    def test_inet_protocols_needs_stop_and_start(self, live):
        assert live.api.put("/api/settings", json={"inet_protocols": "ipv4"}).status_code == 200
        assert main_cf(live)["inet_protocols"] == "ipv4"
        assert live.run.calls == [("postfix", "stop"), ("postfix", "start")]
        live.run.calls.clear()
        live.api.put("/api/settings", json={"inet_protocols": "ipv4", "mail_hostname": "x.example.com"})
        assert live.run.calls == [("postfix", "reload")]          # Protokoll unverändert: nur reload
        live.run.calls.clear()
        live.api.put("/api/settings", json={"inet_protocols": "ipv4"})
        assert live.run.calls == []                                # gar nichts geändert

    def test_rename_admin_user_affects_login_immediately(self, live):
        assert live.api.put("/api/settings", json={"admin_user": "chef"}).status_code == 200
        assert live.api.get("/api/me").json()["user"] == "chef"   # Sitzung bleibt gültig
        anon = TestClient(live.app)
        assert anon.post("/api/login", json={"username": "admin", "password": PASSWORD}).status_code == 401
        assert anon.post("/api/login", json={"username": "chef", "password": PASSWORD}).status_code == 200
        assert ("chef", "angemeldet", "testclient") in audit_actions(live.db)
        assert ("admin", "Einstellungen geändert", "admin_user: admin → chef") in audit_actions(live.db)
        assert live.run.calls == []                                # main.cf unverändert, kein reload

    def test_trusted_proxy_change_affects_client_ip_immediately(self, live):
        via = client_from(live.app, "10.0.0.5")
        xff = {"X-Forwarded-For": "203.0.113.7"}
        via.post("/api/login", json={"username": "admin", "password": "x"}, headers=xff)
        assert set(auth._fails) == {"10.0.0.5"}                   # Proxy nicht vertraut
        auth._fails.clear()
        assert live.api.put("/api/settings", json={"trusted_proxies": "10.0.0.0/24"}).status_code == 200
        via.post("/api/login", json={"username": "admin", "password": "x"}, headers=xff)
        assert set(auth._fails) == {"203.0.113.7"}
        assert live.api.get("/api/settings").json()["trusted_proxies"] == ["10.0.0.0/24"]

    def test_warning_when_removing_the_proxy_this_request_came_through(self, live):
        live.api.put("/api/settings", json={"trusted_proxies": "10.0.0.5, 192.0.2.1"})
        c = client_from(live.app, "10.0.0.5")
        c.cookies.set(web.COOKIE, auth.create_session(live.db))
        c.headers.update({**HDR, "X-Forwarded-For": "203.0.113.7"})
        r = c.put("/api/settings", json={"trusted_proxies": "10.0.0.5"})     # bleibt drin
        assert r.status_code == 200 and "warning" not in r.json()
        r = c.put("/api/settings", json={"trusted_proxies": "192.0.2.1"})    # erlaubt, aber Warnung
        assert r.status_code == 200 and "10.0.0.5" in r.json()["warning"]
        assert live.cfg.trusted_proxies == ["192.0.2.1"]
        # ohne Proxy (kein X-Forwarded-For) gibt es keine Warnung
        assert "warning" not in live.api.put("/api/settings", json={"trusted_proxies": ""}).json()

    @pytest.mark.parametrize("body,needle", [
        ({"mail_hostname": "bad host"}, "bad host"),
        ({"mail_hostname": None}, "Hostname"),
        ({"mynetworks": "10.0.0.0/8 0.0.0.0/1"}, "0.0.0.0/1"),
        ({"mynetworks": "10.0.0.0/8, kein-netz"}, "kein-netz"),
        ({"mynetworks": "fe80::1%eth0"}, "fe80::1%eth0"),
        ({"mynetworks": {"a": 1}}, "Erlaubte Netze"),
        ({"trusted_proxies": ["10.0.0.1", "caddy"]}, "caddy"),
        ({"message_size_limit": 1000}, "1 MiB bis 1 GiB"),
        ({"message_size_limit": "viel"}, "viel"),
        ({"inet_protocols": "both"}, "both"),
        ({"admin_user": "a b"}, "a b"),
        ({"admin_user": "x" * 65}, "Admin-Benutzername"),
    ])
    def test_validation_400_names_entry_and_changes_nothing(self, live, body, needle):
        before = {k: live.db.get(k) for k in ("mail_hostname", "mynetworks", "admin_user", "active_percent")}
        cfg_before = (live.cfg.hostname, list(live.cfg.mynetworks), live.cfg.admin_user)
        r = live.api.put("/api/settings", json={**body, "mail_hostname": body.get("mail_hostname", "ok.example.com"),
                                                "active_percent": 75})
        assert r.status_code == 400 and needle in r.json()["detail"]
        assert {k: live.db.get(k) for k in before} == before
        assert (live.cfg.hostname, list(live.cfg.mynetworks), live.cfg.admin_user) == cfg_before
        assert live.run.calls == []

    @pytest.mark.parametrize("bad", [{"dnsbl_zones": "nicht gültig!"}, {"spamhaus_dqs_key": "?"}, {"relay_tls": "x"},
                                     {"retention_days": 0}, {"mail_hostname": "1.2.3.4"}])
    def test_late_validation_error_changes_nothing(self, live, bad):
        before = {r["key"]: r["value"] for r in live.db.q("SELECT * FROM settings")}
        audits = len(audit_actions(live.db))
        r = live.api.put("/api/settings", json={"active_percent": 75, "health_interval": 99, "admin_user": "chef", **bad})
        assert r.status_code == 400
        assert {r["key"]: r["value"] for r in live.db.q("SELECT * FROM settings")} == before
        assert live.cfg.admin_user == "admin" and len(audit_actions(live.db)) == audits and live.run.calls == []

    def test_failed_commit_leaves_cfg_and_postfix_unchanged(self, live, monkeypatch):
        def fail(*a, **k):
            raise RuntimeError("Platte voll")
        monkeypatch.setattr(live.db, "audit", fail)          # letzter Schritt vor dem COMMIT
        with pytest.raises(RuntimeError):
            live.api.put("/api/settings", json={"mail_hostname": "a.example.com", "active_percent": 75})
        assert live.db.get("mail_hostname") == live.cfg.hostname == "relay.example.org"
        assert live.db.get("active_percent") == "50" and live.run.calls == []

    def test_inet_protocols_rolled_back_when_postfix_does_not_start(self, live, monkeypatch):
        """Server ohne IPv6: sonst käme der Container (und das Dashboard) nicht mehr hoch."""
        up = []

        def run(*args, **kw):
            live.run.calls.append(args)
            ok = args[1] != "start" or main_cf(live)["inet_protocols"] != "ipv6"
            up.append(args[1] == "start" and ok)
            return types.SimpleNamespace(returncode=0 if ok else 1, stdout="", stderr="")
        monkeypatch.setattr(live.pf, "_run", run)
        r = live.api.put("/api/settings", json={"inet_protocols": "ipv6", "mail_hostname": "a.example.com",
                                                "active_percent": 75})
        assert r.status_code == 400 and "ipv6" in r.json()["detail"]
        assert live.run.calls == [("postfix", "stop"), ("postfix", "start")] * 2 and up[-1]
        assert main_cf(live)["inet_protocols"] == live.cfg.inet_protocols == live.db.get("inet_protocols") == "all"
        assert main_cf(live)["myhostname"] == live.cfg.hostname == live.db.get("mail_hostname") == "relay.example.org"
        assert live.db.get("active_percent") == "50" and live.pf.start_failed is False
        assert audit_actions(live.db)[-1][:2] == ("system", "Einstellungen zurückgenommen")

    def test_several_changes_one_audit_row(self, live):
        live.api.put("/api/settings", json={"mail_hostname": "a.example.com", "admin_user": "chef",
                                            "active_percent": 60})
        rows = [a for a in audit_actions(live.db) if a[1] == "Einstellungen geändert"]
        assert rows == [("admin", "Einstellungen geändert",
                         "active_percent=60, mail_hostname: relay.example.org → a.example.com, "
                         "admin_user: admin → chef")]

    def test_settings_persist_in_db_over_env(self, live):
        """Neustart: DB gewinnt gegen die (alten) Startwerte in der Umgebung."""
        from smtplb import settings
        from smtplb.config import Config
        live.api.put("/api/settings", json={"mail_hostname": "a.example.com", "mynetworks": "10.0.0.0/8"})
        cfg2 = Config()
        settings.init(cfg2, live.db, environ={"MAIL_HOSTNAME": "old.example.com", "MYNETWORKS": "192.0.2.0/24"})
        assert cfg2.hostname == "a.example.com" and cfg2.mynetworks[2:] == ["10.0.0.0/8"]

    def test_overview_hint_fields(self, live):
        j = live.api.get("/api/overview").json()
        assert j["relays"] == [] and j["mynetworks"] == [] and j["smtp_users"] == 0
        assert (j["smtp_port"], j["submission_port"]) == (25, 587)
        live.api.post("/api/smtp-users", json={"username": "scanner", "password": "x" * 12})
        assert live.api.get("/api/overview").json()["smtp_users"] == 1


# ---------- Abgelehnte Einlieferungen ----------
class TestRejections:
    REASONS = {"not_whitelisted", "auth_failed", "auth_required", "tls_required", "too_large", "invalid_address", "sender_blocked",
               "rate_limited", "other"}
    NOW = calendar.timegm((2024, 5, 15, 12, 30, 0))

    @pytest.fixture
    def env(self, app_env, monkeypatch):
        freeze(monkeypatch, self.NOW)
        monkeypatch.setattr(web.auth, "check_session", lambda *a: True)
        return app_env

    @staticmethod
    def add(db, ts, reason="not_whitelisted", service="smtp", client="10.0.0.1", n=1, rows=None, **kw):
        for _ in range(n if rows is None else rows):
            db.x("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,sasl_user,"
                 "detail,reason,service) VALUES(?,'',?,?,0,'rejected','5.7.1',0,0,?,?,?,?,?)",
                 (ts, kw.get("sender", "a.org"), kw.get("rcpt", "b.org"), client, kw.get("login", ""),
                  kw.get("detail", "554 Client host rejected: Access denied"), reason, service))
        db.x("INSERT INTO agg_reject VALUES(?,?,?,?,?) ON CONFLICT DO UPDATE SET count=count+excluded.count",
             (ts - ts % 3600, reason, service, client, n))

    def test_empty(self, env, api):
        j = api.get("/api/rejections").json()
        assert set(j["reasons"]) == self.REASONS and set(j["services"]) == {"smtp", "submission"}
        assert j["total"] == j["stored"] == j["not_stored"] == 0 and j["items"] == j["clients"] == []
        assert j["range"] == "24h" and j["bucket"] == "hour" and len(j["timeline"]) == 24
        assert (j["smtp_port"], j["submission_port"], j["mynetworks"]) == (25, 587, [])
        assert (j["retention_days"], j["detail_retention_days"]) == (90, 14)

    def test_summary_is_exact_beyond_stored_rows(self, env, api):
        self.add(env.db, self.NOW - 60, n=500, rows=20)
        self.add(env.db, self.NOW - 50, "rate_limited", n=3)
        self.add(env.db, self.NOW - 40, "auth_failed", "submission", "10.0.0.2", n=2, login="scanner")
        self.add(env.db, self.NOW - 2 * 86400, n=9)                      # außerhalb von 24h
        j = api.get("/api/rejections").json()
        assert (j["total"], j["stored"], j["not_stored"], len(j["items"])) == (505, 25, 480, 25)
        assert {k: v for k, v in j["reasons"].items() if v} == {"not_whitelisted": 500, "rate_limited": 3, "auth_failed": 2}
        assert j["services"] == {"smtp": 503, "submission": 2}
        last = j["timeline"][-1]
        assert last["total"] == 505 and last["reasons"] == {"not_whitelisted": 500, "rate_limited": 3, "auth_failed": 2}
        assert j["clients"] == [
            {"client": "10.0.0.1", "count": 503, "reason": "not_whitelisted", "services": ["smtp"],
             "reasons": {"not_whitelisted": 500, "rate_limited": 3}, "last_ts": self.NOW - 50},
            {"client": "10.0.0.2", "count": 2, "reason": "auth_failed", "services": ["submission"],
             "reasons": {"auth_failed": 2}, "last_ts": self.NOW - 40}]
        assert set(j["items"][0]) == {"id", "ts", "reason", "service", "client", "sasl_user", "sender_domain",
                                      "rcpt_domain", "dsn", "detail"}
        assert j["items"][0]["sasl_user"] == "scanner"                   # neueste zuerst
        assert api.get("/api/overview").json()["rejected_h24"] == 505

    @pytest.mark.parametrize("query,want", [
        ("reason=auth_failed", ["10.0.0.2"]), ("service=submission", ["10.0.0.3", "10.0.0.2"]),
        ("reason=too_large&service=smtp", []), ("q=SCANNER", ["10.0.0.2"]), ("q=10.0.0.1", ["10.0.0.1"]),
        ("q=evil.example", ["10.0.0.3"]), ("q=file+too+big", ["10.0.0.3"]), ("q=%25", []), ("q=_", []),
        ("limit=1", ["10.0.0.3"]), ("limit=0", ["10.0.0.3"]), ("limit=99999", ["10.0.0.3", "10.0.0.2", "10.0.0.1"]),
        ("range=7d", ["10.0.0.3", "10.0.0.2", "10.0.0.1", "10.0.0.4"]),
        ("client=10.0.0.1", ["10.0.0.1"]), ("client=10.0.0.4", []), ("client=10.0.0.4&range=7d", ["10.0.0.4"]),
        ("client=10.0.0.2&reason=too_large", []), ("client=10.0.0.3&q=evil", ["10.0.0.3"]), ("client=", ["10.0.0.3", "10.0.0.2", "10.0.0.1"]),
    ])
    def test_filters(self, env, api, query, want):
        db = env.db
        self.add(db, self.NOW - 30)
        self.add(db, self.NOW - 20, "auth_failed", "submission", "10.0.0.2", login="scanner", detail="535 x")
        self.add(db, self.NOW - 10, "too_large", "submission", "10.0.0.3", sender="evil.example",
                 detail="552 5.3.4 Error: message file too big")
        self.add(db, self.NOW - 3 * 86400, client="10.0.0.4")
        j = api.get("/api/rejections?" + query).json()
        assert [i["client"] for i in j["items"]] == want
        assert j["total"] == (4 if "7d" in query else 3)                 # die Zusammenfassung filtert nicht

    @pytest.mark.parametrize("rng,bucket_,n", [("24h", "hour", 24), ("7d", "hour", 168), ("30d", "day", 30), ("90d", "day", 90)])
    def test_ranges(self, env, api, rng, bucket_, n):
        self.add(env.db, self.NOW - 60, n=4)
        j = api.get(f"/api/rejections?range={rng}").json()
        assert (j["range"], j["bucket"], len(j["timeline"])) == (rng, bucket_, n)
        assert j["since"] == j["timeline"][0]["t"] and j["until"] > self.NOW
        assert j["timeline"][-1]["total"] == sum(b["total"] for b in j["timeline"]) == j["total"] == 4

    @pytest.mark.parametrize("query,needle", [
        ("range=1h", "Zeitraum"), ("reason=foo", "not_whitelisted"), ("service=imap", "submission"), ("q=" + "x" * 201, "zu lang")])
    def test_validation(self, api, query, needle):
        r = api.get("/api/rejections?" + query)
        assert r.status_code == 400 and needle in r.json()["detail"]
        assert api.get("/api/rejections?limit=abc").status_code == 422

    def test_client_filter_is_exact(self, env, api):
        for i, c in enumerate(("10.0.0.1", "10.0.0.10", "110.0.0.1", "2001:db8::1", "2001:db8::10", "(weitere)", "(unbekannt)")):
            self.add(env.db, self.NOW - 10 - i, client=c)
        get = lambda c: [i["client"] for i in api.get("/api/rejections", params={"client": c}).json()["items"]]
        for c in ("10.0.0.1", "110.0.0.1", "2001:db8::1", "(weitere)", "(unbekannt)"):
            assert get(c) == [c]
        assert get("2001:DB8:0::1") == ["2001:db8::1"]                   # andere Schreibweise derselben IP
        assert get("10.0.0.99") == []
        j = api.get("/api/rejections", params={"client": "10.0.0.1"}).json()
        assert j["total"] == 7 and len(j["clients"]) == 7                # die Zusammenfassung filtert nicht

    @pytest.mark.parametrize("c", ["10.0.0", "%", "foo", "10.0.0.0/8", "fe80::1%eth0", "(andere)", "' OR 1=1 --"])
    def test_client_filter_validated(self, api, c):
        r = api.get("/api/rejections", params={"client": c})
        assert r.status_code == 400 and "Client ungültig" in r.json()["detail"]

    def test_deliveries_without_rejections(self, env, api):
        """Eine Flut von Ablehnungen verdrängt die Zustellungen nicht, wenn man sie ausschließt."""
        env.db.x("INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,client,sasl_user,"
                 "detail) VALUES(?,'Q1','a.org','b.org',1,'bounced','5.0.0',0,0,'10.0.0.9','','550 x')", (self.NOW - 100,))
        self.add(env.db, self.NOW - 60, n=30)
        st = lambda qs: [i["status"] for i in api.get("/api/deliveries?" + qs).json()["items"]]
        assert st("limit=10") == ["rejected"] * 10                       # Standard wie bisher
        assert st("limit=10&rejected=0") == st("limit=10&rejected=0&status=problems") == ["bounced"]
        assert st("q=10.0.0.1&limit=5") == ["rejected"] * 5              # die Suche findet sie weiter
        assert st("rejected=0&status=rejected") == []
        assert api.get("/api/deliveries?rejected=foo").status_code == 422

    def test_old_rows_without_service_count_in_total(self, env, api):
        self.add(env.db, self.NOW - 60, "too_large", "", n=2)
        j = api.get("/api/rejections").json()
        assert j["total"] == 2 and j["services"] == {"smtp": 0, "submission": 0} and j["items"][0]["service"] == ""

    def test_queries_use_indexes(self, env, api, monkeypatch):
        """Genau die Abfragen, die der Endpunkt stellt."""
        self.add(env.db, self.NOW - 60)
        seen, q, one = [], env.db.q, env.db.one
        monkeypatch.setattr(env.db, "q", lambda sql, a=(): seen.append((sql, a)) or q(sql, a))
        monkeypatch.setattr(env.db, "one", lambda sql, a=(): seen.append((sql, a)) or one(sql, a))
        assert api.get("/api/rejections?reason=not_whitelisted&service=smtp&q=10").status_code == 200
        assert api.get("/api/rejections?client=10.0.0.1").status_code == 200
        seen = [(s, a) for s, a in seen if "agg_reject" in s or "deliveries" in s]
        assert len(seen) == 12
        for sql, args in seen:
            plan = " ".join(r["detail"] for r in q("EXPLAIN QUERY PLAN " + sql, args))
            assert "SCAN" not in plan, (sql, plan)
            assert ("USING PRIMARY KEY (hour>?)" if "agg_reject" in sql else "deliveries_rejected") in plan, (sql, plan)


class TestStaticCaching:
    """Nach einem Update darf der Browser alte app.js/style.css nicht mit der neuen Seite mischen."""

    def test_index_references_files_by_content_hash(self, monkeypatch):
        import hashlib
        import os
        import re
        real = os.path.join(os.path.dirname(web.__file__), "static")   # die echte Oberfläche
        monkeypatch.setattr(web, "STATIC", real)
        html = web.versioned_index()
        refs = dict(re.findall(r'"/static/([\w.-]+)\?v=([0-9a-f]{12})"', html))
        assert {"app.js", "style.css"} <= set(refs)
        assert not re.search(r'"/static/[\w.-]+"', html)
        for name, digest in refs.items():
            with open(os.path.join(real, name), "rb") as f:
                assert hashlib.sha256(f.read()).hexdigest()[:12] == digest

    def test_index_not_cached(self, api):
        r = api.get("/")
        assert r.headers["cache-control"] == "no-cache" and r.headers["content-type"].startswith("text/html")

    def test_static_files_are_revalidated(self, api):
        r = api.get("/static/app.js")
        assert r.headers["cache-control"] == "no-cache"
        r2 = api.get("/static/app.js", headers={"If-None-Match": r.headers["etag"]})
        assert r2.status_code == 304


class TestStatsAddresses:
    NOW = TestStats.NOW
    clock = TestStats.clock

    @staticmethod
    def add(db, hour, address, count=1, status="sent", relay=1, kind="rcpt", domain="b.org"):
        db.x("INSERT INTO agg_addr VALUES(?,?,?,?,?,?,?)", (hour, kind, domain, address, relay, status, count))

    def get(self, api, **kw):
        return api.get("/api/stats/addresses", params={"domain": "b.org", "kind": "rcpt", **kw})

    def test_requires_login(self, anon):
        assert self.get(anon).status_code == 401

    def test_list_filter_and_unknown(self, api, app_env):
        db, cur = app_env.db, self.NOW - self.NOW % 3600
        agg(db, cur, "sent", 9)
        agg(db, cur, "deferred", 1, relay=2)
        self.add(db, cur, "x@b.org", 2)
        self.add(db, cur - 3600, "x@b.org", 1)
        self.add(db, cur, "y@b.org", 1, "deferred", relay=2)
        self.add(db, cur - 23 * 3600, "z@b.org", 1)
        self.add(db, cur - 24 * 3600, "alt@b.org", 5)                    # außerhalb des Zeitraums
        self.add(db, cur, "x@a.org", 5, domain="a.org")
        self.add(db, cur, "s@b.org", 5, kind="sender")
        j = self.get(api).json()
        assert j["items"] == [
            {"name": "x@b.org", "sent": 3, "deferred": 0, "bounced": 0, "total": 3},
            {"name": "y@b.org", "sent": 0, "deferred": 1, "bounced": 0, "total": 1},
            {"name": "z@b.org", "sent": 1, "deferred": 0, "bounced": 0, "total": 1}]
        assert (j["total"], j["addresses"], j["unknown"]) == (10, 3, 5)
        j = self.get(api, relay=2).json()
        assert [i["name"] for i in j["items"]] == ["y@b.org"] and (j["total"], j["unknown"]) == (1, 0)
        assert [i["name"] for i in self.get(api, kind="sender").json()["items"]] == ["s@b.org"]
        assert self.get(api, range="30d").json()["addresses"] == 4

    def test_empty_and_limit(self, api, app_env, monkeypatch):
        assert self.get(api).json()["items"] == []
        cur = self.NOW - self.NOW % 3600
        agg(app_env.db, cur, "sent", 3)
        for n in "abc":
            self.add(app_env.db, cur, f"{n}@b.org")
        monkeypatch.setattr(web, "ADDRESS_ROWS", 2)
        j = self.get(api).json()
        assert len(j["items"]) == 2 and j["addresses"] == 3 and j["unknown"] == 0

    @pytest.mark.parametrize("bad", [{"kind": "x"}, {"range": "1h"}, {"domain": ""}, {"domain": "a" * 256}])
    def test_invalid(self, api, bad):
        assert self.get(api, **bad).status_code == 400


class TestNotify:
    def test_setting_roundtrip_and_validation(self, api, app_env):
        assert api.put("/api/settings", json={"notify_email": " admin@example.com "}).status_code == 200
        j = api.get("/api/settings").json()
        assert (j["notify_email"], j["notify_sender"]) == ("admin@example.com", "notify@relay.example.org")
        assert api.put("/api/settings", json={"notify_email": "a@b.de, c@d.de"}).status_code == 400
        assert app_env.db.get("notify_email") == "admin@example.com"
        assert api.put("/api/settings", json={"notify_email": ""}).status_code == 200
        assert app_env.db.get("notify_email") == ""

    def test_testmail(self, api, anon, app_env, monkeypatch):
        sent = []
        monkeypatch.setattr(web.notify, "send_test", lambda cfg, to: sent.append(to))
        assert anon.post("/api/notify/test", headers=HDR).status_code == 401
        assert api.post("/api/notify/test").status_code == 400
        app_env.db.set("notify_email", "admin@example.com")
        assert api.post("/api/notify/test").json() == {"ok": True, "to": "admin@example.com"}
        assert sent == ["admin@example.com"]

        def fail(cfg, to):
            raise ConnectionRefusedError("nein")
        monkeypatch.setattr(web.notify, "send_test", fail)
        assert api.post("/api/notify/test").status_code == 502


def test_api_announces_version(api, anon):
    assert api.get("/api/overview").headers["x-app-version"] == __version__
    assert anon.get("/api/overview").headers["x-app-version"] == __version__      # auch bei 401


class TestNetworkboxDomains:
    NOW = TestStats.NOW
    clock = TestStats.clock
    URL = "/api/networkbox-domains"

    def test_requires_login(self, anon):
        assert anon.post(self.URL, json={"add": ["a.org"]}).status_code == 401

    def test_add_remove_normalized_and_audited(self, api, app_env):
        r = api.post(self.URL, json={"add": [" @B.org. ", "a.org", "b.org", "[192.0.2.1]"]})
        assert r.status_code == 200 and r.json()["domains"] == ["[192.0.2.1]", "a.org", "b.org"]
        assert api.post(self.URL, json={"add": ["c.org"], "remove": ["a.org", "fehlt.org"]}).json()["domains"] == [
            "[192.0.2.1]", "b.org", "c.org"]
        assert api.get("/api/settings").json()["networkbox_domains"] == ["[192.0.2.1]", "b.org", "c.org"]
        rows = app_env.db.q("SELECT detail FROM audit WHERE action='NetworkBox Domains geändert' ORDER BY id")
        assert [r["detail"] for r in rows][-1] == "hinzugefügt: c.org; entfernt: a.org"
        api.post(self.URL, json={"add": ["c.org"]})        # nichts geändert: kein Eintrag
        assert len(app_env.db.q("SELECT 1 FROM audit WHERE action='NetworkBox Domains geändert'")) == 2

    @pytest.mark.parametrize("bad", ["", "@", "x@a.org", "a b.org", "(bounce)", "http://a.org", "a,b", "a" * 256])
    def test_invalid_changes_nothing(self, api, bad):
        assert api.post(self.URL, json={"add": ["ok.org", bad]}).status_code == 400
        assert api.get("/api/settings").json()["networkbox_domains"] == []

    @pytest.mark.parametrize("body", [{"add": "a.org"}, {"add": [1]}, {"remove": {"a": 1}}])
    def test_wrong_types(self, api, body):
        assert api.post(self.URL, json=body).status_code == 400

    def test_limit(self, api, monkeypatch):
        monkeypatch.setattr(web, "NETWORKBOX_MAX", 2)
        assert api.post(self.URL, json={"add": ["a.org", "b.org"]}).status_code == 200
        assert api.post(self.URL, json={"add": ["c.org"]}).status_code == 400
        assert api.post(self.URL, json={"add": ["c.org"], "remove": ["a.org"]}).status_code == 200

    def test_hidden_from_both_lists_but_counted(self, api, app_env):
        db, cur = app_env.db, self.NOW - self.NOW % 3600
        for i in range(15):
            agg(db, cur, "sent", 100, sender=f"r{i}.box", rcpt="x.org")
        agg(db, cur, "sent", 3, sender="kunde.org", rcpt="r0.box")
        agg(db, cur, "sent", 2, sender="sub.r0.box", rcpt="x.org", relay=2)
        before = api.get("/api/stats").json()
        assert before["networkbox"] == {"listed": 0, "senders": {"domains": 0, "total": 0},
                                        "recipients": {"domains": 0, "total": 0}}
        assert "kunde.org" not in [x["name"] for x in before["senders"]]
        api.post(self.URL, json={"add": [f"r{i}.box" for i in range(15)] + ["nie.gesehen"]})
        j = api.get("/api/stats").json()
        assert [x["name"] for x in j["senders"]] == ["kunde.org", "sub.r0.box"]      # rücken nach
        assert [x["name"] for x in j["recipients"]] == ["x.org"]
        assert j["networkbox"] == {"listed": 16, "senders": {"domains": 15, "total": 1500},
                                   "recipients": {"domains": 1, "total": 3}}
        assert j["totals"] == before["totals"] and j["timeline"] == before["timeline"]
        assert j["relays"] == before["relays"]
        only = api.get("/api/stats", params={"relay": 2}).json()
        assert only["networkbox"]["senders"] == {"domains": 0, "total": 0}
