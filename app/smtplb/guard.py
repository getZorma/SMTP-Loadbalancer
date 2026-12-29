"""Spam-Bremse: Login, Client-IP oder Absenderadresse verschickt plötzlich viel mehr als üblich.

Gezählt werden Empfänger bei der Annahme (logparse, Tabelle intake, 5-Minuten-Fächer), nicht erst bei
der Zustellung: eine Warteschlange, die sich nach einem Ausfall leert, löst so nichts aus. „Üblich“ ist
die stärkste Stunde der letzten 14 Tage (agg_client, agg_addr)."""
import ipaddress
import re
import time

SLOT = 300
WINDOW = 3600
BASE_DAYS = 14
WARN_AGAIN = 6 * 3600           # dieselbe Quelle frühestens dann erneut melden
KINDS = {"login": "Login", "ip": "Client-IP", "address": "Absenderadresse"}
MODES = ("warn", "off", "block", "block_ip")
KEY_RE = re.compile(r"[^\s\"'#<>,()\\]{1,320}")     # landet in Postfix-Tabellen
REPLY = "450 4.7.1 Sending limit exceeded, temporarily blocked"     # vorläufig: seriöse Absender versuchen es erneut


def domain_matcher(entries):
    """„example.com“ trifft genau diese Domain, „*.example.com“ alle Subdomains (nicht die Domain selbst)."""
    exact = {e for e in entries if not e.startswith("*.")}
    wild = {e[2:] for e in entries if e.startswith("*.")}

    def match(domain: str) -> bool:
        if domain in exact:
            return True
        parts = domain.split(".") if wild else ()
        return any(".".join(parts[i:]) in wild for i in range(1, len(parts)))
    return match


def _loopback(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def exceptions(entries):
    """Ausnahmen (Domains, *.Domains, Adressen, IPs, Netze, Logins) -> Funktion (kind, key) -> ausgenommen?"""
    exact, dom, nets = set(entries), domain_matcher(entries), []
    for e in entries:
        try:
            nets.append(ipaddress.ip_network(e, strict=False))
        except ValueError:
            pass

    def match(kind, key):
        if not key:
            return False
        if key in exact or kind == "address" and dom(key.rpartition("@")[2]):
            return True
        if kind != "ip" or not nets:
            return False
        try:
            ip = ipaddress.ip_address(key)
        except ValueError:
            return False
        return any(ip.version == n.version and ip in n for n in nets)
    return match


def count(db, boxed, ts: int, rcpts: int, sender: str, sender_domain: str, client: str, login: str, exempt=None):
    """Eine angenommene Mail (logparse). Mails von NetworkBox Domains zählen nicht, ebenso Mails, auf die
    eine Ausnahme passt: Eine ausgenommene Domain löst so auch bei ihrer IP und ihrem Login nichts aus."""
    login = login.lower()
    if boxed(sender_domain) or exempt and (exempt("address", sender) or exempt("ip", client) or exempt("login", login)):
        return
    slot = ts - ts % SLOT
    for kind, key in (("login", login), ("ip", "" if login or _loopback(client) else client), ("address", sender)):
        if key and KEY_RE.fullmatch(key):
            db.x("INSERT INTO intake(slot,kind,key,count) VALUES(?,?,?,?) ON CONFLICT DO UPDATE SET "
                 "count=count+excluded.count", (slot, kind, key, rcpts))


def ignored(db, cfg):
    """-> Funktion (kind, key) -> ausgenommen?"""
    match = exceptions(db.get("guard_ignore").split())
    own = (cfg.notify_from or f"notify@{cfg.hostname}").lower()     # sonst kämen keine Alarme mehr an
    return lambda kind, key: match(kind, key) or kind == "address" and key == own


def parse_ignore(value) -> str:
    out = []
    for e in value if isinstance(value, list) else [None]:
        e = e.strip().lower() if isinstance(e, str) else ""
        if not KEY_RE.fullmatch(e):
            raise ValueError(f"Ausnahmen der Spam-Bremse: ungültiger Eintrag {e[:60]}")
        if "/" in e or ":" in e or re.fullmatch(r"\d[\d.]*\.[\d.]*", e):
            try:
                e = str(ipaddress.ip_network(e, strict=False)) if "/" in e else str(ipaddress.ip_address(e))
            except ValueError:
                raise ValueError(f"Ausnahmen der Spam-Bremse: {e[:60]} ist keine IP-Adresse und kein Netz")
        elif "*" in e and not re.fullmatch(r"\*\.[\w.-]+", e):
            raise ValueError(f"Ausnahmen der Spam-Bremse: {e[:60]} ungültig, Platzhalter nur als *.example.com")
        out.append(e.removeprefix("@"))
    if len(out) > 500:
        raise ValueError("Ausnahmen der Spam-Bremse: höchstens 500")
    return " ".join(dict.fromkeys(out))


def usual(db, kind: str, key: str, now: int) -> int:
    """Stärkste Stunde der letzten 14 Tage; die laufende und die vorige Stunde zählen nicht mit."""
    end = now - now % 3600 - 3600
    span, ok = (end - BASE_DAYS * 86400, end), "status IN ('sent','bounced')"
    if kind == "address":
        sql, args = ("SELECT SUM(count) c FROM agg_addr WHERE hour>=? AND hour<? AND kind='sender' AND domain=? AND address=? "
                     f"AND {ok} GROUP BY hour"), (*span, key.rpartition("@")[2], key)
    else:
        col = "sasl_user" if kind == "login" else "client"
        sql, args = (f"SELECT SUM(count) c FROM agg_client WHERE hour>=? AND hour<? AND {col}=? AND {ok} "
                     + ("AND sasl_user='' " if kind == "ip" else "") + "GROUP BY hour"), (*span, key)
    return db.one(f"SELECT COALESCE(MAX(c),0) m FROM ({sql})", args)["m"]


def limits(db) -> tuple[int, int]:
    return max(1, db.get_int("guard_min", 500)), max(1, db.get_int("guard_factor", 3))


def top(db, cfg, now: int, n: int = 20) -> list[dict]:
    """Die stärksten Absender der letzten Stunde mit ihrem Limit (Ansicht im Dashboard)"""
    lo, factor = limits(db)
    skip = ignored(db, cfg)
    out = []
    for r in db.q("SELECT kind, key, SUM(count) c FROM intake WHERE slot>? GROUP BY kind, key ORDER BY c DESC LIMIT ?",
                  (now - WINDOW, n)):
        u = usual(db, r["kind"], r["key"], now)
        out.append({"kind": r["kind"], "key": r["key"], "count": r["c"], "usual": u, "limit": max(lo, factor * u),
                    "ignored": skip(r["kind"], r["key"])})
    return out


def check(db, cfg, now: int | None = None) -> list[dict]:
    """Prüft die letzte Stunde und legt Warnungen bzw. Sperren an. -> neue Ereignisse"""
    now = int(now or time.time())
    mode = db.get("guard_mode", "warn")
    db.x("DELETE FROM intake WHERE slot<?", (now - 3 * WINDOW,))
    if mode == "off":
        return []
    lo, factor = limits(db)
    skip, new = ignored(db, cfg), []
    for r in db.q("SELECT kind, key, SUM(count) c FROM intake WHERE slot>? GROUP BY kind, key HAVING c>? ORDER BY c DESC",
                  (now - WINDOW, lo)):
        kind, key, n = r["kind"], r["key"], r["c"]
        last = db.one("SELECT * FROM guard_events WHERE kind=? AND key=? ORDER BY id DESC LIMIT 1", (kind, key))
        if skip(kind, key) or last and (
                last["action"] == "block" and not last["released"] and last["until"] > now
                or last["released"] and last["released"] > now - WINDOW
                or last["action"] == "warn" and last["ts"] > now - WARN_AGAIN):
            continue
        u = usual(db, kind, key, now)
        if n <= factor * u:
            continue
        action = "block" if mode == "block_ip" or mode == "block" and kind != "ip" else "warn"
        new.append(add(db, kind, key, action, now, "system", n, u, max(lo, factor * u)))
    return new


def add(db, kind, key, action, now, actor, n=0, u=0, limit=0, minutes=None) -> dict:
    minutes = minutes or max(1, db.get_int("guard_block_min", 60))
    until = now + minutes * 60 if action == "block" else 0
    with db.tx():
        rid = db.x("INSERT INTO guard_events(ts,kind,key,action,count,usual,limit_,until,released,actor) "
                   "VALUES(?,?,?,?,?,?,?,?,0,?)", (now, kind, key, action, n, u, limit, until, actor)).lastrowid
        why = f"{n} Empfänger in einer Stunde, üblich höchstens {u}" if n else "von Hand"
        db.audit(actor, "Absender gesperrt" if action == "block" else "Spam-Bremse: Warnung",
                 f"{KINDS[kind]} {key}: {why}"
                 + (f", bis {time.strftime('%d.%m.%Y %H:%M', time.localtime(until))}" if until else ""))
    return dict(db.one("SELECT * FROM guard_events WHERE id=?", (rid,)))


def release(db, event_id: int, actor: str) -> bool:
    now = int(time.time())
    e = db.one("SELECT * FROM guard_events WHERE id=? AND action='block' AND released=0 AND until>?", (event_id, now))
    if not e:
        return False
    db.x("UPDATE guard_events SET released=? WHERE kind=? AND key=? AND released=0 AND until>?", (now, e["kind"], e["key"], now))
    db.audit(actor, "Absender freigegeben", f"{KINDS[e['kind']]} {e['key']}")
    return True


def release_ignored(db, cfg, actor: str):
    """Neue Ausnahme: dazu passende automatische Sperren sofort aufheben (von Hand gesetzte bleiben)"""
    skip = ignored(db, cfg)
    for e in db.q("SELECT * FROM guard_events WHERE action='block' AND actor='system' AND released=0 AND until>?", (int(time.time()),)):
        if skip(e["kind"], e["key"]):
            release(db, e["id"], actor)


def blocks(db, now: int | None = None) -> dict:
    """Aktuell gesperrte Schlüssel je Art für die Postfix-Tabellen"""
    out = {k: [] for k in KINDS}
    for r in db.q("SELECT DISTINCT kind, key FROM guard_events WHERE action='block' AND released=0 AND until>? "
                  "ORDER BY kind, key", (int(now or time.time()),)):
        if KEY_RE.fullmatch(r["key"]) and not (r["kind"] == "ip" and _loopback(r["key"])):
            out[r["kind"]].append(r["key"])
    return out


def message(cfg, e: dict) -> tuple[str, str]:
    what = f"{KINDS[e['kind']]} {e['key']}"
    blocked = e["action"] == "block"
    lines = [f"{what} hat auf {cfg.hostname} in einer Stunde an {e['count']} Empfänger verschickt.",
             f"Üblich waren in den letzten {BASE_DAYS} Tagen höchstens {e['usual']} je Stunde.", ""]
    if blocked:
        lines += [f"Automatisch gesperrt bis {time.strftime('%d.%m.%Y %H:%M', time.localtime(e['until']))}. Weitere Mails werden "
                  "bis dahin vorläufig abgewiesen (450), seriöse Absender versuchen es danach erneut."]
    else:
        lines += ["Es wurde nichts gesperrt (nur Warnung)."]
    lines += ["", "Häufige Ursache ist ein gestohlenes Passwort. Freigeben, sperren oder als Ausnahme eintragen: "
                  "Dashboard, Spam-Bremse."]
    return f"{'Gesperrt' if blocked else 'Auffälliger Versand'}: {what}", "\n".join(lines) + "\n"
