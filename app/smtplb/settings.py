"""Server-Einstellungen im Dashboard (bis setup.sh 1.2 standen sie in .env).

Die Datenbank ist die Quelle. Beim Start wird jede dieser Einstellungen, für die noch kein
Wert gespeichert ist, einmal übernommen: aus der gleichnamigen Umgebungsvariablen, wenn sie
gesetzt und nicht leer ist (Startwert von setup.sh install bzw. ältere .env), sonst der
Standard. Danach wird die Umgebungsvariable ignoriert.

Die Werte stehen zusätzlich im Config-Objekt (cfg.hostname, cfg.mynetworks …), das alle Leser
bei jedem Zugriff neu lesen. update() ändert Datenbank und Config gemeinsam; danach muss der
Aufrufer core.reconcile() aufrufen, damit main.cf neu geschrieben und Postfix neu geladen wird.
"""
import ipaddress
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Callable

from .config import LOOPBACK, MIN_PREFIX, default_hostname, parse_network, valid_mail_hostname

log = logging.getLogger("smtplb.settings")

MIB = 1024 * 1024
SIZE_MIN, SIZE_MAX = MIB, 1024 * MIB
DEFAULT_SIZE = 50 * MIB
PROTOCOLS = ("all", "ipv4", "ipv6")
ADMIN_USER_RE = re.compile(r"[A-Za-z0-9._@-]{1,64}")
IPV4_MAPPED = ipaddress.ip_network("::ffff:0:0/96")     # ganz IPv4 in IPv6-Schreibweise
MAX_ENTRIES = 256          # Netze bzw. Proxys je Liste


# ---------- Prüfung (gemeinsam für Startwert und API) ----------
def _parts(value, label) -> list[str]:
    """Liste oder Text (Komma, Leerzeichen, Zeilenumbruch getrennt) -> Einträge."""
    if isinstance(value, (list, tuple)):
        if not all(isinstance(x, str) for x in value):
            raise ValueError(f"{label}: Liste von Texten erwartet")
        value = " ".join(value)
    elif not isinstance(value, str):
        raise ValueError(f"{label}: Text oder Liste erwartet")
    parts = [p for p in re.split(r"[,\s]+", value) if p]
    if len(parts) > MAX_ENTRIES:
        raise ValueError(f"{label}: höchstens {MAX_ENTRIES} Einträge")
    return parts


def _short(v: str) -> str:
    v = "".join(c if c.isprintable() else "?" for c in v)
    return v if len(v) <= 80 else v[:77] + "..."


def parse_hostname(value) -> str:
    if not isinstance(value, str):
        raise ValueError("Hostname: Text erwartet")
    h = value.strip().lower()
    if not valid_mail_hostname(h):
        raise ValueError(f"Hostname ungültig: „{_short(value.strip())}“ (erlaubt sind Buchstaben, "
                         "Ziffern, Punkt und Bindestrich, keine IP-Adresse, z. B. smtp-lb.example.com)")
    return h


def parse_mynetworks(value) -> list[str]:
    nets = []
    for part in _parts(value, "Erlaubte Netze"):
        try:
            n = parse_network(part)
        except ValueError:
            raise ValueError(f"Erlaubte Netze: „{_short(part)}“ ist kein gültiges Netz "
                             "(z. B. 10.0.0.0/8, 192.0.2.10 oder 2001:db8::/32; ohne Zonen-ID)")
        if n.prefixlen < MIN_PREFIX[n.version] or (n.version == 6 and IPV4_MAPPED.subnet_of(n)):
            raise ValueError(f"Erlaubte Netze: {part} ist zu groß (mindestens /{MIN_PREFIX[n.version]}) – "
                             "das wäre praktisch ein offenes Relay")
        s = str(n)
        if s not in LOOPBACK and s not in nets:     # Loopback ist immer erlaubt
            nets.append(s)
    return nets


def parse_proxies(value) -> list[str]:
    out = []
    for part in _parts(value, "Vertraute Proxys"):
        try:
            n = parse_network(part)
        except ValueError:
            raise ValueError(f"Vertraute Proxys: „{_short(part)}“ ist weder eine IP-Adresse noch ein Netz "
                             "in CIDR-Schreibweise (z. B. 192.0.2.20 oder 172.18.0.0/16; ohne Zonen-ID)")
        s = str(n.network_address) if n.prefixlen == n.max_prefixlen else str(n)
        if s not in out:
            out.append(s)
    return out


def parse_size(value) -> int:
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        raise ValueError("Maximale Mailgröße: ganze Zahl (Bytes) erwartet")
    try:
        n = int(value.strip() if isinstance(value, str) else value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"Maximale Mailgröße: ganze Zahl (Bytes) erwartet, nicht „{_short(str(value))}“")
    if not SIZE_MIN <= n <= SIZE_MAX:
        raise ValueError(f"Maximale Mailgröße: erlaubt ist 1 MiB bis 1 GiB ({SIZE_MIN} bis {SIZE_MAX} "
                         f"Bytes), nicht {n}")
    return n


def parse_protocols(value) -> str:
    if not isinstance(value, str) or value.strip() not in PROTOCOLS:
        raise ValueError(f"IP-Protokolle: erlaubt ist {', '.join(PROTOCOLS)}, "
                         f"nicht „{_short(str(value))}“")
    return value.strip()


def parse_admin_user(value) -> str:
    if not isinstance(value, str):
        raise ValueError("Admin-Benutzername: Text erwartet")
    v = value.strip()
    if not ADMIN_USER_RE.fullmatch(v):
        raise ValueError(f"Admin-Benutzername ungültig: „{_short(v)}“ (1 bis 64 Zeichen, erlaubt: "
                         "A–Z a–z 0–9 . _ @ -)")
    return v


# ---------- Verzeichnis der Einstellungen ----------
@dataclass(frozen=True)
class Setting:
    key: str                     # Name in der Datenbank und in der API
    env: str                     # Umgebungsvariable (Startwert, früher .env)
    attr: str                    # Feld im Config-Objekt
    label: str
    parse: Callable[[Any], Any]
    default: Callable[[], Any]


SETTINGS = {s.key: s for s in (
    Setting("mail_hostname", "MAIL_HOSTNAME", "hostname", "Hostname", parse_hostname, default_hostname),
    Setting("mynetworks", "MYNETWORKS", "mynetworks", "Erlaubte Netze", parse_mynetworks, list),
    Setting("trusted_proxies", "TRUSTED_PROXIES", "trusted_proxies", "Vertraute Proxys", parse_proxies,
            lambda: ["127.0.0.1", "::1"]),
    Setting("message_size_limit", "MESSAGE_SIZE_LIMIT", "message_size_limit", "Maximale Mailgröße",
            parse_size, lambda: DEFAULT_SIZE),
    Setting("inet_protocols", "INET_PROTOCOLS", "inet_protocols", "IP-Protokolle", parse_protocols,
            lambda: "all"),
    Setting("admin_user", "ADMIN_USER", "admin_user", "Admin-Benutzername", parse_admin_user,
            lambda: "admin"),
)}


def _dump(value) -> str:
    return " ".join(value) if isinstance(value, list) else str(value)


def _to_cfg(key, value):
    return LOOPBACK + value if key == "mynetworks" else value


def get(cfg, key):
    """Aktueller Wert (mynetworks ohne die implizite Loopback-Adresse)."""
    v = getattr(cfg, SETTINGS[key].attr)
    if key == "mynetworks":
        return [n for n in v if n not in LOOPBACK]
    return list(v) if isinstance(v, list) else v


def current(cfg) -> dict:
    return {k: get(cfg, k) for k in SETTINGS}


def show(key, value) -> str:
    """Für das Protokoll."""
    if isinstance(value, list):
        return ", ".join(value) if value else "(leer)"
    if key == "message_size_limit":
        return f"{value} ({value / MIB:g} MiB)"
    return str(value)


# ---------- Start: Datenbank > Umgebung > Standard ----------
def _salvage(key, raw: str):
    """Was von einem ungültigen Text noch brauchbar ist, sonst None. Bis 1.2 war mehr erlaubt; ein
    einzelner Eintrag darf beim Umstieg nicht alle Netze (oder die Mailgröße) auf den Standard werfen:
    Sonst würden Mails abgewiesen, die vorher angenommen wurden."""
    s = SETTINGS[key]
    if key in ("mynetworks", "trusted_proxies"):
        good = []
        for part in re.split(r"[,\s]+", raw):
            try:
                good += s.parse(part)
            except ValueError:
                pass
        good = list(dict.fromkeys(good))[:MAX_ENTRIES]
        return good or None
    if key == "message_size_limit" and re.fullmatch(r"[0-9]{1,30}", raw):
        n = int(raw)
        return min(max(n, SIZE_MIN), SIZE_MAX) if n else SIZE_MAX      # 0 hieß: unbegrenzt
    return None


def seed(key, environ=None):
    """-> (Wert, Quelle "env"|"default"). Ein ungültiger Startwert verhindert den Start nicht:
    Warnung und der brauchbare Teil bzw. der Standard (korrigiert wird im Dashboard)."""
    s = SETTINGS[key]
    raw = ((os.environ if environ is None else environ).get(s.env) or "").strip()
    if raw:
        try:
            return s.parse(raw), "env"
        except ValueError as e:
            value = _salvage(key, raw)
            if value is not None:
                log.warning("%s ungültig (%s) – verwende %s statt des Standards. Bitte im Dashboard unter "
                            "Einstellungen > Server prüfen.", s.env, e, show(key, value))
                return value, "env"
            log.warning("%s ungültig (%s) – verwende den Standard. Bitte im Dashboard unter "
                        "Einstellungen > Server korrigieren.", s.env, e)
    return s.default(), "default"


def stored(db, key):
    """Gespeicherter Wert, None wenn noch keiner gespeichert ist; ungültig -> Standard."""
    raw = db.get(key, None)
    if raw is None:
        return None
    try:
        return SETTINGS[key].parse(raw)
    except ValueError as e:
        value = _salvage(key, raw)
        if value is None:
            value = SETTINGS[key].default()
        log.warning("Gespeicherte Einstellung %s ungültig (%s) – verwende %s", key, e, show(key, value))
        return value


def init(cfg, db, environ=None):
    """Beim Start: fehlende Werte einmal übernehmen und speichern, dann cfg überlagern."""
    imported = []
    with db.tx():
        for key, s in SETTINGS.items():
            value = stored(db, key)
            if value is None:
                value, source = seed(key, environ)
                db.set(key, _dump(value))
                if source == "env":
                    imported.append(f"{key}={show(key, value)}")
            setattr(cfg, s.attr, _to_cfg(key, value))
        if imported:
            db.audit("system", "Einstellungen übernommen", "Startwerte aus der Umgebung (.env): "
                     + "; ".join(imported))
    if imported:
        log.info("Einstellungen aus der Umgebung übernommen (ab jetzt im Dashboard): %s",
                 ", ".join(i.split("=", 1)[0] for i in imported))


def lookup(db, key, environ=None):
    """Für `smtplb get`: gespeicherter Wert, sonst der Wert, den der nächste Start übernähme."""
    value = stored(db, key)
    return seed(key, environ)[0] if value is None else value


# ---------- Änderung über die API ----------
def parse_changes(body: dict) -> dict:
    """Nur die Schlüssel aus body; ValueError (deutsch, nennt den falschen Eintrag) bei Unsinn."""
    return {k: s.parse(body[k]) for k, s in SETTINGS.items() if k in body}


def diff(cfg, changes: dict) -> list[tuple[str, Any, Any]]:
    """-> [(key, alt, neu)], nur wirklich geänderte Werte."""
    return [(k, old, new) for k, new in changes.items() if new != (old := get(cfg, k))]


def store(db, diffs):
    for key, _, new in diffs:
        db.set(key, _dump(new))


def persist(cfg, db, key):
    """Aktuellen Wert aus cfg speichern."""
    db.set(key, _dump(get(cfg, key)))


def assign(cfg, diffs):
    """Erst nach dem COMMIT aufrufen. Die Zuweisung ersetzt das Objekt: Leser sehen alt oder neu."""
    for key, _, new in diffs:
        setattr(cfg, SETTINGS[key].attr, _to_cfg(key, new))


def update(cfg, db, changes: dict) -> list[tuple[str, Any, Any]]:
    """Schreibt geänderte Werte in DB und cfg -> diff(). Aufrufer: core.reconcile()."""
    diffs = diff(cfg, changes)
    with db.tx():
        store(db, diffs)
    assign(cfg, diffs)
    return diffs
