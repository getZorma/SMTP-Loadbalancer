"""Dashboard: JSON-API + statische Oberfläche."""
import base64
import hashlib
import io
import ipaddress
import json
import logging
import os
import re
import smtplib
import sqlite3
import threading
import time
import urllib.parse

import segno
from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, agents, alerts, auth, dnsbl, domains, dovecot, guard, history, notify, settings
from .guard import domain_matcher
from .logparse import CLIENT_BUCKETS, DOMAIN_RE, REASONS, SERVICES
from .config import parse_ip, valid_host
from .core import label
from .postfix import TLS_LEVELS, size_limit
from .selector import notice_of, state_of, target_count, warm_step

log = logging.getLogger("smtplb.web")

STATIC = os.path.join(os.path.dirname(__file__), "static")
AGENT = os.path.join(os.path.dirname(__file__), "agent")
COOKIE = "smtplb_session"
RANGES = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "90d": 90 * 86400}
ADDRESS_ROWS = 500     # höchstens so viele Adressen je Domain in der Detailansicht
MAX_BLOCK_SECONDS = 10 * 366 * 86400
USER_RE = re.compile(r"^[a-z0-9][a-z0-9._@+-]{0,63}$")
INT_SETTINGS = {
    "active_percent": (1, 100), "health_interval": (10, 3600), "dnsbl_enabled": (0, 1),
    "dnsbl_auto_block": (0, 1), "provider_avoid": (0, 1), "dnsbl_interval_min": (5, 1440), "dnsbl_threshold": (1, 20),
    "warmup_days": (0, 30), "guard_min": (10, 10**6), "guard_factor": (1, 100), "guard_block_min": (5, 43200),
    "alert_listed": (0, 1), "alert_queue": (0, 10**6), "alert_bounce": (0, 100), "weekly_report": (0, 1),
    "retention_days": (1, 3650), "detail_retention_days": (1, 365),
}
CHOICE_SETTINGS = {"relay_tls": tuple(TLS_LEVELS), "guard_mode": guard.MODES}
MAX_BODY = 64 * 1024
OWN_PATHS = ("/api/password", "/api/2fa/setup", "/api/2fa/enable", "/api/2fa/disable")
NETWORKBOX_MAX = 2000        # Domains in der Liste „NetworkBox Domains“


class BodyLimit:
    """Reines ASGI: Anfragen mit mehr als `limit` Bytes Body -> 413, ohne sie ganz zu lesen
    (Content-Length vorab, bei chunked werden die gelesenen Bytes gezählt)."""

    def __init__(self, app, limit=MAX_BODY):
        self.app, self.limit = app, limit

    async def _reject(self, send):
        body = json.dumps({"detail": "Anfrage zu groß"}).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        cl = dict(scope.get("headers") or []).get(b"content-length")
        if cl is not None and (not cl.isdigit() or int(cl) > self.limit):
            return await self._reject(send)
        state = {"n": 0, "over": False, "started": False}

        async def limited_receive():
            msg = await receive()
            if msg["type"] == "http.request":
                state["n"] += len(msg.get("body", b""))
                if state["n"] > self.limit:
                    state["over"] = True
                    raise _TooLarge()
            return msg

        async def guarded_send(msg):
            if state["over"]:   # Antwort der App (z. B. 400 nach dem Abbruch) durch 413 ersetzen
                if msg["type"] == "http.response.start" and not state["started"]:
                    state["started"] = True
                    await self._reject(send)
                return
            if msg["type"] == "http.response.start":
                state["started"] = True
            await send(msg)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _TooLarge:
            if not state["started"]:
                state["started"] = True
                await self._reject(send)


class _TooLarge(Exception):
    pass


def parse_domains(value) -> list[str]:
    """Domains einer Anfrage, so geschrieben wie in der Statistik (logparse.domain_of)."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("Domains: Liste von Texten erwartet")
    out = [v.strip().lower().removeprefix("@").strip(".") for v in value]
    bad = [v for v, d in zip(value, out) if not DOMAIN_RE.fullmatch(d.removeprefix("*."))]
    if bad:
        raise ValueError("Ungültige Domain: " + ", ".join(b[:80] for b in bad[:5])
                         + (f" und {len(bad) - 5} weitere" if len(bad) > 5 else ""))
    return list(dict.fromkeys(out))


def versioned_index() -> str:
    """index.html mit Inhalts-Hash an den /static/-Adressen: nach einem Update lädt der Browser
    die neuen Dateien, statt alte aus dem Cache mit der neuen Seite zu mischen."""
    def add_hash(m):
        with open(os.path.join(STATIC, m[1]), "rb") as f:
            return f'"/static/{m[1]}?v={hashlib.sha256(f.read()).hexdigest()[:12]}"'
    with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as f:
        return re.sub(r'"/static/([\w.-]+)"', add_hash, f.read())


def create_app(cfg, db, core) -> FastAPI:
    app = FastAPI(title="smtp-relay", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimit)
    warned = []
    _nets = {}

    def nets_for(proxies) -> list:
        key = tuple(proxies)
        if key not in _nets:
            if len(_nets) > 4:
                _nets.clear()
            _nets[key] = [ipaddress.ip_network(p, strict=False) for p in key]
        return _nets[key]

    def trusted():
        return nets_for(cfg.trusted_proxies)    # liest die aktuelle Einstellung bei jeder Anfrage

    def _addr(value: str):
        try:
            a = ipaddress.ip_address(parse_ip(value))
        except ValueError:
            return None
        return a.ipv4_mapped if a.version == 6 and a.ipv4_mapped else a

    def is_trusted(peer, nets) -> bool:
        return peer is not None and any(peer in n for n in nets if n.version == peer.version)

    def client_ip(request: Request) -> str:
        ip = request.client.host if request.client else "?"
        fwd = request.headers.get("x-forwarded-for", "")
        if not fwd:
            return ip
        peer = _addr(ip)
        if is_trusted(peer, trusted()):
            last = _addr(fwd.split(",")[-1].strip())
            return str(last) if last is not None else ip
        if not warned:
            warned.append(1)
            log.warning("X-Forwarded-For von %s, das nicht unter den vertrauten Proxys steht – alle "
                        "Clients erscheinen dann mit der IP des Proxys (Login-Bremse sperrt alle "
                        "gemeinsam). Im Dashboard unter Einstellungen > Server > Vertraute Proxys "
                        "prüfen (trusted_proxies).", ip)
        return ip

    def user(request: Request) -> str:
        key = auth.session_key(db, request.cookies.get(COOKIE))
        acc = auth.account(db, key) if key is not None else None
        if not acc:
            raise HTTPException(401, "Nicht angemeldet")
        if request.method != "GET" and request.headers.get("x-requested-with") != "smtplb":
            raise HTTPException(403, "Ungültige Anfrage")
        # „Nur ansehen“: außer am eigenen Zugang darf nichts geändert werden
        if acc["role"] != "admin" and request.method != "GET" and request.url.path not in OWN_PATHS:
            raise HTTPException(403, "Dieser Zugang darf nur ansehen")
        request.state.key, request.state.role = key, acc["role"]
        return key or cfg.admin_user

    def admin(request: Request, who: str = Depends(user)) -> str:
        if request.state.role != "admin":
            raise HTTPException(403, "Nur für Administratoren")
        return who

    def check_relay_param(relay):
        if relay is not None and not 0 <= relay < 2**63:
            raise HTTPException(400, "Relay ungültig")

    def relay_or_404(relay_id: int) -> dict:
        for r in db.relays():
            if r["id"] == relay_id:
                return r
        raise HTTPException(404, "Relay nicht gefunden")

    @app.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = \
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
            resp.headers["X-App-Version"] = __version__     # offene Tabs erkennen daran ein Update
        elif request.url.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-cache"      # immer per ETag nachfragen
        return resp

    # ---------- Anmeldung ----------
    @app.get("/api/health")
    def api_health():
        # settings_in_db: Hostname, Netze … liegen in der DB – setup.sh entfernt sie dann aus .env
        return {"ok": True, "app": "smtplb", "version": __version__, "hostname": cfg.hostname,
                "settings_in_db": True}

    @app.get("/api/me")
    def me(request: Request):
        key = auth.session_key(db, request.cookies.get(COOKIE))
        acc = auth.account(db, key) if key is not None else None
        authed = acc is not None
        return {"authenticated": authed, "password_set": auth.has_admin_password(db),
                "user": (key or cfg.admin_user) if authed else None, "role": acc["role"] if acc else None,
                "totp": bool(acc["totp"]) if acc else None, "codes_left": len(acc["codes"]) if acc and acc["totp"] else None,
                "version": __version__, "hostname": cfg.hostname}

    @app.post("/api/login")
    def login(request: Request, response: Response, body: dict = Body(...)):
        ip = client_ip(request)
        # Versuch zählt schon vor der (teuren) Prüfung – auch bei parallelen Anfragen
        if not auth.begin_attempt(ip):
            raise HTTPException(429, "Zu viele Fehlversuche. Bitte in 10 Minuten erneut versuchen.")
        key = auth.find(db, cfg.admin_user, str(body.get("username", "")))
        if not auth.verify(db, key, str(body.get("password", ""))):
            db.audit(f"? ({ip})", "Anmeldung fehlgeschlagen")
            raise HTTPException(401, "Benutzername oder Passwort falsch")
        if auth.account(db, key)["totp"]:
            code = str(body.get("code") or "")
            if not code:
                return {"ok": False, "totp": True}      # Passwort stimmt, zweiter Faktor fehlt
            if not auth.check_second(db, key, code):
                db.audit(f"? ({ip})", "Anmeldung fehlgeschlagen", f"{key or cfg.admin_user}: Zwei-Faktor-Code falsch")
                raise HTTPException(401, "Der Code ist falsch oder schon benutzt")
        auth.clear_fails(ip)
        token = auth.create_session(db, key)
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie(COOKIE, token, max_age=auth.SESSION_TTL, httponly=True,
                            samesite="strict", secure=secure, path="/")
        db.audit(key or cfg.admin_user, "angemeldet", ip)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        auth.drop_session(db, request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/password")
    def password(request: Request, body: dict = Body(...), who: str = Depends(user)):
        confirm(request, body.get("current"))
        try:
            auth.set_password(db, request.state.key, str(body.get("new", "")))
        except ValueError as e:
            raise HTTPException(400, str(e))
        db.audit(who, "Passwort geändert")
        return {"ok": True}

    def confirm(request: Request, password):
        """Passwort des angemeldeten Kontos erneut prüfen, mit derselben Bremse wie die Anmeldung"""
        slot = "confirm " + (request.state.key or "")
        if not auth.begin_attempt(slot):
            raise HTTPException(429, "Zu viele Fehlversuche. Bitte in 10 Minuten erneut versuchen.")
        if not auth.verify(db, request.state.key, str(password or "")):
            raise HTTPException(400, "Aktuelles Passwort falsch")
        auth.clear_fails(slot)

    # ---------- Zwei-Faktor-Anmeldung (eigenes Konto) ----------
    @app.post("/api/2fa/setup")
    def totp_setup(request: Request, body: dict = Body(...), who: str = Depends(user)):
        confirm(request, body.get("password"))
        if auth.account(db, request.state.key)["totp"]:
            raise HTTPException(400, "Zwei-Faktor-Anmeldung ist schon eingeschaltet")
        secret = auth.begin_totp(db, request.state.key)
        name = urllib.parse.quote(f"smtp-relay {cfg.hostname}")
        uri = f"otpauth://totp/{name}:{urllib.parse.quote(who)}?secret={secret}&issuer={name}"
        svg = io.BytesIO()
        segno.make(uri, error="m").save(svg, kind="svg", scale=5, border=3, light="#ffffff")
        return {"secret": secret, "qr": "data:image/svg+xml;base64," + base64.b64encode(svg.getvalue()).decode()}

    @app.post("/api/2fa/enable")
    def totp_enable(request: Request, body: dict = Body(...), who: str = Depends(user)):
        codes = auth.enable_totp(db, request.state.key, str(body.get("code") or ""))
        if codes is None:
            raise HTTPException(400, "Der Code stimmt nicht. Geht die Uhr des Telefons richtig?")
        db.audit(who, "Zwei-Faktor eingeschaltet")
        return {"codes": codes}

    @app.post("/api/2fa/disable")
    def totp_disable(request: Request, body: dict = Body(...), who: str = Depends(user)):
        confirm(request, body.get("password"))
        auth.disable_totp(db, request.state.key)
        db.audit(who, "Zwei-Faktor ausgeschaltet")
        return {"ok": True}

    # ---------- Dashboard-Benutzer ----------
    def dash_user(name: str) -> str:
        key = name.strip().lower()
        if not db.one("SELECT 1 FROM dash_users WHERE username=?", (key,)):
            raise HTTPException(404, "Benutzer nicht gefunden")
        return key

    def role_of(body: dict) -> str:
        if body.get("role") not in auth.ROLES:
            raise HTTPException(400, "Rolle ungültig")
        return body["role"]

    @app.get("/api/users")
    def users(who: str = Depends(admin)):
        return {"main": {"username": cfg.admin_user, "totp": bool(db.get("admin_totp"))},
                "items": [{"username": r["username"], "role": r["role"], "created": r["created"], "totp": bool(r["totp"])}
                          for r in db.q("SELECT * FROM dash_users ORDER BY username")]}

    @app.post("/api/users")
    def user_add(body: dict = Body(...), who: str = Depends(admin)):
        name, role = str(body.get("username") or "").strip().lower(), role_of(body)
        if not USER_RE.match(name):
            raise HTTPException(400, "Benutzername ungültig (Kleinbuchstaben, Ziffern, . _ @ + -)")
        if name == cfg.admin_user.lower():
            raise HTTPException(409, "Dieser Name gehört dem Haupt-Admin")
        try:
            h = auth.hash_password(str(body.get("password") or ""))
            db.x("INSERT INTO dash_users(username,hash,role,created) VALUES(?,?,?,?)", (name, h, role, int(time.time())))
        except ValueError as e:
            raise HTTPException(400, str(e))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Benutzer existiert bereits")
        db.audit(who, "Dashboard-Benutzer angelegt", f"{name} ({role})")
        return {"ok": True}

    @app.put("/api/users/{name}")
    def user_edit(name: str, body: dict = Body(...), who: str = Depends(admin)):
        key, done = dash_user(name), []
        h = None
        if body.get("password"):
            try:
                h = auth.hash_password(str(body["password"]))
            except ValueError as e:
                raise HTTPException(400, str(e))
        if "role" in body:
            if key == who:
                raise HTTPException(400, "Die eigene Rolle lässt sich nicht ändern")
            auth.update(db, key, role=role_of(body))
            done.append(f"Rolle {body['role']}")
        if h:
            auth.update(db, key, hash=h)
            db.x("DELETE FROM sessions WHERE username=?", (key,))
            done.append("neues Passwort")
        if body.get("reset_2fa"):
            auth.disable_totp(db, key)
            done.append("Zwei-Faktor zurückgesetzt")
        db.audit(who, "Dashboard-Benutzer geändert", f"{key}: {', '.join(done) or 'nichts'}")
        return {"ok": True}

    @app.delete("/api/users/{name}")
    def user_delete(name: str, who: str = Depends(admin)):
        key = dash_user(name)
        if key == who:
            raise HTTPException(400, "Das eigene Konto lässt sich nicht löschen")
        db.x("DELETE FROM dash_users WHERE username=?", (key,))
        db.x("DELETE FROM sessions WHERE username=?", (key,))
        db.audit(who, "Dashboard-Benutzer gelöscht", key)
        return {"ok": True}

    # ---------- Übersicht ----------
    @app.get("/api/overview")
    def overview(who: str = Depends(user)):
        now = int(time.time())
        relays = db.relays()
        warm_days = db.get_int("warmup_days", 3)
        agent = agents.info(db, now)
        avoid = {}
        for a in db.q("SELECT * FROM provider_avoid ORDER BY provider"):
            avoid.setdefault(a["relay_id"], []).append({k: a[k] for k in ("provider", "since", "until", "detail")})
        counts = {}
        for win, key in ((3600, "h1"), (86400, "h24")):
            # INDEXED BY: der Planer wählt sonst einen Scan über deliveries_relay (Sekunden bei
            # großen Tabellen, und das alle 10 s je offenem Tab unter dem globalen DB-Lock)
            for row in db.q("SELECT relay_id, status, COUNT(*) c FROM deliveries "
                            "INDEXED BY deliveries_ts_rs WHERE ts>=? GROUP BY relay_id, status",
                            (now - win,)):
                counts.setdefault(row["relay_id"], {}).setdefault(key, {})[row["status"]] = row["c"]
        total = {k: sum(counts.get(r["id"], {}).get(k, {}).get("sent", 0) for r in relays)
                 for k in ("h1", "h24")}
        out = []
        for r in relays:
            c = counts.get(r["id"], {})
            last_err = db.one("SELECT ts, detail FROM deliveries WHERE relay_id=? AND status!='sent' "
                              "ORDER BY id DESC LIMIT 1", (r["id"],))
            out.append({
                "id": r["id"], "host": r["host"], "port": r["port"], "label": label(r),
                "public_ip": r["public_ip"], "state": state_of(r),
                "in_use": bool(r["active"]), "notice": notice_of(r), "size_limit": r["size_limit"],
                "dnsbl_ignore": r["dnsbl_ignore"],
                "block_reason": r["block_reason"], "block_until": r["block_until"],
                "block_auto": bool(r["block_auto"]), "block_ts": r["block_ts"],
                "healthy": bool(r["healthy"]), "health_msg": r["health_msg"],
                "health_ts": r["health_ts"], "active_since": r["active_since"],
                "dnsbl_listed": r["dnsbl_listed"], "dnsbl_note": r["dnsbl_note"],
                "dnsbl_ts": r["dnsbl_ts"],
                "h1": c.get("h1", {}), "h24": c.get("h24", {}),
                "share_h1": (c.get("h1", {}).get("sent", 0) / total["h1"]) if total["h1"] else 0,
                "share_h24": (c.get("h24", {}).get("sent", 0) / total["h24"]) if total["h24"] else 0,
                "last_error": dict(last_err) if last_err else None,
                "agent": agent.get(r["id"]), "avoid": avoid.get(r["id"], []),
                # schonendes Hochfahren: Prozent der normalen Last, None = nicht im Hochfahren
                "warmup": {"percent": warm_step(r, warm_days, now)[0], "next": warm_step(r, warm_days, now)[1],
                           "full": r["warm"] + warm_days * 86400 if r["warm"] > 0 else None}
                if r["warm"] and warm_days > 0 else None,
            })
        # genaue Zahl (Detailzeilen sind je Client und Stunde begrenzt); dieselben 24 Stunden-Buckets
        # wie /api/rejections?range=24h
        rejected = db.one("SELECT COALESCE(SUM(count), 0) c FROM agg_reject WHERE hour>=?",
                          (buckets(RANGES["24h"])[0][0],))["c"]
        return {
            "relays": out, "now": now, "queue": core.postfix.queue_count(),
            "message_size_limit": size_limit(cfg, relays),
            "message_size_limit_config": cfg.message_size_limit,
            "target_active": target_count(len(relays), db.get_int("active_percent", 50)),
            "active_percent": db.get_int("active_percent", 50),
            "total_h1": total["h1"], "total_h24": total["h24"], "rejected_h24": rejected,
            "dnsbl_enabled": bool(db.get_int("dnsbl_enabled", 1)),
            "dnsbl_auto_block": bool(db.get_int("dnsbl_auto_block", 1)),
            "dnsbl_threshold": db.get_int("dnsbl_threshold", 1),
            # für die Hinweise bei der Ersteinrichtung (keine Relays / niemand darf einliefern)
            "mynetworks": settings.get(cfg, "mynetworks"),
            "smtp_users": db.one("SELECT COUNT(*) c FROM smtp_users")["c"],
            "smtp_port": cfg.smtp_port, "submission_port": cfg.submission_port,
        }

    # ---------- Relays ----------
    def relay_fields(body: dict) -> tuple[str, int, str]:
        host = str(body.get("host") or "").strip().lower()
        try:
            port = int(body.get("port", 25))
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, "Port ungültig")
        if not valid_host(host) or not 1 <= port <= 65535:
            raise HTTPException(400, "Hostname oder Port ungültig")
        ip = str(body.get("public_ip", "") or "").strip()
        if ip:
            try:
                ip = parse_ip(ip)
            except ValueError:
                raise HTTPException(400, "Öffentliche IP ungültig")
        return host, port, ip

    def probe_soon(relay_id: int):
        """Neues/geändertes Relay sofort prüfen (im Hintergrund, die Prüfung dauert bis 20 s)."""
        threading.Thread(target=core.check_health, kwargs={"only": [relay_id]}, daemon=True,
                         name="probe").start()

    app.state.probe_soon = probe_soon

    @app.post("/api/relays")
    def relay_add(body: dict = Body(...), who: str = Depends(user)):
        host, port, ip = relay_fields(body)
        try:
            # healthy=0 bis zur ersten Prüfung: ein Tippfehler erscheint nie als "ok"
            rid = db.x("INSERT INTO relays(host,port,public_ip,healthy) VALUES(?,?,?,0)",
                       (host, port, ip)).lastrowid
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Relay existiert bereits")
        db.audit(who, "Relay angelegt", f"{host}:{port}")
        core.reconcile()
        app.state.probe_soon(rid)
        core.wake_dnsbl.set()
        return {"ok": True}

    @app.put("/api/relays/{relay_id}")
    def relay_edit(relay_id: int, body: dict = Body(...), who: str = Depends(user)):
        old = relay_or_404(relay_id)
        host, port, ip = relay_fields(body)
        same = "host=? AND port=?"
        try:
            # anderer Host/Port -> Erreichbarkeit, IP, SIZE und Blacklist-Ergebnisse gelten nicht mehr
            db.x("UPDATE relays SET host=?, port=?, public_ip=?, "
                 f"healthy=CASE WHEN {same} THEN healthy ELSE 0 END, "
                 f"health_fails=CASE WHEN {same} THEN health_fails ELSE 0 END, "
                 f"health_oks=CASE WHEN {same} THEN health_oks ELSE 0 END, "
                 f"health_msg=CASE WHEN {same} THEN health_msg ELSE '' END, "
                 f"health_ts=CASE WHEN {same} THEN health_ts ELSE NULL END, "
                 f"size_limit=CASE WHEN {same} THEN size_limit ELSE 0 END, "
                 "last_ip=CASE WHEN host=? THEN last_ip ELSE '' END, "
                 "dnsbl_listed=CASE WHEN host=? AND public_ip=? THEN dnsbl_listed ELSE '[]' END, "
                 "dnsbl_ignore=CASE WHEN host=? AND public_ip=? THEN dnsbl_ignore ELSE '[]' END "
                 "WHERE id=?", (host, port, ip, *(host, port) * 6, host, host, ip, host, ip, relay_id))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Relay existiert bereits")
        db.audit(who, "Relay geändert", f"{host}:{port}")
        core.reconcile()
        if (host, port) != (old["host"], old["port"]):
            app.state.probe_soon(relay_id)
        core.wake_dnsbl.set()
        return {"ok": True}

    @app.delete("/api/relays/{relay_id}")
    def relay_delete(relay_id: int, who: str = Depends(user)):
        r = relay_or_404(relay_id)
        db.x("DELETE FROM relays WHERE id=?", (relay_id,))
        db.audit(who, "Relay gelöscht", label(r))
        core.reconcile()
        return {"ok": True}

    # ---------- Agent auf dem Relay ----------
    @app.post("/api/relays/{relay_id}/agent")
    def agent_code(relay_id: int, who: str = Depends(user)):
        r = relay_or_404(relay_id)
        db.audit(who, "Agent-Einrichtung gestartet", label(r))
        return {"code": agents.new_code(db, relay_id), "valid_seconds": agents.CODE_TTL}

    @app.delete("/api/relays/{relay_id}/agent")
    def agent_remove(relay_id: int, who: str = Depends(user)):
        r = relay_or_404(relay_id)
        db.x("DELETE FROM agents WHERE relay_id=?", (relay_id,))
        db.audit(who, "Agent getrennt", label(r))
        return {"ok": True}

    @app.get("/agent/{name}")
    def agent_file(name: str):
        """Installationsskript und Agent (ohne Anmeldung, enthalten nichts Geheimes)"""
        if name not in ("install.sh", "agent.py"):
            raise HTTPException(404, "Nicht gefunden")
        with open(os.path.join(AGENT, name), encoding="utf-8") as f:
            return PlainTextResponse(f.read(), headers={"Cache-Control": "no-cache"})

    @app.post("/api/agent/pair")
    def agent_pair(request: Request, body: dict = Body(...)):
        ip = client_ip(request)
        if not auth.begin_attempt("agent " + ip):
            raise HTTPException(429, "Zu viele Fehlversuche. Bitte in 10 Minuten erneut versuchen.")
        got = agents.pair(db, str(body.get("code", "")))
        if not got:
            raise HTTPException(403, "Einrichtungscode ungültig oder abgelaufen")
        auth.clear_fails("agent " + ip)
        name = label(relay_or_404(got[0]))
        db.audit("system", "Agent verbunden", f"{name} ({ip})")
        return {"token": got[1], "relay": name}

    @app.post("/api/agent/report")
    def agent_report(request: Request, body: dict = Body(...)):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        rid = agents.relay_of(db, token.strip()) if scheme.lower() == "bearer" else None
        if rid is None:
            raise HTTPException(401, "Schlüssel ungültig")
        try:
            agents.report(db, rid, body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.get("/api/final")
    def final(range: str = "24h", relay: int | None = None, provider: str = "", category: str = "", q: str = "",
              limit: int = 200, who: str = Depends(user)):
        """Endgültige Ergebnisse von den Relays: je Anbieter und Relay, dazu die einzelnen Fehler."""
        check_relay_param(relay)
        if range not in RANGES:
            raise HTTPException(400, "Zeitraum ungültig")
        if len(q) > 200 or len(provider) > 50 or category and category not in agents.CATEGORIES:
            raise HTTPException(400, "Filter ungültig")
        since = buckets(RANGES[range])[0][0]
        cells = [dict(r) for r in db.q(
            "SELECT relay_id, provider, status, category, SUM(count) count FROM agg_final WHERE hour>=? "
            "GROUP BY relay_id, provider, status, category", (since,))]
        where, args = ["r.ts>=?", "r.status!='sent'"], [since]
        for col, v in (("relay_id", relay), ("provider", provider), ("category", category)):
            if v not in (None, ""):
                where.append(f"r.{col}=?")
                args.append(v)
        if q.strip():
            cols = ("sender", "rcpt_domain", "detail", "client", "sasl_user", "rqid", "mx")
            where.append("(" + " OR ".join(f"LOWER(r.{c}) LIKE ? ESCAPE '\\'" for c in cols) + ")")
            args += [like_pattern(q)] * len(cols)
        rows = db.q(f"SELECT r.* FROM relay_results r WHERE {' AND '.join(where)} ORDER BY r.ts DESC, r.id DESC LIMIT ?",
                    [*args, min(max(limit, 1), 1000)])
        now = int(time.time())
        return {"range": range, "since": since, "cells": cells, "items": [dict(r) for r in rows],
                "agents": agents.info(db, now), "version": agents.current_version(),
                "relays": [{"id": r["id"], "label": label(r)} for r in db.relays()],
                "avoid": [dict(a) for a in db.q("SELECT * FROM provider_avoid ORDER BY provider, relay_id")],
                "detail_retention_days": db.get_int("detail_retention_days", 14)}

    @app.delete("/api/avoid")
    def avoid_clear(relay: int, provider: str, who: str = Depends(user)):
        check_relay_param(relay)
        r = relay_or_404(relay)
        if db.x("DELETE FROM provider_avoid WHERE relay_id=? AND provider=?", (relay, provider)).rowcount:
            # die bisherigen Ablehnungen sollen nicht sofort wieder dazu führen
            db.set(f"avoid_from:{relay}:{provider}", int(time.time()))
            db.audit(who, "Anbieter wieder freigegeben", f"{label(r)}: {provider}")
            core.reconcile()
        return {"ok": True}

    @app.post("/api/relays/{relay_id}/block")
    def relay_block(relay_id: int, body: dict = Body(...), who: str = Depends(user)):
        relay_or_404(relay_id)
        until = body.get("until")
        if until is not None:
            try:
                until = int(until)
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(400, "Ablaufdatum ungültig")
            if until <= time.time():
                raise HTTPException(400, "Ablaufdatum liegt in der Vergangenheit")
            if until > time.time() + MAX_BLOCK_SECONDS:
                raise HTTPException(400, "Ablaufdatum liegt zu weit in der Zukunft")
        reason = str(body.get("reason") or "").strip() or "manuell gesperrt"
        core.block(relay_id, who, reason, until)
        return {"ok": True}

    @app.post("/api/relays/{relay_id}/unblock")
    def relay_unblock(relay_id: int, who: str = Depends(user)):
        relay_or_404(relay_id)
        core.unblock(relay_id, who, manual=True)
        return {"ok": True}

    @app.post("/api/check")
    def check_now(who: str = Depends(user)):
        core.check_health()
        core.wake_dnsbl.set()
        return {"ok": True}

    # ---------- Statistik ----------
    def buckets(span: int) -> tuple[list[int], int, bool]:
        """-> (Bucket-Anfänge, Ende, täglich?). Bis 7 Tage stündlich, darüber je Kalendertag."""
        now = int(time.time())
        daily = span > 7 * 86400
        if daily:
            lt = time.localtime(now)
            end = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, 0, 0, 0, 0, 0, -1)))
            days = span // 86400
            starts = [int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - days + 1 + i,
                                       0, 0, 0, 0, 0, -1))) for i in range_(days)]
        else:
            end = now - now % 3600 + 3600
            starts = list(range_(end - span, end, 3600))
        return starts, end, daily

    def like_pattern(q: str) -> str:
        esc = q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return "%" + esc + "%"

    @app.get("/api/stats")
    def stats(range: str = "24h", relay: int | None = None, who: str = Depends(user)):
        check_relay_param(relay)
        span = RANGES.get(range)
        if not span:
            raise HTTPException(400, "Zeitraum ungültig")
        starts, end, daily = buckets(span)
        since = starts[0]
        where, args = "hour>=?", [since]
        if relay is not None:
            where += " AND relay_id=?"
            args.append(relay)
        per_bucket = {s: {"t": s, "sent": 0, "deferred": 0, "bounced": 0, "rejected": 0} for s in starts}
        import bisect
        for row in db.q(f"SELECT hour, status, SUM(count) c FROM agg_hour WHERE {where} "
                        "GROUP BY hour, status", args):
            i = bisect.bisect_right(starts, row["hour"]) - 1
            if i >= 0 and row["status"] in per_bucket[starts[i]]:
                per_bucket[starts[i]][row["status"]] += row["c"]

        listed = db.get("networkbox_domains").split()
        match = domain_matcher(listed)
        boxed = {col: json.dumps([r["n"] for r in db.q(
            f"SELECT DISTINCT {col} n FROM agg_hour WHERE {where}", args) if match(r["n"])]) if listed else "[]"
                 for col in ("sender_domain", "rcpt_domain")}

        def domains(col):
            """Rangliste ohne NetworkBox Domains (vor dem LIMIT, damit andere nachrücken)"""
            return top(col, w=f"{where} AND {col} NOT IN (SELECT value FROM json_each(?))", a=[*args, boxed[col]])

        def hidden(col):
            return dict(db.one(f"SELECT COUNT(DISTINCT {col}) domains, COALESCE(SUM(count),0) total FROM agg_hour "
                               f"WHERE {where} AND {col} IN (SELECT value FROM json_each(?))", [*args, boxed[col]]))

        def top(col, table="agg_hour", w=where, a=args, extra=""):
            return [dict(r) for r in db.q(
                f"SELECT {col} AS name{extra}, "
                "SUM(CASE WHEN status='sent' THEN count ELSE 0 END) sent, "
                "SUM(CASE WHEN status='deferred' THEN count ELSE 0 END) deferred, "
                "SUM(CASE WHEN status='bounced' THEN count ELSE 0 END) bounced, "
                "SUM(CASE WHEN status='rejected' THEN count ELSE 0 END) rejected, "
                f"SUM(count) total FROM {table} WHERE {w} GROUP BY {col}{extra and ', sasl_user'} "
                "ORDER BY total DESC LIMIT 15", a)]

        totals = {"sent": 0, "deferred": 0, "bounced": 0, "rejected": 0, "bytes": 0}
        for row in db.q(f"SELECT status, SUM(count) c, SUM(bytes) b FROM agg_hour WHERE {where} "
                        "GROUP BY status", args):
            if row["status"] in totals:
                totals[row["status"]] = row["c"]
            totals["bytes"] += row["b"] or 0
        names = {r["id"]: label(r) for r in db.relays()}
        per_relay = [dict(r, name=names.get(r["name"], "gelöschtes Relay"), id=r["name"])
                     for r in top("relay_id") if r["name"] != 0] if relay is None else []
        return {
            "range": range, "bucket": "day" if daily else "hour", "since": since, "until": end,
            "timeline": [per_bucket[s] for s in starts], "totals": totals,
            "senders": domains("sender_domain"), "recipients": domains("rcpt_domain"),
            # ausgeblendet, in timeline und totals aber mitgezählt
            "networkbox": {"listed": len(listed),
                           "senders": hidden("sender_domain"), "recipients": hidden("rcpt_domain")},
            "clients": top("client", "agg_client", "hour>=?", [since], ", sasl_user")
            if relay is None else [],
            "relays": per_relay,
        }

    @app.get("/api/stats/addresses")
    def stats_addresses(domain: str, kind: str, range: str = "24h", relay: int | None = None,
                        who: str = Depends(user)):
        """Die einzelnen Adressen einer Domain aus /api/stats (gleicher Zeitraum, gleiche Zählweise)."""
        check_relay_param(relay)
        span = RANGES.get(range)
        if not span:
            raise HTTPException(400, "Zeitraum ungültig")
        if kind not in ("sender", "rcpt"):
            raise HTTPException(400, "Art ungültig (erlaubt: sender, rcpt)")
        if not domain or len(domain) > 255:
            raise HTTPException(400, "Domain ungültig")
        starts, end, _ = buckets(span)
        since = starts[0]
        only, rel = ("", []) if relay is None else (" AND relay_id=?", [relay])
        # je Stunde ein gezielter Zugriff über den Primärschlüssel statt die ganze Tabelle zu lesen
        rows = db.q(
            "WITH RECURSIVE h(hour) AS (SELECT ? UNION ALL SELECT hour+3600 FROM h WHERE hour+3600<?) "
            "SELECT address AS name, "
            "SUM(CASE WHEN status='sent' THEN count ELSE 0 END) sent, "
            "SUM(CASE WHEN status='deferred' THEN count ELSE 0 END) deferred, "
            "SUM(CASE WHEN status='bounced' THEN count ELSE 0 END) bounced, "
            "SUM(count) total, COUNT(*) OVER () addresses, SUM(SUM(count)) OVER () known "
            "FROM h CROSS JOIN agg_addr a ON a.hour=h.hour AND a.kind=? AND a.domain=?" + only +
            " GROUP BY address ORDER BY total DESC, address LIMIT ?",
            [-(-since // 3600) * 3600, end, kind, domain, *rel, ADDRESS_ROWS])
        total = db.one(f"SELECT COALESCE(SUM(count),0) c FROM agg_hour WHERE hour>=? AND {kind}_domain=?" + only,
                       [since, domain, *rel])["c"]
        return {"range": range, "kind": kind, "domain": domain, "total": total,
                "addresses": rows[0]["addresses"] if rows else 0,
                # vor dem Update auf 1.4 gezählt, Adresse nicht mehr im Log
                "unknown": max(0, total - (rows[0]["known"] if rows else 0)),
                "items": [{k: r[k] for k in ("name", "sent", "deferred", "bounced", "total")} for r in rows]}

    @app.get("/api/deliveries")
    def deliveries(status: str = "", q: str = "", relay: int | None = None, limit: int = 200,
                   rejected: bool = True, who: str = Depends(user)):
        """rejected=0: ohne abgelehnte Einlieferungen (eine Flut davon verdrängt sonst die Zustellungen)."""
        check_relay_param(relay)
        where, args = ["1=1"], []
        if status in ("sent", "deferred", "bounced", "rejected"):
            where.append("status=?"); args.append(status)
        elif status == "problems":
            where.append("status!='sent'")
        if not rejected:
            where.append("status!='rejected'")
        if relay is not None:
            where.append("relay_id=?"); args.append(relay)
        if q.strip():
            like = like_pattern(q)
            where.append("(sender_domain LIKE ? ESCAPE '\\' OR rcpt_domain LIKE ? ESCAPE '\\' OR "
                         "client LIKE ? ESCAPE '\\' OR sasl_user LIKE ? ESCAPE '\\' OR "
                         "qid LIKE ? ESCAPE '\\' OR LOWER(detail) LIKE ? ESCAPE '\\')")
            args += [like] * 6
        names = {r["id"]: label(r) for r in db.relays()}
        rows = db.q(f"SELECT * FROM deliveries WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
                    args + [min(max(limit, 1), 1000)])
        return {"items": [dict(r, relay=names.get(r["relay_id"], "") if r["relay_id"] else "")
                          for r in rows],
                "detail_retention_days": db.get_int("detail_retention_days", 14)}

    # ---------- SPF, DKIM, DMARC ----------
    @app.get("/api/domains")
    def domain_list(who: str = Depends(user)):
        return domains.listing(db, int(time.time()))

    @app.post("/api/domains/check")
    def domain_check(body: dict = Body(...), who: str = Depends(user)):
        d = str(body.get("domain") or "").strip().lower()
        if not domains.NAME_RE.fullmatch(d) or not db.one("SELECT 1 FROM agg_hour WHERE sender_domain=? LIMIT 1", (d,)):
            raise HTTPException(400, "Domain ungültig oder nicht unter den Absendern")
        return {"result": domains.check(db, dnsbl.make_resolver(cfg.dns_port)[0], d, domains.relay_ips(db))}

    # ---------- Relay-Historie, Verursacher ----------
    @app.get("/api/history")
    def relay_history(range: str = "30d", who: str = Depends(user)):
        if range not in RANGES:
            raise HTTPException(400, "Zeitraum ungültig")
        now = int(time.time())
        since = now - RANGES[range]
        return {"range": range, "since": since, "until": now, "relays": history.timeline(db, since, now)}

    @app.get("/api/culprits")
    def culprits(relay: int, until: int | None = None, hours: int = 24, who: str = Depends(user)):
        """Wer hat vor `until` (z. B. Beginn einer Listung) am auffälligsten über das Relay verschickt?"""
        check_relay_param(relay)
        r = relay_or_404(relay)
        now = int(time.time())
        until = now if until is None else until
        if not 1 <= hours <= 168 or not 0 < until <= now + 3600:
            raise HTTPException(400, "Zeitraum ungültig")
        return {"relay": relay, "label": label(r), "hours": hours, **history.culprits(db, relay, until, hours)}

    # ---------- Abgelehnte Einlieferungen ----------
    @app.get("/api/rejections")
    def rejections(range: str = "24h", reason: str = "", service: str = "", client: str = "", q: str = "",
                   limit: int = 200, who: str = Depends(user)):
        span = RANGES.get(range)
        if not span:
            raise HTTPException(400, "Zeitraum ungültig")
        if reason and reason not in REASONS:
            raise HTTPException(400, "Grund ungültig (erlaubt: " + ", ".join(REASONS) + ")")
        if service and service not in SERVICES:
            raise HTTPException(400, "Dienst ungültig (erlaubt: smtp, submission)")
        if client and client not in CLIENT_BUCKETS:
            try:
                client = parse_ip(client)
            except ValueError:
                raise HTTPException(400, "Client ungültig (erlaubt: eine IP-Adresse, "
                                    + ", ".join(CLIENT_BUCKETS) + ")")
        if len(q) > 200:
            raise HTTPException(400, "Suchbegriff zu lang")
        starts, end, daily = buckets(span)
        since = starts[0]
        import bisect
        # Zusammenfassung aus agg_reject: genaue Zahlen, unabhängig von der Begrenzung der Detailzeilen
        by_reason = {r: 0 for r in REASONS}
        by_service = {s: 0 for s in SERVICES}
        timeline = {s: {"t": s, "total": 0, "reasons": {}} for s in starts}
        for row in db.q("SELECT hour, reason, service, SUM(count) c FROM agg_reject WHERE hour>=? "
                        "GROUP BY hour, reason, service", (since,)):
            rsn = row["reason"] if row["reason"] in by_reason else "other"
            by_reason[rsn] += row["c"]
            if row["service"] in by_service:
                by_service[row["service"]] += row["c"]
            i = bisect.bisect_right(starts, row["hour"]) - 1
            if i >= 0:
                b = timeline[starts[i]]
                b["total"] += row["c"]
                b["reasons"][rsn] = b["reasons"].get(rsn, 0) + row["c"]
        total = sum(by_reason.values())
        top = db.q("SELECT client, SUM(count) total FROM agg_reject WHERE hour>=? GROUP BY client "
                   "ORDER BY total DESC, client LIMIT 15", (since,))
        clients = []
        if top:
            names = [r["client"] for r in top]
            detail = {}
            for row in db.q(f"SELECT client, reason, service, SUM(count) c FROM agg_reject WHERE hour>=? "
                            f"AND client IN ({','.join('?' * len(names))}) GROUP BY client, reason, service",
                            (since, *names)):
                d = detail.setdefault(row["client"], {"reasons": {}, "services": set()})
                rsn = row["reason"] if row["reason"] in by_reason else "other"
                d["reasons"][rsn] = d["reasons"].get(rsn, 0) + row["c"]
                if row["service"]:
                    d["services"].add(row["service"])
            for r in top:
                d = detail.get(r["client"], {"reasons": {}, "services": set()})
                main = max(d["reasons"].items(), key=lambda kv: (kv[1], -REASONS.index(kv[0])),
                           default=("other", 0))[0]
                last = db.one("SELECT ts FROM deliveries WHERE status='rejected' AND client=? "
                              "ORDER BY ts DESC LIMIT 1", (r["client"],))
                clients.append({"client": r["client"], "count": r["total"], "reason": main,
                                "reasons": d["reasons"], "services": sorted(d["services"]),
                                "last_ts": last["ts"] if last else None})
        # Einzelne Ablehnungen (höchstens REJECT_ROWS_PER_HOUR je Client und Stunde gespeichert)
        where, args = ["status='rejected'", "ts>=?"], [since]
        if reason:
            where.append("reason=?"); args.append(reason)
        if service:
            where.append("service=?"); args.append(service)
        if client:      # genau dieser Client (q findet auch Teile: .1 in .10)
            where.append("client=?"); args.append(client)
        if q.strip():
            where.append("(client LIKE ? ESCAPE '\\' OR sasl_user LIKE ? ESCAPE '\\' OR "
                         "sender_domain LIKE ? ESCAPE '\\' OR rcpt_domain LIKE ? ESCAPE '\\' OR "
                         "LOWER(detail) LIKE ? ESCAPE '\\')")
            args += [like_pattern(q)] * 5
        rows = db.q("SELECT id, ts, reason, service, client, sasl_user, sender_domain, rcpt_domain, dsn, "
                    f"detail FROM deliveries INDEXED BY {'deliveries_rejected' if client else 'deliveries_rejected_ts'} "
                    f"WHERE {' AND '.join(where)} "
                    "ORDER BY ts DESC, id DESC LIMIT ?", args + [min(max(limit, 1), 1000)])
        stored = db.one("SELECT COUNT(*) c FROM deliveries INDEXED BY deliveries_rejected_ts "
                        "WHERE status='rejected' AND ts>=?", (since,))["c"]
        return {
            "range": range, "bucket": "day" if daily else "hour", "since": since, "until": end,
            "total": total, "reasons": by_reason, "services": by_service,
            "timeline": [timeline[s] for s in starts], "clients": clients,
            "items": [dict(r, reason=r["reason"] if r["reason"] in by_reason else "other") for r in rows],
            "stored": stored, "not_stored": max(0, total - stored),
            "detail_retention_days": db.get_int("detail_retention_days", 14),
            "retention_days": db.get_int("retention_days", 90),
            "smtp_port": cfg.smtp_port, "submission_port": cfg.submission_port,
            "mynetworks": settings.get(cfg, "mynetworks"),
        }

    # ---------- Warteschlange ----------
    @app.get("/api/queue")
    def queue(who: str = Depends(user)):
        # bei Fehler: {"count": None, "error": ...} – die Oberfläche zeigt "nicht lesbar", nie 0
        return core.postfix.queue()

    @app.post("/api/queue/flush")
    def queue_flush(who: str = Depends(user)):
        core.postfix.flush()
        db.audit(who, "Warteschlange angestoßen")
        return {"ok": True}

    # ---------- Einstellungen ----------
    @app.get("/api/settings")
    def settings_get(who: str = Depends(user)):
        out = {k: db.get_int(k) for k in INT_SETTINGS}
        out["dnsbl_zones"] = db.get("dnsbl_zones")
        out["notify_email"], out["notify_sender"] = db.get("notify_email"), notify.sender(cfg)
        out["notify_from"], out["notify_default"] = db.get("notify_from"), f"notify@{cfg.hostname}"
        for k, allowed in CHOICE_SETTINGS.items():
            v = db.get(k)
            out[k] = v if v in allowed else allowed[0]
        out["guard_ignore"] = db.get("guard_ignore").split()
        # Webhook-Adressen und Bot-Token sind geheim: nur anzeigen, dass und wohin
        out["webhook_type"], out["webhook_chat"] = db.get("webhook_type"), db.get("webhook_chat")
        out["webhook_set"] = bool(db.get("webhook_url"))
        out["networkbox_domains"] = db.get("networkbox_domains").split()
        out["spamhaus_dqs_key_set"] = bool(db.get("spamhaus_dqs_key"))
        # Server-Einstellungen (Datenbank; mynetworks ohne das immer erlaubte Loopback)
        out.update(settings.current(cfg))
        out["message_size_limit_effective"] = size_limit(cfg, db.relays())
        # nur lesen: stehen in .env
        out["smtp_port"], out["submission_port"] = cfg.smtp_port, cfg.submission_port
        out["http_port"], out["http_bind"] = cfg.http_port, cfg.http_bind
        return out

    def proxy_warning(request: Request, old: list, new: list) -> str | None:
        """Kam diese Anfrage über einen bisher vertrauten Proxy, der jetzt fehlt? (erlaubt, aber
        der Admin soll wissen, dass die Login-Bremse ab jetzt alle Clients gemeinsam zählt)"""
        if not request.headers.get("x-forwarded-for") or not request.client:
            return None
        peer = _addr(request.client.host)
        if is_trusted(peer, nets_for(old)) and not is_trusted(peer, nets_for(new)):
            return (f"Diese Anfrage kam über den Proxy {peer}, der jetzt nicht mehr zu den vertrauten "
                    "Proxys gehört. Ab sofort erscheinen alle Dashboard-Nutzer mit dessen IP: Fünf "
                    "falsche Passwörter von irgendwem sperren die Anmeldung dann für alle für "
                    "10 Minuten. War das ein Versehen, die Adresse wieder eintragen.")
        return None

    @app.put("/api/settings")
    def settings_put(request: Request, body: dict = Body(...), who: str = Depends(user)):
        # 1. alles prüfen (400 = nichts übernommen), 2. gemeinsam speichern, 3. Postfix anpassen
        try:
            server = settings.parse_changes(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if db.one("SELECT 1 FROM dash_users WHERE username=?", (str(server.get("admin_user", "")).lower(),)):
            raise HTTPException(400, "Admin-Benutzername: Es gibt schon einen Dashboard-Benutzer mit diesem Namen")
        plain = {}
        for k, (lo, hi) in INT_SETTINGS.items():
            if k in body:
                try:
                    v = int(body[k])
                except (TypeError, ValueError, OverflowError):
                    raise HTTPException(400, f"{k}: Zahl erwartet")
                if not lo <= v <= hi:
                    raise HTTPException(400, f"{k}: erlaubt ist {lo} bis {hi}")
                plain[k] = str(v)
        for k, allowed in CHOICE_SETTINGS.items():
            if k in body:
                v = str(body[k] or "")
                if v not in allowed:
                    raise HTTPException(400, f"{k}: erlaubt ist {', '.join(allowed)}")
                plain[k] = v
        if "notify_email" in body:
            try:
                plain["notify_email"] = notify.parse_address(body["notify_email"])
            except ValueError as e:
                raise HTTPException(400, str(e))
        if "notify_from" in body:
            try:
                plain["notify_from"] = notify.parse_address(body["notify_from"], "Absenderadresse")
            except ValueError as e:
                raise HTTPException(400, str(e))
        if "guard_ignore" in body:
            try:
                plain["guard_ignore"] = guard.parse_ignore(body["guard_ignore"])
            except ValueError as e:
                raise HTTPException(400, str(e))
        if any(k in body for k in ("webhook_type", "webhook_url", "webhook_chat")):
            kind = str(body.get("webhook_type", db.get("webhook_type")) or "")
            if kind not in alerts.WEBHOOKS:
                raise HTTPException(400, "Webhook: Art ungültig")
            same = kind == db.get("webhook_type")
            url = str(body.get("webhook_url") or "").strip() or (db.get("webhook_url") if same else "")
            chat = str(body.get("webhook_chat", db.get("webhook_chat")) or "").strip() if kind == "telegram" else ""
            try:
                alerts.parse_webhook(kind, url, chat)
            except ValueError as e:
                raise HTTPException(400, str(e))
            plain.update(webhook_type=kind, webhook_url=url if kind else "", webhook_chat=chat)
        if "dnsbl_zones" in body:
            zones = [z for z in re.split(r"[,\s]+", str(body["dnsbl_zones"] or "").lower()) if z]
            bad = [z for z in zones if not dnsbl.ZONE_RE.match(z)]
            if bad:
                raise HTTPException(400, "Ungültige Blacklist-Zone: " + ", ".join(bad))
            plain["dnsbl_zones"] = " ".join(dict.fromkeys(zones))
        if "spamhaus_dqs_key" in body:
            key = str(body["spamhaus_dqs_key"] or "").strip().lower()
            if key and not dnsbl.DQS_KEY_RE.fullmatch(key):
                raise HTTPException(400, "Spamhaus-DQS-Key ungültig")
            plain["spamhaus_dqs_key"] = key

        def show(k, v):
            if k == "dnsbl_zones":
                return k
            if k in ("webhook_url", "guard_ignore"):
                return k
            if k == "spamhaus_dqs_key":
                return k + (" gesetzt" if v else " entfernt")
            return f"{k}={v}"

        with core.lock:     # kein reconcile() mit halb geänderten Werten, keine zweite Änderung dazwischen
            old = {k: db.get(k) for k in plain}
            plain = {k: v for k, v in plain.items() if v != old[k]}
            diffs = settings.diff(cfg, server)
            if not plain and not diffs:
                return {"ok": True}
            with db.tx():
                for k, v in plain.items():
                    db.set(k, v)
                settings.store(db, diffs)
                db.audit(who, "Einstellungen geändert", ", ".join(
                    [show(k, v) for k, v in plain.items()]
                    + [f"{k}: {settings.show(k, a)} → {settings.show(k, b)}" for k, a, b in diffs]))
            settings.assign(cfg, diffs)
            cfg.notify_from = db.get("notify_from")
            if "guard_ignore" in plain:
                guard.release_ignored(db, cfg, who)
            # schreibt main.cf neu und lädt Postfix neu (inet_protocols: stop + start)
            core.reconcile()
            if core.postfix.start_failed and any(k == "inet_protocols" for k, _, _ in diffs):
                back = [(k, b, a) for k, a, b in diffs]
                with db.tx():
                    for k in plain:
                        db.set(k, old[k])
                    settings.store(db, back)
                    db.audit("system", "Einstellungen zurückgenommen",
                             f"Postfix startet mit inet_protocols = {cfg.inet_protocols} nicht")
                failed = cfg.inet_protocols
                settings.assign(cfg, back)
                cfg.notify_from = db.get("notify_from")
                core.reconcile()
                raise HTTPException(400, f"IP-Protokolle: Postfix startet mit „{failed}“ auf diesem Server nicht "
                                         "(fehlt das Protokoll?). Alle Änderungen wurden zurückgenommen.")
        core.wake_dnsbl.set()
        warning = next((proxy_warning(request, a, b) for k, a, b in diffs if k == "trusted_proxies"), None)
        return {"ok": True, "warning": warning} if warning else {"ok": True}

    @app.post("/api/networkbox-domains")
    def networkbox_change(body: dict = Body(...), who: str = Depends(user)):
        """{"add": [...], "remove": [...]}: nur die Änderung, damit gleichzeitige Änderungen erhalten bleiben."""
        try:
            add, remove = parse_domains(body.get("add")), parse_domains(body.get("remove"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        with db.tx():
            old = set(db.get("networkbox_domains").split())
            new = (old - set(remove)) | set(add)
            if len(new) > NETWORKBOX_MAX:
                raise HTTPException(400, f"Höchstens {NETWORKBOX_MAX} NetworkBox Domains möglich")
            if new != old:
                db.set("networkbox_domains", " ".join(sorted(new)))

                def names(what, ds):
                    ds = sorted(ds)
                    more = f" und {len(ds) - 10} weitere" if len(ds) > 10 else ""
                    return [f"{what}: {', '.join(ds[:10])}{more}"] if ds else []
                db.audit(who, "NetworkBox Domains geändert",
                         "; ".join(names("hinzugefügt", new - old) + names("entfernt", old - new)))
        return {"ok": True, "domains": sorted(new)}

    @app.post("/api/notify/test")
    def notify_test(who: str = Depends(user)):
        to = db.get("notify_email")
        if not to:
            raise HTTPException(400, "Es ist keine Benachrichtigungsadresse gespeichert")
        try:
            notify.send_test(cfg, to)
        except (OSError, smtplib.SMTPException) as e:
            raise HTTPException(502, f"Testmail nicht angenommen: {e}")
        db.audit(who, "Testmail verschickt", f"an {to}")
        return {"ok": True, "to": to}

    @app.post("/api/webhook/test")
    def webhook_test(who: str = Depends(user)):
        hook = alerts.webhook_of(db)
        if not hook:
            raise HTTPException(400, "Es ist kein Webhook gespeichert")
        try:
            alerts.send_webhook(cfg, *hook, "Test", "Diese Testnachricht wurde im Dashboard ausgelöst.")
        except (OSError, ValueError) as e:
            raise HTTPException(502, str(e))
        db.audit(who, "Webhook getestet", hook[0])
        return {"ok": True}

    @app.post("/api/report/send")
    def report_send(who: str = Depends(user)):
        to = db.get("notify_email")
        if not to:
            raise HTTPException(400, "Es ist keine Benachrichtigungsadresse gespeichert")
        subject, text = alerts.weekly(cfg, db, int(time.time()), domain_matcher(db.get("networkbox_domains").split()))
        try:
            notify.send(cfg, to, subject, text)
        except (OSError, smtplib.SMTPException) as e:
            raise HTTPException(502, f"Bericht nicht angenommen: {e}")
        db.audit(who, "Wochenbericht verschickt", f"an {to}")
        return {"ok": True, "to": to}

    # ---------- Spam-Bremse ----------
    @app.get("/api/guard")
    def guard_state(who: str = Depends(user)):
        now = int(time.time())
        events = [dict(e, limit=e["limit_"], active=e["action"] == "block" and not e["released"] and e["until"] > now)
                  for e in db.q("SELECT * FROM guard_events ORDER BY id DESC LIMIT 200")]
        for e in events:
            del e["limit_"]
        return {"now": now, "mode": db.get("guard_mode"), "min": db.get_int("guard_min", 500), "factor": db.get_int("guard_factor", 3),
                "block_min": db.get_int("guard_block_min", 60), "top": guard.top(db, cfg, now), "events": events,
                "ignore": db.get("guard_ignore").split()}

    @app.post("/api/guard/block")
    def guard_block(body: dict = Body(...), who: str = Depends(user)):
        kind, key = body.get("kind"), str(body.get("key") or "").strip().lower()
        if kind not in guard.KINDS or not guard.KEY_RE.fullmatch(key):
            raise HTTPException(400, "Eintrag ungültig")
        if kind == "ip":
            try:
                key = parse_ip(key)
            except ValueError:
                raise HTTPException(400, "IP-Adresse ungültig")
            if ipaddress.ip_address(key).is_loopback:
                raise HTTPException(400, "Der Loadbalancer selbst lässt sich nicht sperren")
        elif kind == "address" and not notify.ADDRESS_RE.fullmatch(key):
            raise HTTPException(400, "E-Mail-Adresse ungültig")
        try:
            minutes = int(body.get("minutes") or db.get_int("guard_block_min", 60))
        except (TypeError, ValueError, OverflowError):
            raise HTTPException(400, "Dauer ungültig")
        if not 1 <= minutes <= 366 * 1440:
            raise HTTPException(400, "Dauer ungültig")
        guard.add(db, kind, key, "block", int(time.time()), who, minutes=minutes)
        core.reconcile()
        return {"ok": True}

    @app.post("/api/guard/{event_id}/release")
    def guard_release(event_id: int, who: str = Depends(user)):
        if not guard.release(db, min(event_id, 2**62), who):
            raise HTTPException(404, "Keine aktive Sperre")
        core.reconcile()
        return {"ok": True}

    # ---------- SMTP-Benutzer (Port 587) ----------
    @app.get("/api/smtp-users")
    def smtp_users(who: str = Depends(user)):
        return {"items": [dict(r) for r in
                          db.q("SELECT username, created FROM smtp_users ORDER BY username")]}

    @app.post("/api/smtp-users")
    def smtp_user_set(body: dict = Body(...), who: str = Depends(user)):
        name = str(body.get("username") or "").strip().lower()
        pw = str(body.get("password", ""))
        if not USER_RE.match(name):
            raise HTTPException(400, "Benutzername ungültig (erlaubt: a-z 0-9 . _ @ + -)")
        if len(pw) < 12:
            raise HTTPException(400, "Passwort muss mindestens 12 Zeichen haben")
        existed = db.one("SELECT 1 FROM smtp_users WHERE username=?", (name,))
        db.x("INSERT INTO smtp_users(username,hash,created) VALUES(?,?,?) "
             "ON CONFLICT(username) DO UPDATE SET hash=excluded.hash",
             (name, dovecot.hash_password(pw), int(time.time())))
        dovecot.write_passwd(cfg, db)
        db.audit(who, "SMTP-Benutzer geändert" if existed else "SMTP-Benutzer angelegt", name)
        return {"ok": True}

    @app.delete("/api/smtp-users/{name}")
    def smtp_user_delete(name: str, who: str = Depends(user)):
        if not db.x("DELETE FROM smtp_users WHERE username=?", (name,)).rowcount:
            raise HTTPException(404, "Benutzer nicht gefunden")
        dovecot.write_passwd(cfg, db)
        db.audit(who, "SMTP-Benutzer gelöscht", name)
        return {"ok": True}

    @app.get("/api/audit")
    def audit(limit: int = 200, who: str = Depends(user)):
        return {"items": [dict(r) for r in db.q("SELECT * FROM audit ORDER BY id DESC LIMIT ?",
                                                (min(max(limit, 1), 1000),))]}

    index_html = versioned_index()

    @app.get("/")
    def index():
        return HTMLResponse(index_html, headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


range_ = range  # der Parameter `range` in stats() verdeckt das Builtin
