"""Dashboard: JSON-API + statische Oberfläche."""
import ipaddress
import json
import logging
import os
import re
import sqlite3
import threading
import time

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, auth, dnsbl, dovecot
from .config import parse_ip, valid_host
from .core import label
from .postfix import TLS_LEVELS, size_limit
from .selector import notice_of, state_of, target_count

log = logging.getLogger("smtplb.web")

STATIC = os.path.join(os.path.dirname(__file__), "static")
COOKIE = "smtplb_session"
RANGES = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "90d": 90 * 86400}
MAX_BLOCK_SECONDS = 10 * 366 * 86400
USER_RE = re.compile(r"^[a-z0-9][a-z0-9._@+-]{0,63}$")
INT_SETTINGS = {
    "active_percent": (1, 100), "health_interval": (10, 3600), "dnsbl_enabled": (0, 1),
    "dnsbl_auto_block": (0, 1), "dnsbl_interval_min": (5, 1440), "dnsbl_threshold": (1, 20),
    "retention_days": (1, 3650), "detail_retention_days": (1, 365),
}
CHOICE_SETTINGS = {"relay_tls": tuple(TLS_LEVELS)}
MAX_BODY = 64 * 1024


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


def create_app(cfg, db, core) -> FastAPI:
    app = FastAPI(title="smtp-relay", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimit)
    warned = []
    _nets = {}

    def trusted():
        key = tuple(cfg.trusted_proxies)
        if key not in _nets:
            _nets.clear()
            _nets[key] = [ipaddress.ip_network(p, strict=False) for p in key]
        return _nets[key]

    def _addr(value: str):
        try:
            a = ipaddress.ip_address(parse_ip(value))
        except ValueError:
            return None
        return a.ipv4_mapped if a.version == 6 and a.ipv4_mapped else a

    def client_ip(request: Request) -> str:
        ip = request.client.host if request.client else "?"
        fwd = request.headers.get("x-forwarded-for", "")
        if not fwd:
            return ip
        peer = _addr(ip)
        if peer is not None and any(peer in n for n in trusted() if n.version == peer.version):
            last = _addr(fwd.split(",")[-1].strip())
            return str(last) if last is not None else ip
        if not warned:
            warned.append(1)
            log.warning("X-Forwarded-For von %s, das nicht in TRUSTED_PROXIES steht – alle Clients "
                        "erscheinen dann mit der IP des Proxys (Login-Bremse sperrt alle gemeinsam). "
                        "TRUSTED_PROXIES in .env prüfen.", ip)
        return ip

    def user(request: Request) -> str:
        if not auth.check_session(db, request.cookies.get(COOKIE)):
            raise HTTPException(401, "Nicht angemeldet")
        if request.method != "GET" and request.headers.get("x-requested-with") != "smtplb":
            raise HTTPException(403, "Ungültige Anfrage")
        return cfg.admin_user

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
        return resp

    # ---------- Anmeldung ----------
    @app.get("/api/health")
    def api_health():
        return {"ok": True, "app": "smtplb", "version": __version__, "hostname": cfg.hostname}

    @app.get("/api/me")
    def me(request: Request):
        authed = auth.check_session(db, request.cookies.get(COOKIE))
        return {"authenticated": authed, "password_set": auth.has_admin_password(db),
                "user": cfg.admin_user if authed else None,
                "version": __version__, "hostname": cfg.hostname}

    @app.post("/api/login")
    def login(request: Request, response: Response, body: dict = Body(...)):
        ip = client_ip(request)
        # Versuch zählt schon vor der (teuren) Prüfung – auch bei parallelen Anfragen
        if not auth.begin_attempt(ip):
            raise HTTPException(429, "Zu viele Fehlversuche. Bitte in 10 Minuten erneut versuchen.")
        ok_user = str(body.get("username", "")) == cfg.admin_user
        ok_pw = auth.verify_admin(db, str(body.get("password", "")))
        if not (ok_user and ok_pw):
            db.audit(f"? ({ip})", "Anmeldung fehlgeschlagen")
            raise HTTPException(401, "Benutzername oder Passwort falsch")
        auth.clear_fails(ip)
        token = auth.create_session(db)
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie(COOKIE, token, max_age=auth.SESSION_TTL, httponly=True,
                            samesite="strict", secure=secure, path="/")
        db.audit(cfg.admin_user, "angemeldet", ip)
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        auth.drop_session(db, request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/password")
    def password(request: Request, body: dict = Body(...), who: str = Depends(user)):
        if not auth.verify_admin(db, str(body.get("current", ""))):
            raise HTTPException(400, "Aktuelles Passwort falsch")
        try:
            auth.set_admin_password(db, str(body.get("new", "")))
        except ValueError as e:
            raise HTTPException(400, str(e))
        db.audit(who, "Passwort geändert")
        return {"ok": True}

    # ---------- Übersicht ----------
    @app.get("/api/overview")
    def overview(who: str = Depends(user)):
        now = int(time.time())
        relays = db.relays()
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
            })
        rejected = db.one("SELECT COUNT(*) c FROM deliveries INDEXED BY deliveries_ts_rs "
                          "WHERE ts>=? AND status='rejected'", (now - 86400,))["c"]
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
    @app.get("/api/stats")
    def stats(range: str = "24h", relay: int | None = None, who: str = Depends(user)):
        check_relay_param(relay)
        span = RANGES.get(range)
        if not span:
            raise HTTPException(400, "Zeitraum ungültig")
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
        since = starts[0]
        where, args = "hour>=?", [since]
        if relay is not None:
            where += " AND relay_id=?"
            args.append(relay)
        buckets = {s: {"t": s, "sent": 0, "deferred": 0, "bounced": 0, "rejected": 0} for s in starts}
        import bisect
        for row in db.q(f"SELECT hour, status, SUM(count) c FROM agg_hour WHERE {where} "
                        "GROUP BY hour, status", args):
            i = bisect.bisect_right(starts, row["hour"]) - 1
            if i >= 0 and row["status"] in buckets[starts[i]]:
                buckets[starts[i]][row["status"]] += row["c"]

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
            "timeline": [buckets[s] for s in starts], "totals": totals,
            "senders": top("sender_domain"), "recipients": top("rcpt_domain"),
            "clients": top("client", "agg_client", "hour>=?", [since], ", sasl_user")
            if relay is None else [],
            "relays": per_relay,
        }

    @app.get("/api/deliveries")
    def deliveries(status: str = "", q: str = "", relay: int | None = None, limit: int = 200,
                   who: str = Depends(user)):
        check_relay_param(relay)
        where, args = ["1=1"], []
        if status in ("sent", "deferred", "bounced", "rejected"):
            where.append("status=?"); args.append(status)
        elif status == "problems":
            where.append("status!='sent'")
        if relay is not None:
            where.append("relay_id=?"); args.append(relay)
        if q.strip():
            esc = q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = "%" + esc + "%"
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
        for k, allowed in CHOICE_SETTINGS.items():
            v = db.get(k)
            out[k] = v if v in allowed else allowed[0]
        out["spamhaus_dqs_key_set"] = bool(db.get("spamhaus_dqs_key"))
        out["mynetworks"] = cfg.mynetworks
        out["message_size_limit"] = cfg.message_size_limit
        out["message_size_limit_effective"] = size_limit(cfg, db.relays())
        out["smtp_port"], out["submission_port"] = cfg.smtp_port, cfg.submission_port
        return out

    @app.put("/api/settings")
    def settings_put(body: dict = Body(...), who: str = Depends(user)):
        changed = []
        for k, (lo, hi) in INT_SETTINGS.items():
            if k in body:
                try:
                    v = int(body[k])
                except (TypeError, ValueError, OverflowError):
                    raise HTTPException(400, f"{k}: Zahl erwartet")
                if not lo <= v <= hi:
                    raise HTTPException(400, f"{k}: erlaubt ist {lo} bis {hi}")
                if v != db.get_int(k):
                    db.set(k, v); changed.append(f"{k}={v}")
        for k, allowed in CHOICE_SETTINGS.items():
            if k in body:
                v = str(body[k] or "")
                if v not in allowed:
                    raise HTTPException(400, f"{k}: erlaubt ist {', '.join(allowed)}")
                if v != db.get(k):
                    db.set(k, v); changed.append(f"{k}={v}")
        if "dnsbl_zones" in body:
            zones = [z for z in re.split(r"[,\s]+", str(body["dnsbl_zones"] or "").lower()) if z]
            bad = [z for z in zones if not dnsbl.ZONE_RE.match(z)]
            if bad:
                raise HTTPException(400, "Ungültige Blacklist-Zone: " + ", ".join(bad))
            new = " ".join(dict.fromkeys(zones))
            if new != db.get("dnsbl_zones"):
                db.set("dnsbl_zones", new); changed.append("dnsbl_zones")
        if "spamhaus_dqs_key" in body:
            key = str(body["spamhaus_dqs_key"] or "").strip().lower()
            if key and not dnsbl.DQS_KEY_RE.fullmatch(key):
                raise HTTPException(400, "Spamhaus-DQS-Key ungültig")
            if key != db.get("spamhaus_dqs_key"):
                db.set("spamhaus_dqs_key", key)
                changed.append("spamhaus_dqs_key " + ("gesetzt" if key else "entfernt"))
        if changed:
            db.audit(who, "Einstellungen geändert", ", ".join(changed))
            core.reconcile()
            core.wake_dnsbl.set()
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

    @app.get("/")
    def index():
        return FileResponse(os.path.join(STATIC, "index.html"),
                            headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


range_ = range  # der Parameter `range` in stats() verdeckt das Builtin
