"""Blacklist-Prüfung (DNSBL) der öffentlichen Relay-IPs."""
import ipaddress
import re
import socket
from concurrent.futures import ThreadPoolExecutor

import dns.exception
import dns.resolver

ZONE_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")
DQS_KEY_RE = re.compile(r"[a-z0-9]{10,64}")
SPAMHAUS_LABEL = "zen.spamhaus.org"
SPAMHAUS_SUFFIX = ".spamhaus.org"
DEFAULT_DNS_PORT = 5335


def zones_from_settings(db) -> list[tuple[str, str]]:
    """-> [(anzeigename, abfragezone)]

    Mit Spamhaus-DQS-Key wird z.B. zen.spamhaus.org als <key>.zen.dq.spamhaus.net
    abgefragt (statt, nie zusätzlich). Der Key taucht nur in der Abfragezone auf."""
    key = db.get("spamhaus_dqs_key").strip().lower()
    dqs = bool(DQS_KEY_RE.fullmatch(key))
    out, seen = [], set()
    for z in re.split(r"[,\s]+", db.get("dnsbl_zones").lower()):
        if not z or not ZONE_RE.match(z) or z in seen:
            continue
        seen.add(z)
        q = z
        if dqs and z.endswith(SPAMHAUS_SUFFIX):
            q = f"{key}.{z[:-len(SPAMHAUS_SUFFIX)]}.dq.spamhaus.net"
        out.append((z, q))
    return out


def local_resolver(port: int = DEFAULT_DNS_PORT, timeout: float = 3, lifetime: float = 6):
    """Resolver, der nur den eigenen Unbound auf 127.0.0.1:port fragt."""
    r = dns.resolver.Resolver(configure=False)
    r.nameservers = ["127.0.0.1"]
    r.port = port
    r.timeout, r.lifetime = timeout, lifetime
    return r


def make_resolver(port: int = DEFAULT_DNS_PORT):
    """-> (resolver, fallback). Antwortet der eigene Unbound nicht, wird der
    System-Resolver benutzt (fallback=True) – Spamhaus lehnt das evtl. ab."""
    try:
        local_resolver(port, timeout=2, lifetime=3).resolve(".", "NS")
        return local_resolver(port), False
    except dns.exception.DNSException:
        pass
    try:
        sysr = dns.resolver.Resolver()
    except dns.exception.DNSException:  # keine resolv.conf
        return local_resolver(port), False
    sysr.timeout, sysr.lifetime = 3, 6
    return sysr, True


def public_ip_of(relay: dict) -> tuple[str, str]:
    """-> (ip, hinweis). ip leer, wenn nicht prüfbar."""
    ip = relay.get("public_ip") or ""
    if not ip:
        try:
            ip = socket.getaddrinfo(relay["host"], None, socket.AF_INET)[0][4][0]
        except OSError:
            return "", "Hostname nicht auflösbar"
    addr = ipaddress.ip_address(ip)
    if addr.version != 4:
        return "", "nur IPv4 wird geprüft"
    if not addr.is_global:
        return "", f"{ip} ist keine öffentliche IP – bitte öffentliche IP eintragen"
    return ip, ""


def _lookup(ip: str, zone: str, resolver) -> str:
    """-> 'listed' | 'clean' | 'error'"""
    name = ".".join(reversed(ip.split("."))) + "." + zone
    try:
        answers = resolver.resolve(name, "A")
    except dns.resolver.NXDOMAIN:
        return "clean"
    except dns.resolver.NoAnswer:
        return "clean"
    except dns.exception.DNSException:
        return "error"
    codes = [a.to_text() for a in answers]
    # 127.255.255.x = Abfrage abgelehnt/Fehler (z.B. öffentlicher Resolver)
    real = [c for c in codes if c.startswith("127.") and not c.startswith("127.255.255.")]
    if real:
        return "listed"
    return "error" if codes else "clean"


def check_ip(ip: str, zones: list[tuple[str, str]], resolver=None,
             dns_port: int = DEFAULT_DNS_PORT) -> dict:
    """-> {'listed': [namen], 'errors': [namen]}

    Ohne `resolver` wird der eigene Unbound (127.0.0.1:dns_port) benutzt,
    ersatzweise der System-Resolver (siehe make_resolver)."""
    if resolver is None:
        resolver = make_resolver(dns_port)[0]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda z: _lookup(ip, z[1], resolver), zones))
    return {
        "listed": [z[0] for z, r in zip(zones, results) if r == "listed"],
        "errors": [z[0] for z, r in zip(zones, results) if r == "error"],
    }


def sanity_check(zones: list[tuple[str, str]], resolver) -> list[str]:
    """RFC 5782: 127.0.0.2 muss gelistet sein, 127.0.0.1 nicht. -> Namen der Zonen, die das
    nicht erfüllen (abgeschaltete Liste mit Wildcard-Antwort, umschreibender Resolver …).
    Wird in jedem Lauf neu geprüft, nichts wird zwischengespeichert."""
    if not zones:
        return []
    jobs = [(z, ip) for z in zones for ip in ("127.0.0.2", "127.0.0.1")]
    with ThreadPoolExecutor(max_workers=8) as pool:
        res = list(pool.map(lambda j: _lookup(j[1], j[0][1], resolver), jobs))
    out = {z: True for z in zones}
    for (z, ip), r in zip(jobs, res):
        if r != ("listed" if ip == "127.0.0.2" else "clean"):
            out[z] = False
    return [z[0] for z, ok in out.items() if not ok]
