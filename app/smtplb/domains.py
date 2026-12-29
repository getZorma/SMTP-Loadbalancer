"""SPF, DKIM und DMARC der Absenderdomains: Erlauben sie den Versand über unsere Relays?

SPF wird für die Versand-IP jedes Relays ausgewertet (RFC 7208, ohne Makros). DKIM-Selektoren stehen
nicht im DNS, sondern nur in den Mails: Postfix protokolliert d= und s= jeder Signatur (header_checks),
logparse sammelt sie in dkim_seen; hier wird geprüft, ob der Schlüssel dazu veröffentlicht ist."""
import ipaddress
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor

import dns.exception
import dns.resolver
import dns.reversename

from . import dnsbl
from .core import label
from .guard import domain_matcher

log = logging.getLogger("smtplb.domains")

DAYS = 7                # Absenderdomains aus diesem Zeitraum
MAX_DOMAINS = 300
EVERY = 86400
RETRY = 3600            # nach DNS-Fehlern
BATCH = 40
MAX_LOOKUPS = 10        # RFC 7208, 4.6.4
NAME_RE = re.compile(r"[a-z0-9_]([a-z0-9_.-]{0,251}[a-z0-9])?")


class TempError(Exception):
    pass


class PermError(Exception):
    pass


def query(resolver, name: str, rtype: str) -> list[str]:
    """Antworten als Text; [] = gibt es nicht. DNS-Störung: TempError."""
    try:
        ans = resolver.resolve(name, rtype)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except (dns.exception.DNSException, ValueError, UnicodeError) as e:
        raise TempError(f"{name}: {type(e).__name__}")
    if rtype == "TXT":
        return [b"".join(r.strings).decode("utf-8", "replace") for r in ans]
    if rtype == "MX":
        return [str(r.exchange).rstrip(".") for r in ans]
    return [r.to_text() for r in ans]


def spf_record(resolver, domain: str) -> str | None:
    recs = [t for t in query(resolver, domain, "TXT") if t.lower() == "v=spf1" or t.lower().startswith("v=spf1 ")]
    if len(recs) > 1:
        raise PermError(f"{domain} hat mehrere SPF-Einträge")
    return recs[0] if recs else None


def spf(resolver, ip: str, domain: str, state: dict | None = None) -> str:
    """-> pass, fail, softfail, neutral oder none; PermError/TempError wie im RFC"""
    state = {"n": 0} if state is None else state
    rec = spf_record(resolver, domain)
    if rec is None:
        return "none"
    addr = ipaddress.ip_address(ip)
    rr = "A" if addr.version == 4 else "AAAA"

    def lookup():
        state["n"] += 1
        if state["n"] > MAX_LOOKUPS:
            raise PermError(f"mehr als {MAX_LOOKUPS} DNS-Abfragen nötig")

    def name_of(spec):
        if "%" in spec:
            raise PermError("Makros werden nicht ausgewertet")
        return (spec or domain).rstrip(".")

    def in_hosts(hosts, plen):
        for h in hosts:
            for a in query(resolver, h, rr):
                if addr in ipaddress.ip_network(f"{a}/{plen}", strict=False):
                    return True
        return False
    redirect = None
    for term in rec.split()[1:]:
        m = re.fullmatch(r"([a-z][a-z0-9_.-]*)=(.*)", term, re.I)
        if m:
            if m[1].lower() == "redirect":
                redirect = m[2]
            continue
        m = re.fullmatch(r"([+?~-]?)([a-z0-9]+)(?::([^/]*(?:/(?!/?\d).*)?))?((?:/\d+)?(?://\d+)?)", term, re.I)
        if term.lower().lstrip("+?~-").startswith("ip6:"):
            q = term[0] if term[0] in "+?~-" else ""
            m = (None, q, "ip6", term.split(":", 1)[1], "")
        if not m:
            raise PermError(f"nicht verstanden: {term[:60]}")
        q, mech, spec, cidr = m[1], m[2].lower(), m[3] or "", m[4]
        v4 = re.match(r"/(\d+)", cidr)
        v6 = re.search(r"//(\d+)", cidr)
        plen = (int(v4[1]) if v4 else 32) if addr.version == 4 else (int(v6[1]) if v6 else 128)
        try:
            if mech == "all":
                hit = True
            elif mech in ("ip4", "ip6"):
                net = ipaddress.ip_network(spec + (cidr if mech == "ip4" else ""), strict=False)
                hit = net.version == addr.version and addr in net
            elif mech == "a":
                lookup()
                hit = in_hosts([name_of(spec)], plen)
            elif mech == "mx":
                lookup()
                hit = in_hosts(query(resolver, name_of(spec), "MX")[:10], plen)
            elif mech == "include":
                lookup()
                sub = spf(resolver, ip, name_of(spec), state)
                if sub == "none":
                    raise PermError(f"include:{spec} hat keinen SPF-Eintrag")
                hit = sub == "pass"
            elif mech == "exists":
                lookup()
                hit = bool(query(resolver, name_of(spec), "A"))
            elif mech == "ptr":     # veraltet; Namen, die auf die IP zurückzeigen
                lookup()
                base = name_of(spec)
                hit = any((n == base or n.endswith("." + base)) and addr in map(ipaddress.ip_address, query(resolver, n, rr))
                          for n in (x.rstrip(".") for x in query(resolver, str(dns.reversename.from_address(ip)), "PTR")[:10]))
            else:
                raise PermError(f"unbekannt: {mech[:30]}")
        except ValueError:
            raise PermError(f"ungültig: {term[:60]}")
        if hit:
            return {"": "pass", "+": "pass", "-": "fail", "~": "softfail", "?": "neutral"}[q]
    if redirect:
        lookup()
        sub = spf(resolver, ip, name_of(redirect), state)
        if sub == "none":
            raise PermError(f"redirect={redirect} hat keinen SPF-Eintrag")
        return sub
    return "neutral"


def dmarc(resolver, domain: str) -> dict:
    """Eintrag der Domain oder der nächsten übergeordneten (dann gilt sp=, falls gesetzt)"""
    parts = domain.split(".")
    for i in range(max(1, len(parts) - 1)):
        at = ".".join(parts[i:])
        recs = [t for t in query(resolver, "_dmarc." + at, "TXT") if t.lower().replace(" ", "").startswith("v=dmarc1")]
        if len(recs) == 1:
            tags = {k.strip().lower(): v.strip() for k, _, v in (x.partition("=") for x in recs[0].split(";")) if k.strip()}
            p = (tags.get("sp") if i else None) or tags.get("p", "none")
            return {"policy": p.lower() if p.lower() in ("none", "quarantine", "reject") else "none", "at": at, "record": recs[0][:500]}
        if recs:
            return {"policy": "", "at": at, "error": "mehrere DMARC-Einträge"}
    return {"policy": ""}


def dkim(db, resolver, domain: str) -> list[dict]:
    """Zuletzt gesehene Signaturen, die zur Absenderdomain passen (gleiche oder über-/untergeordnete Domain)"""
    out = []
    for r in db.q("SELECT domain, selector, ts FROM dkim_seen ORDER BY ts DESC"):
        d = r["domain"]
        if not (d == domain or domain.endswith("." + d) or d.endswith("." + domain)):
            continue
        recs = query(resolver, f"{r['selector']}._domainkey.{d}", "TXT")
        key = any(re.search(r"(?:^|;)\s*p=\s*[A-Za-z0-9+/]", t) for t in recs)
        out.append({"domain": d, "selector": r["selector"], "seen": r["ts"], "key": key})
        if len(out) >= 5:
            break
    return out


def check(db, resolver, domain: str, ips: dict) -> dict:
    """ips: {relay_id: (Name, IP)}. -> gespeichertes Ergebnis"""
    out = {"spf": {}, "spf_record": "", "spf_error": "", "dmarc": {}, "dkim": [], "error": ""}
    try:
        try:
            out["spf_record"] = (spf_record(resolver, domain) or "")[:1000]
            for rid, (_, ip) in ips.items():
                out["spf"][str(rid)] = spf(resolver, ip, domain) if out["spf_record"] else "none"
        except PermError as e:
            out["spf_error"] = str(e)[:200]
        out["dmarc"] = dmarc(resolver, domain)
        out["dkim"] = dkim(db, resolver, domain)
    except TempError as e:
        out["error"] = f"DNS-Fehler ({e})"[:200]
    out["status"] = status(out)
    db.x("INSERT OR REPLACE INTO domain_checks(domain,ts,result) VALUES(?,?,?)", (domain, int(time.time()), json.dumps(out)))
    return out


def status(r: dict) -> str:
    """bad: SPF verbietet oder nennt ein Relay nicht bzw. DKIM-Schlüssel fehlt; warn: Empfehlung offen"""
    if r["error"]:
        return "unknown"
    if r["spf_error"] or any(v != "pass" for v in r["spf"].values()) or any(not k["key"] for k in r["dkim"]):
        return "bad"
    if not r["dmarc"].get("policy") or not r["dkim"]:
        return "warn"
    return "ok" if r["spf"] else "unknown"


def relay_ips(db) -> dict:
    out = {}
    for r in db.relays():
        ip, _ = dnsbl.public_ip_of(r)
        if ip:
            out[r["id"]] = (label(r), ip)
    return out


def senders(db, now: int) -> list[dict]:
    """Absenderdomains der letzten Tage mit Anzahl, ohne NetworkBox Domains und Sammelnamen"""
    boxed = domain_matcher(db.get("networkbox_domains").split())
    rows = db.q("SELECT sender_domain d, SUM(count) c FROM agg_hour WHERE hour>=? AND status IN ('sent','bounced') "
                "GROUP BY sender_domain ORDER BY c DESC", (now - DAYS * 86400,))
    return [{"domain": r["d"], "count": r["c"]} for r in rows if NAME_RE.fullmatch(r["d"]) and not boxed(r["d"])][:MAX_DOMAINS]


def listing(db, now: int) -> dict:
    done = {r["domain"]: r for r in db.q("SELECT * FROM domain_checks")}
    items = []
    for s in senders(db, now):
        r = done.get(s["domain"])
        items.append({**s, "ts": r["ts"] if r else None, "result": json.loads(r["result"]) if r else None})
    return {"items": items, "relays": [{"id": i, "label": n, "ip": ip} for i, (n, ip) in relay_ips(db).items()], "days": DAYS}


def step(cfg, db, now: int | None = None) -> int:
    """Prüft die fälligen Domains (neue, dann die ältesten). -> Anzahl"""
    now = int(now or time.time())
    db.x("DELETE FROM domain_checks WHERE ts<?", (now - 30 * 86400,))
    db.x("DELETE FROM dkim_seen WHERE ts<?", (now - 30 * 86400,))
    done = {r["domain"]: (r["ts"], json.loads(r["result"])["status"]) for r in db.q("SELECT * FROM domain_checks")}

    def due(d):
        if d not in done:
            return True
        ts, st = done[d]
        return now - ts >= (RETRY if st == "unknown" else EVERY)
    todo = sorted((s["domain"] for s in senders(db, now) if due(s["domain"])), key=lambda d: done.get(d, (0,))[0])[:BATCH]
    if not todo:
        return 0
    ips, resolver = relay_ips(db), dnsbl.make_resolver(cfg.dns_port)[0]
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda d: check(db, resolver, d, ips), todo))
    return len(todo)


def loop(cfg, db, stop):
    stop.wait(60)
    while not stop.is_set():
        n = 0
        try:
            n = step(cfg, db)
        except Exception:
            log.exception("Prüfung der Absenderdomains fehlgeschlagen")
        stop.wait(20 if n >= BATCH else 900)
