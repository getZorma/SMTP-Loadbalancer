import time

import pytest
from fastapi.testclient import TestClient

from conftest import audit_actions
from smtplb import auth, web
from test_web import HDR, PASSWORD, anon, api, api_routes, app_env, concrete, relay_ids  # noqa: F401

PW2 = "zweites-passwort"


def client(env, name=None, pw=PASSWORD, code=None):
    c = TestClient(env.app, headers=HDR)
    c.last = c.post("/api/login", json={"username": name or "admin", "password": pw, **({"code": code} if code else {})})
    return c


@pytest.fixture
def viewer(api, app_env):
    assert api.post("/api/users", json={"username": "Lena", "password": PW2, "role": "viewer"}).status_code == 200
    c = client(app_env, "lena", PW2)
    assert c.last.json() == {"ok": True}
    return c


class TestTotp:
    def test_rfc6238_vectors(self):
        import base64
        s = base64.b32encode(b"12345678901234567890").decode()
        for t, want in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")):
            assert auth.totp(s, t // 30) == want

    def enable(self, api, db, monkeypatch, now=1_750_000_000):
        monkeypatch.setattr(auth.time, "time", lambda: now)
        assert api.post("/api/2fa/setup", json={"password": "falsch"}).status_code == 400
        j = api.post("/api/2fa/setup", json={"password": PASSWORD}).json()
        assert j["qr"].startswith("data:image/svg+xml;base64,") and len(j["secret"]) == 32
        assert api.get("/api/me").json()["totp"] is False                   # erst nach der Bestätigung
        assert api.post("/api/2fa/enable", json={"code": "000000"}).status_code == 400
        r = api.post("/api/2fa/enable", json={"code": auth.totp(j["secret"], now // 30)})
        return j["secret"], r.json()["codes"]

    def test_flow(self, api, app_env, monkeypatch):
        now = int(time.time())
        clock = [now]
        secret, codes = self.enable(api, app_env.db, monkeypatch, now)
        monkeypatch.setattr(auth.time, "time", lambda: clock[0])
        assert len(codes) == 8 and api.get("/api/me").json()["codes_left"] == 8
        c = client(app_env)
        assert c.last.json() == {"ok": False, "totp": True} and c.get("/api/overview").status_code == 401
        assert client(app_env, pw="falsch-falsch").last.status_code == 401     # ohne Hinweis auf den zweiten Faktor
        used = auth.totp(secret, now // 30)
        assert client(app_env, code=used).last.status_code == 401               # schon bei der Einrichtung benutzt
        clock[0] += 60
        good = auth.totp(secret, clock[0] // 30)
        assert client(app_env, code=good[:3] + " " + good[3:]).get("/api/overview").status_code == 200
        assert client(app_env, code=good).last.status_code == 401               # nur einmal
        auth._fails.clear()
        assert client(app_env, code=codes[0].upper()).get("/api/overview").status_code == 200
        assert client(app_env, code=codes[0]).last.status_code == 401
        assert "secret" not in api.get("/api/me").text and secret not in api.get("/api/settings").text
        assert api.post("/api/2fa/setup", json={"password": PASSWORD}).status_code == 400
        assert api.post("/api/2fa/disable", json={"password": PASSWORD}).status_code == 200
        assert client(app_env).last.json() == {"ok": True}

    def test_guessing_is_throttled(self, api, app_env, monkeypatch):
        self.enable(api, app_env.db, monkeypatch, int(time.time()))
        assert [client(app_env, code="000001").last.status_code for _ in range(7)] == [401] * 5 + [429] * 2
        auth._fails.clear()
        assert [api.post("/api/2fa/disable", json={"password": "x"}).status_code for _ in range(6)] == [400] * 5 + [429]

    def test_console_reset(self, api, app_env, monkeypatch, capsys):
        from smtplb import __main__ as m
        self.enable(api, app_env.db, monkeypatch, int(time.time()))
        monkeypatch.setattr(m.config, "load", lambda: app_env.cfg)
        monkeypatch.setattr(m, "DB", lambda p: app_env.db)
        app_env.db.set("admin_user", '"admin"')
        m.reset_2fa(None)
        assert not auth.account(app_env.db, "")["totp"]
        with pytest.raises(SystemExit):
            m.reset_2fa("fehlt")


class TestRoles:
    def test_viewer_can_look_but_not_change(self, viewer, app_env, relay_ids):  # noqa: F811
        own = {"/api/password", "/api/2fa/setup", "/api/2fa/enable", "/api/2fa/disable"}
        from test_web import PUBLIC
        n = 0
        for method, path in api_routes(app_env.app):
            if path in PUBLIC or path in own:
                continue
            code = viewer.request(method, concrete(path), json={}).status_code
            if method != "GET" or path == "/api/users":
                assert code == 403, (method, path, code)
                n += 1
            else:
                assert code not in (401, 403), (method, path, code)
        assert n > 20
        me = viewer.get("/api/me").json()
        assert me["user"] == "lena" and me["role"] == "viewer"

    def test_own_password_ends_only_own_sessions(self, viewer, api, app_env):
        assert viewer.post("/api/password", json={"current": "falsch", "new": "x" * 12}).status_code == 400
        assert viewer.post("/api/password", json={"current": PW2, "new": "neues-passwort-1"}).status_code == 200
        assert viewer.get("/api/overview").status_code == 401 and api.get("/api/overview").status_code == 200
        assert client(app_env, "lena", "neues-passwort-1").last.status_code == 200

    def test_manage(self, viewer, api, app_env):
        assert api.put("/api/users/lena", json={"role": "admin"}).status_code == 200
        assert viewer.get("/api/users").json()["items"][0]["role"] == "admin"      # wirkt sofort
        assert viewer.put("/api/users/lena", json={"role": "viewer"}).status_code == 400
        assert viewer.delete("/api/users/lena").status_code == 400
        assert api.put("/api/users/lena", json={"password": "kurz", "role": "viewer"}).status_code == 400
        assert auth.account(app_env.db, "lena")["role"] == "admin"                  # nichts halb übernommen
        assert api.put("/api/users/lena", json={"password": "ganz-neues-pw"}).status_code == 200
        assert viewer.get("/api/overview").status_code == 401
        assert api.delete("/api/users/lena").status_code == 200 and api.delete("/api/users/lena").status_code == 404
        assert client(app_env, "lena", "ganz-neues-pw").last.status_code == 401
        assert ("admin", "Dashboard-Benutzer gelöscht", "lena") in audit_actions(app_env.db)

    def test_deleted_user_is_out_at_once(self, viewer, api):
        api.delete("/api/users/lena")
        assert viewer.get("/api/overview").status_code == 401 and viewer.get("/api/me").json()["authenticated"] is False

    @pytest.mark.parametrize("body,code", [
        ({"username": "admin", "password": PW2, "role": "admin"}, 409), ({"username": "a b", "password": PW2, "role": "admin"}, 400),
        ({"username": "x", "password": "kurz", "role": "admin"}, 400), ({"username": "x", "password": PW2, "role": "chef"}, 400),
        ({"username": "x", "password": PW2}, 400), ({}, 400)])
    def test_invalid(self, api, body, code):
        assert api.post("/api/users", json=body).status_code == code

    def test_admin_name_must_stay_unique(self, viewer, api):
        assert api.post("/api/users", json={"username": "lena", "password": PW2, "role": "viewer"}).status_code == 409
        assert api.put("/api/settings", json={"admin_user": "Lena"}).status_code == 400

    def test_old_sessions_stay_with_the_main_admin(self, app_env):
        tok = auth.create_session(app_env.db)
        assert auth.session_key(app_env.db, tok) == ""
        c = TestClient(app_env.app)
        c.cookies.set(web.COOKIE, tok)
        assert c.get("/api/me").json()["user"] == "admin"
