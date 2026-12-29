"""Meldungen der Agenten auf den Relays: lokale Warteschlange und endgültige Zustellergebnisse.

Zuordnung zur Mail: Das Relay nennt bei der Annahme seine Queue-ID („queued as …“). logparse merkt
sie sich mit Absender und Login (relay_qid), der Agent meldet das Ergebnis unter derselben Queue-ID."""
import hashlib
import json
import os
import re
import secrets
import time

from .logparse import mask_addresses

CODE_TTL = 3600
STALE = 180                 # so lange ohne Meldung gilt der Agent als weg
MAX_EVENTS = 500
AVOID_WINDOW = 3600         # Ablehnungen der letzten Stunde zählen
AVOID_MIN, AVOID_SHARE = 10, 0.3
AVOID_SECONDS = 6 * 3600
AVOID_DOMAINS = 2000        # zuletzt gesehene; Postfix prüft sie der Reihe nach
QID_RE = re.compile(r"[0-9A-Za-z]{6,32}")
QUEUED_RE = re.compile(r"queued as ([0-9A-Za-z]{6,32})")

# MX-Host bzw. (ohne MX, z. B. Zeitüberschreitung) Empfängerdomain -> Anbieter
PROVIDERS = (
    ("Google", ("google.com", "googlemail.com", "gmail.com", "psmtp.com")),
    ("Microsoft", ("outlook.com", "hotmail.com", "live.com", "msn.com", "outlook.de", "hotmail.de", "live.de",
                   "office365.com", "mx.microsoft")),
    ("Yahoo/AOL", ("yahoodns.net", "yahoo.com", "yahoo.de", "aol.com", "aol.de")),
    ("GMX/WEB.DE", ("gmx.net", "gmx.de", "gmx.at", "gmx.ch", "web.de", "mail.com")),
    ("IONOS", ("kundenserver.de", "1and1.com", "ionos.de", "ionos.com", "perfora.net")),
    ("Telekom", ("t-online.de", "magenta.de", "telekom.de")),
    ("Apple", ("icloud.com", "me.com", "mac.com", "apple.com")),
    ("Freenet", ("freenet.de",)),
    ("Vodafone", ("vodafonemail.de", "arcor.de", "vodafone.de", "unitymedia.de")),
    ("Strato", ("rzone.de", "strato.de")),
    ("Proofpoint", ("pphosted.com", "ppe-hosted.com")),
    ("Mimecast", ("mimecast.com",)),
    ("Barracuda", ("barracudanetworks.com",)),
    ("Hornetsecurity", ("hornetsecurity.com", "antispameurope.com")),
)
_PROVIDER = {d: name for name, ds in PROVIDERS for d in ds}
OTHER = "andere"
KNOWN = {name for name, _ in PROVIDERS}


def provider(mx: str, rcpt_domain: str) -> str:
    for host in (mx, "" if mx else rcpt_domain):
        parts = host.split(".")
        for i in range(len(parts) - 1):
            hit = _PROVIDER.get(".".join(parts[i:]))
            if hit:
                return hit
    return OTHER


# Grund einer Ablehnung aus dem Antworttext, der erste Treffer zählt
CATEGORIES = ("reputation", "rate", "auth", "spam", "unknown_user", "mailbox_full", "connect", "other")
_RULES = [(c, re.compile(p, re.I)) for c, p in (
    ("connect", r"connection (timed out|refused)|connect to |network is unreachable|no route to host|host or domain name not found|"
                r"lost connection|conversation with .* timed out|tls (is )?required|cannot start tls"),
    ("auth", r"\bspf\b|\bdkim\b|\bdmarc\b|5\.7\.(26|23|515)\b|unauthenticated|authentication (check|information|requirement)|sender policy"),
    ("rate", r"rate.?limit|too many (messages|connections|recipients|emails|concurrent)|4\.7\.28|unusual rate|throttl|try again later.*(volume|rate)|"
             r"\brate that\b|deferred due to (user complaints|unexpected volume)|exceeded.*(limit|quota).*(hour|minute|day|ip)"),
    ("reputation", r"spamhaus|spamcop|barracudacentral|block.?list|black.?list|\bdnsbl\b|\brbl\b|\bs31[45]0\b|\bs(3140|3150|7\d\d)\b|reputation|"
                   r"(ip|address|client host|host|server|network).{0,60}(blocked|banned|listed|rejected|denied|refused)|"
                   r"(blocked|banned|listed) .{0,40}\bip\b|not accepted for policy reasons|too much spam from|ts0[1-3]\b"),
    ("mailbox_full", r"[45]\.2\.2\b|(mailbox|quota).{0,30}(full|exceed)|over ?quota|out of storage"),
    ("unknown_user", r"5\.1\.(1|10|0)\b|user (unknown|not found|doesn'?t exist)|unknown (user|recipient|mailbox)|no such (user|recipient|mailbox)|"
                     r"(mailbox|recipient|account|address).{0,40}(not (found|exist)|unavailable|unknown|disabled|inactive|does not exist|not available)"),
    ("spam", r"spam|unsolicited|junk|\bbulk\b|content.{0,30}(reject|block|denied)|policy|5\.7\.1\b"),
)]
# weisen auf ein Problem des Relays bzw. seiner IP hin, nicht der einzelnen Mail
RELAY_FAULT = ("reputation", "rate")


def categorize(text: str, dsn: str = "") -> str:
    t = f"{dsn} {text}"
    return next((c for c, rx in _RULES if rx.search(t)), "other")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_code(db, relay_id: int) -> str:
    """Einmaliger Einrichtungscode: im Verlauf der Shell des Relays bleibt nur er stehen, nicht der Schlüssel."""
    code = secrets.token_urlsafe(18)
    db.x("INSERT INTO agents(relay_id,code,code_until) VALUES(?,?,?) ON CONFLICT(relay_id) DO UPDATE SET "
         "code=excluded.code, code_until=excluded.code_until", (relay_id, _digest(code), int(time.time()) + CODE_TTL))
    return code


def pair(db, code: str) -> tuple[int, str] | None:
    """-> (relay_id, Schlüssel); ein neuer Schlüssel ersetzt den alten"""
    with db.tx():
        row = db.one("SELECT a.relay_id FROM agents a JOIN relays r ON r.id=a.relay_id "
                     "WHERE a.code=? AND a.code_until>=?", (_digest(code), int(time.time())))
        if not code or not row:
            return None
        token = secrets.token_urlsafe(32)
        db.x("UPDATE agents SET token=?, code='', code_until=0, batch=0 WHERE relay_id=?",
             (_digest(token), row["relay_id"]))
        return row["relay_id"], token


def relay_of(db, token: str) -> int | None:
    row = db.one("SELECT a.relay_id FROM agents a JOIN relays r ON r.id=a.relay_id WHERE a.token=?",
                 (_digest(token),)) if token else None
    return row["relay_id"] if row else None


def _text(v, n) -> str:
    return "".join(c if c.isprintable() else " " for c in v)[:n] if isinstance(v, str) else ""


def _queue(q) -> dict:
    """Prüft die gemeldete Warteschlange (nichts ungeprüft speichern)."""
    if not isinstance(q, dict):
        return {}
    if q.get("error"):
        return {"error": _text(q["error"], 200)}

    def pairs(x):
        return [[_text(a, 200), int(b)] for a, b in (x or [])[:5]]
    return {"count": int(q["count"]), "oldest": int(q["oldest"]) if q.get("oldest") else None,
            "size": int(q.get("size") or 0), "queues": {_text(k, 20): int(v) for k, v in list(q["queues"].items())[:8]},
            "domains": pairs(q.get("domains")), "reasons": [[mask_addresses(a), b] for a, b in pairs(q.get("reasons"))]}


def report(db, relay_id: int, body: dict, now: int | None = None):
    """Speichert eine Meldung; wirft ValueError bei Unsinn (dann wird nichts übernommen)."""
    now = int(now or time.time())
    try:
        batch, events = int(body.get("batch") or 0), body.get("events") or []
        if not isinstance(events, list) or len(events) > MAX_EVENTS:
            raise ValueError("events")
        q = json.dumps(_queue(body.get("queue")))
        with db.tx():
            last = db.one("SELECT batch FROM agents WHERE relay_id=?", (relay_id,))["batch"]
            db.x("UPDATE agents SET seen=?, version=?, queue=?, batch=? WHERE relay_id=?",
                 (now, _text(body.get("version"), 20), q, batch, relay_id))
            if batch and batch == last:
                return
            for ev in events:
                _event(db, relay_id, ev, now)
    except (TypeError, KeyError, AttributeError, OverflowError) as e:
        raise ValueError(f"Meldung ungültig: {e}")


def _event(db, relay_id, ev, now):
    qid, status, ts = ev["q"], ev["s"], int(ev["t"])
    if not isinstance(qid, str) or not QID_RE.fullmatch(qid):
        raise ValueError("Queue-ID ungültig")
    ts = min(max(ts, now - 7 * 86400), now + 60)        # falsch gehende Uhr
    if status == "link":        # Inhaltsfilter auf dem Relay: weiter unter neuer Queue-ID
        new = ev.get("n")
        if isinstance(new, str) and QID_RE.fullmatch(new):
            db.x("INSERT OR IGNORE INTO relay_qid(relay_id,rqid,ts,qid,sender_domain,sender,client,sasl_user) "
                 "SELECT relay_id,?,ts,qid,sender_domain,sender,client,sasl_user FROM relay_qid "
                 "WHERE relay_id=? AND rqid=?", (new, relay_id, qid))
        return
    if status not in ("sent", "deferred", "bounced", "expired"):
        raise ValueError("Status ungültig")
    meta = db.one("SELECT * FROM relay_qid WHERE relay_id=? AND rqid=?", (relay_id, qid))
    dom, mx = _text(ev.get("d"), 255).lower(), _text(ev.get("m"), 255).lower()
    detail, dsn = mask_addresses(_text(ev.get("r"), 300)), _text(ev.get("c"), 12)
    if status == "expired":     # eine Zeile je Mail; Domain und Grund stehen beim letzten Versuch
        prev = db.one("SELECT rcpt_domain, provider, mx, category, detail FROM relay_results WHERE relay_id=? AND "
                      "rqid=? AND status='deferred' ORDER BY id DESC LIMIT 1", (relay_id, qid))
        prov, cat = (prev["provider"], prev["category"]) if prev else (OTHER, "other")
        dom, mx = (prev["rcpt_domain"], prev["mx"]) if prev else ("", "")
        detail = "Zustellfrist abgelaufen" + (f", zuletzt: {prev['detail']}"[:280] if prev else "")
        status = "bounced"
    else:
        prov = provider(mx, dom)
        cat = "" if status == "sent" else categorize(detail, dsn)
    if prov in KNOWN and dom:
        db.x("INSERT INTO provider_domains(domain,provider,ts) VALUES(?,?,?) ON CONFLICT(domain) DO UPDATE SET "
             "provider=excluded.provider, ts=excluded.ts", (dom, prov, ts))
    db.x("INSERT INTO relay_results(ts,relay_id,rqid,rcpt_domain,provider,mx,status,dsn,category,detail,"
         "sender_domain,sender,client,sasl_user,known) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
         (ts, relay_id, qid, dom, prov, mx, status, dsn, cat, detail,
          *((meta["sender_domain"], meta["sender"], meta["client"], meta["sasl_user"], 1) if meta else ("", "", "", "", 0))))
    db.x("INSERT INTO agg_final(hour,relay_id,provider,status,category,count) VALUES(?,?,?,?,?,1) "
         "ON CONFLICT DO UPDATE SET count=count+1", (ts - ts % 3600, relay_id, prov, status, cat))


def remember(db, relay_id: int, detail: str, ts: int, qid: str, sender_domain: str, sender: str, client: str, sasl: str):
    """Übergabe ans Relay (logparse): dessen Queue-ID merken; schon gemeldete Ergebnisse nachtragen."""
    m = QUEUED_RE.search(detail)
    if not m or not relay_id:
        return
    db.x("INSERT OR REPLACE INTO relay_qid(relay_id,rqid,ts,qid,sender_domain,sender,client,sasl_user) "
         "VALUES(?,?,?,?,?,?,?,?)", (relay_id, m[1], ts, qid, sender_domain, sender, client, sasl))
    db.x("UPDATE relay_results SET sender_domain=?, sender=?, client=?, sasl_user=?, known=1 "
         "WHERE relay_id=? AND rqid=? AND known=0 AND ts>=?",
         (sender_domain, sender, client, sasl, relay_id, m[1], ts - 3600))


def info(db, now: int) -> dict:
    """{relay_id: Zustand des Agenten} für Übersicht und Einstellungen"""
    out = {}
    for a in db.q("SELECT * FROM agents WHERE token!=''"):
        out[a["relay_id"]] = {"seen": a["seen"], "version": a["version"], "online": bool(a["seen"] and now - a["seen"] < STALE),
                              "queue": json.loads(a["queue"] or "{}")}
    return out


# ---------- Anbieter meiden ----------
def update_avoid(db, now: int | None = None):
    """Lehnt ein Anbieter die Mails eines Relays wegen dessen Ruf oder Menge ab, stellt für
    AVOID_SECONDS ein anderes Relay dorthin zu; danach wird es wieder versucht."""
    now = int(now or time.time())
    names = {r["id"]: r["host"] if r["port"] == 25 else f"{r['host']}:{r['port']}" for r in db.relays()}
    with db.tx():
        for a in db.q("SELECT * FROM provider_avoid WHERE until<=?", (now,)):
            db.x("DELETE FROM provider_avoid WHERE relay_id=? AND provider=?", (a["relay_id"], a["provider"]))
            if a["relay_id"] in names:
                db.audit("system", "Anbieter wieder freigegeben", f"{names[a['relay_id']]}: {a['provider']} wird wieder versucht")
        if not db.get_int("provider_avoid", 1):
            db.x("DELETE FROM provider_avoid")
            return
        marks = ",".join("?" * len(RELAY_FAULT))
        for r in db.q("SELECT relay_id, provider, COUNT(*) total, "
                      f"SUM(status!='sent' AND category IN ({marks})) bad FROM relay_results INDEXED BY relay_results_ts "
                      "WHERE ts>=? GROUP BY relay_id, provider", (*RELAY_FAULT, now - AVOID_WINDOW)):
            if r["provider"] not in KNOWN or r["relay_id"] not in names or r["bad"] < AVOID_MIN \
                    or r["bad"] < AVOID_SHARE * r["total"]:
                continue
            if db.one("SELECT 1 FROM provider_avoid WHERE relay_id=? AND provider=?", (r["relay_id"], r["provider"])):
                continue
            start = db.get_int(f"avoid_from:{r['relay_id']}:{r['provider']}")
            if start > now - AVOID_WINDOW:      # von Hand freigegeben: erst wieder eine volle Stunde beobachten
                continue
            why = db.one("SELECT detail FROM relay_results WHERE relay_id=? AND provider=? AND ts>=? AND status!='sent' "
                         f"AND category IN ({marks}) ORDER BY id DESC LIMIT 1",
                         (r["relay_id"], r["provider"], now - AVOID_WINDOW, *RELAY_FAULT))["detail"]
            db.x("INSERT INTO provider_avoid(relay_id,provider,since,until,detail) VALUES(?,?,?,?,?)",
                 (r["relay_id"], r["provider"], now, now + AVOID_SECONDS, why))
            db.audit("system", "Anbieter gemieden", f"{names[r['relay_id']]}: {r['provider']} lehnt ab "
                     f"({r['bad']} von {r['total']} in 1 Stunde), zuletzt: {why}")


def routes(db, relays) -> dict:
    """{Anbieter: (Domains, Relays)} für Anbieter, die nicht alle aktiven Relays benutzen sollen. Bleibt
    kein aktives übrig, springt die Reserve ein; gibt es gar keine Alternative, ändert sich nichts."""
    avoid = {}
    for a in db.q("SELECT relay_id, provider FROM provider_avoid"):
        avoid.setdefault(a["provider"], set()).add(a["relay_id"])
    out = {}
    for prov, bad in sorted(avoid.items()):
        active = [r for r in relays if r["active"]]
        if not any(r["id"] in bad for r in active):
            continue
        good = [r for r in active if r["id"] not in bad and r["healthy"]] or \
               [r for r in relays if r["id"] not in bad and r["healthy"] and not r["blocked"]]
        doms = {d for name, ds in PROVIDERS if name == prov for d in ds} | {
            r["domain"] for r in db.q("SELECT domain FROM provider_domains WHERE provider=? ORDER BY ts DESC LIMIT ?",
                                      (prov, AVOID_DOMAINS))}
        doms = sorted(d for d in doms if re.fullmatch(r"[a-z0-9._-]+", d))
        if good:
            out[prov] = (doms, good)
    return out


def current_version() -> str:
    """Version des mitgelieferten Agenten (für „veraltet“ im Dashboard)"""
    global _version
    if _version is None:
        with open(os.path.join(os.path.dirname(__file__), "agent", "agent.py"), encoding="utf-8") as f:
            _version = re.search(r'^VERSION = "([^"]+)"', f.read(), re.M)[1]
    return _version


_version = None
