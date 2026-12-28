"""Konfiguration aus Umgebungsvariablen (.env, von setup.sh erzeugt)."""
import ipaddress
import os
import re
import socket
from dataclasses import dataclass, field

PATH_RE = re.compile(r"/[A-Za-z0-9._/-]*")  # landet ungequotet in main.cf
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


MIN_PREFIX = {4: 8, 6: 32}  # größere Netze in MYNETWORKS wären praktisch ein offenes Relay


def valid_host(host: str) -> bool:
    return bool(HOST_RE.fullmatch(host or ""))


def parse_ip(value: str) -> str:
    """IP-Adresse normalisieren; Zonen-IDs (fe80::1%eth0) sind nicht erlaubt."""
    if "%" in value:
        raise ValueError(f"Zonen-ID nicht erlaubt: {value!r}")
    return str(ipaddress.ip_address(value.strip()))


def parse_network(value: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    if "%" in value:
        raise ValueError(f"Zonen-ID nicht erlaubt: {value!r}")
    return ipaddress.ip_network(value.strip(), strict=False)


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


def load() -> Config:
    e = os.environ.get
    hostname = (e("MAIL_HOSTNAME") or socket.getfqdn() or "smtp-relay.localdomain").lower()
    if not valid_host(hostname):
        raise SystemExit(f"MAIL_HOSTNAME ungültig: {hostname!r}")
    try:
        nets = parse_networks(e("MYNETWORKS", ""), min_prefix=True)
    except ValueError as ex:
        raise SystemExit(f"MYNETWORKS ungültig: {ex}")
    for lo in ("127.0.0.0/8", "::1/128"):
        if lo not in nets:
            nets.insert(0, lo)
    seed = [parse_relay_spec(s) for s in re.split(r"[,\s]+", e("RELAYS", "")) if s]
    try:
        proxies = [str(n.network_address) if n.prefixlen == n.max_prefixlen else str(n)
                   for n in (parse_network(p) for p in re.split(r"[,\s]+",
                                                                e("TRUSTED_PROXIES", "127.0.0.1,::1")) if p)]
    except ValueError as ex:
        raise SystemExit(f"TRUSTED_PROXIES ungültig (IPs oder Netze in CIDR-Schreibweise): {ex}")
    data_dir = e("DATA_DIR", "/data")
    if not PATH_RE.fullmatch(data_dir):
        raise SystemExit(f"DATA_DIR ungültig: {data_dir!r}")
    protos = e("INET_PROTOCOLS", "all")
    if protos not in ("all", "ipv4", "ipv6"):
        protos = "all"
    return Config(
        data_dir=data_dir,
        smtp_port=int(e("SMTP_PORT", "25")),
        submission_port=int(e("SUBMISSION_PORT", "587")),
        http_port=int(e("HTTP_PORT", "8443")),
        dns_port=int(e("DNS_PORT", "5335")),
        http_bind=e("HTTP_BIND", "0.0.0.0"),
        hostname=hostname,
        mynetworks=nets,
        relays_seed=seed,
        message_size_limit=int(e("MESSAGE_SIZE_LIMIT", "52428800")),
        admin_user=e("ADMIN_USER", "admin"),
        trusted_proxies=proxies,
        inet_protocols=protos,
    )
