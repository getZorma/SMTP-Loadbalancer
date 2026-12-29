"""Konfiguration aus Umgebungsvariablen (.env, von setup.sh erzeugt).

Seit 1.3 stehen nur noch Ports, Dashboard-Adresse und Zeitzone in .env. Hostname, erlaubte
Netze, vertraute Proxys, Mailgröße, IP-Protokolle und Admin-Benutzer liegen in der Datenbank
(settings.py); load() belegt sie nur mit Standardwerten vor."""
import ipaddress
import logging
import os
import re
import socket
from dataclasses import dataclass, field

log = logging.getLogger("smtplb.config")

PATH_RE = re.compile(r"/[A-Za-z0-9._/-]*")  # landet ungequotet in main.cf
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


MIN_PREFIX = {4: 8, 6: 32}  # größere Netze in mynetworks wären praktisch ein offenes Relay
LOOPBACK = ["127.0.0.0/8", "::1/128"]   # immer in mynetworks, wird nicht gespeichert
FALLBACK_HOSTNAME = "smtp-relay.localdomain"


def valid_host(host: str) -> bool:
    return bool(HOST_RE.fullmatch(host or ""))


def valid_mail_hostname(host: str) -> bool:
    """Wie valid_hostname() in Postfix: mit einem anderen myhostname (rein numerisch wie 192.0.2.1,
    leere oder zu lange Teile, Bindestrich am Rand eines Teils) beendet sich Postfix."""
    return (valid_host(host) and not re.fullmatch(r"[0-9.]+", host)
            and all(re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?", p) for p in host.split(".")))


def default_hostname() -> str:
    """FQDN des Hosts, wenn er gültig ist (Host-Netz: der Container sieht den Hostnamen des Servers)."""
    try:
        h = (socket.getfqdn() or "").strip().lower()
    except OSError:
        h = ""
    return h if valid_mail_hostname(h) else FALLBACK_HOSTNAME


def parse_ip(value: str) -> str:
    """IP-Adresse normalisieren; Zonen-IDs (fe80::1%eth0) sind nicht erlaubt."""
    if "%" in value:
        raise ValueError(f"Zonen-ID nicht erlaubt: {value!r}")
    return str(ipaddress.ip_address(value.strip()))


def parse_network(value: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    if "%" in value:
        raise ValueError(f"Zonen-ID nicht erlaubt: {value!r}")
    n = ipaddress.ip_network(value.strip(), strict=False)
    if n.version == 6 and n.prefixlen >= 96 and n.network_address.ipv4_mapped is not None:
        # ::ffff:10.0.0.0/104 -> 10.0.0.0/8: Postfix und das Dashboard sehen solche Clients als IPv4,
        # und die Mindestgröße für IPv4 gilt auch in dieser Schreibweise (::ffff:0:0/96 = ganz IPv4)
        return ipaddress.ip_network((n.network_address.ipv4_mapped, n.prefixlen - 96))
    return n


def parse_relay_spec(spec: str) -> dict:
    """'host[:port][=public_ip]' -> dict. Wirft ValueError bei Unsinn."""
    spec = spec.strip()
    public_ip = ""
    if "=" in spec:
        spec, public_ip = spec.split("=", 1)
        public_ip = parse_ip(public_ip)
    port = 25
    if ":" in spec:
        spec, p = spec.rsplit(":", 1)
        port = int(p)
    host = spec.strip().lower()
    if not valid_host(host) or not 1 <= port <= 65535:
        raise ValueError(f"ungültiges Relay: {spec!r}")
    return {"host": host, "port": port, "public_ip": public_ip}


def parse_networks(value: str, min_prefix: bool = False) -> list[str]:
    """min_prefix=True: Netze größer als /8 (IPv4) bzw. /32 (IPv6) ablehnen."""
    nets = []
    for part in re.split(r"[,\s]+", value or ""):
        if part:
            n = parse_network(part)
            if min_prefix and n.prefixlen < MIN_PREFIX[n.version]:
                raise ValueError(f"{part}: Netz zu groß (mindestens /{MIN_PREFIX[n.version]}) – "
                                 "das wäre praktisch ein offenes Relay")
            nets.append(str(n))
    return nets


@dataclass
class Config:
    data_dir: str = "/data"
    smtp_port: int = 25
    submission_port: int = 587
    http_port: int = 8443
    dns_port: int = 5335
    http_bind: str = "0.0.0.0"
    hostname: str = ""
    mynetworks: list[str] = field(default_factory=list)
    relays_seed: list[dict] = field(default_factory=list)
    message_size_limit: int = 52428800
    admin_user: str = "admin"
    notify_from: str = ""                      # Absender der Alarme; leer = notify@<hostname>
    trusted_proxies: list[str] = field(default_factory=list)   # Netze (CIDR)
    inet_protocols: str = "all"
    postfix_dir: str = "/etc/postfix"
    run_dir: str = "/run/smtplb"

    @property
    def db_path(self): return os.path.join(self.data_dir, "db", "smtplb.sqlite")
    @property
    def spool_dir(self): return os.path.join(self.data_dir, "spool")
    @property
    def log_file(self): return os.path.join(self.data_dir, "log", "mail.log")
    @property
    def tls_cert(self): return os.path.join(self.data_dir, "tls", "cert.pem")
    @property
    def tls_key(self): return os.path.join(self.data_dir, "tls", "key.pem")
    @property
    def passwd_file(self):  # wird aus der DB erzeugt; liegt in /run, damit Dovecot ihn lesen kann
        return os.path.join(self.run_dir, "smtp-users.passwd")
    @property
    def auth_socket(self): return os.path.join(self.run_dir, "dovecot-auth")


def _env(name: str, default: str = "") -> str:
    """Leere Werte zählen wie nicht gesetzte (Compose übergibt fehlende Schlüssel als KEY="")."""
    v = os.environ.get(name, "")
    return v if v.strip() else default


def load() -> Config:
    data_dir = _env("DATA_DIR", "/data")
    if not PATH_RE.fullmatch(data_dir):
        raise SystemExit(f"DATA_DIR ungültig: {data_dir!r}")
    # RELAYS: einmaliger Startwert (seed_relays), danach verwaltet das Dashboard die Relays
    seed = []
    for spec in re.split(r"[,\s]+", _env("RELAYS")):
        if not spec:
            continue
        try:
            seed.append(parse_relay_spec(spec))
        except ValueError as e:
            log.warning("RELAYS: Eintrag %r übersprungen (%s) – Relays im Dashboard unter "
                        "Einstellungen > Relays prüfen.", spec, e)
    return Config(
        data_dir=data_dir,
        smtp_port=int(_env("SMTP_PORT", "25")),
        submission_port=int(_env("SUBMISSION_PORT", "587")),
        http_port=int(_env("HTTP_PORT", "8443")),
        dns_port=int(_env("DNS_PORT", "5335")),
        http_bind=_env("HTTP_BIND", "0.0.0.0"),
        relays_seed=seed,
        # Standardwerte; settings.init() überlagert sie mit der Datenbank (bzw. dem Startwert)
        hostname=default_hostname(),
        mynetworks=list(LOOPBACK),
        trusted_proxies=["127.0.0.1", "::1"],
    )
