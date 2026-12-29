"""Postfix: Konfiguration erzeugen, starten, neu laden, Queue abfragen."""
import json
import logging
import math
import os
import re
import subprocess
import threading
import time

from . import guard
from .logparse import mask_addresses

log = logging.getLogger("smtplb.postfix")
TIMEOUT_RC = 124

MASTER_CF = """\
# erzeugt von smtplb - nicht von Hand ändern
{smtp_port} inet n - n - - smtpd
  -o smtpd_client_restrictions=permit_mynetworks,reject
  -o smtpd_client_connection_rate_limit=30
  -o smtpd_client_connection_count_limit=10
{submission_port} inet n - n - - smtpd
  -o syslog_name=postfix/submission
  -o smtpd_tls_security_level=encrypt
  -o smtpd_sasl_auth_enable=yes
  -o smtpd_relay_restrictions=permit_sasl_authenticated,reject
pickup    unix  n       -       n       60      1       pickup
cleanup   unix  n       -       n       -       0       cleanup
qmgr      unix  n       -       n       300     1       qmgr
tlsmgr    unix  -       -       n       1000?   1       tlsmgr
rewrite   unix  -       -       n       -       -       trivial-rewrite
bounce    unix  -       -       n       -       0       bounce
defer     unix  -       -       n       -       0       bounce
trace     unix  -       -       n       -       0       bounce
verify    unix  -       -       n       -       1       verify
flush     unix  n       -       n       1000?   0       flush
proxymap  unix  -       -       n       -       -       proxymap
proxywrite unix -       -       n       -       1       proxymap
smtp      unix  -       -       n       -       -       smtp
relay     unix  -       -       n       -       -       smtp
showq     unix  n       -       n       -       -       showq
error     unix  -       -       n       -       -       error
retry     unix  -       -       n       -       -       error
discard   unix  -       -       n       -       -       discard
local     unix  -       n       n       -       -       local
virtual   unix  -       n       n       -       -       virtual
lmtp      unix  -       -       n       -       -       lmtp
anvil     unix  -       -       n       -       1       anvil
scache    unix  -       -       n       -       1       scache
postlog   unix-dgram n  -       n       -       1       postlogd
"""

MAIN_CF = """\
# erzeugt von smtplb - nicht von Hand ändern
compatibility_level = 3.6
queue_directory = {spool}
maillog_file = {log_file}
maillog_file_prefixes = {data_dir}, /var, /dev/stdout
maillog_file_compressor = gzip
myhostname = {hostname}
myorigin = $myhostname
mydestination =
local_recipient_maps =
local_transport = error:5.1.1 local delivery disabled
alias_maps =
alias_database =
inet_interfaces = all
inet_protocols = {inet_protocols}
mynetworks = {mynetworks}
smtpd_banner = $myhostname ESMTP
biff = no
append_dot_mydomain = no
readme_directory = no
notify_classes =
message_size_limit = {size_limit}
mailbox_size_limit = 0

# Annahme: Port 25 nur aus mynetworks, Port 587 nur mit Login (master.cf)
smtpd_relay_restrictions = permit_mynetworks, reject
# < und > in Adressen (quoted local-part) würden Felder im Postfix-Log fälschen
smtpd_recipient_restrictions = check_client_access cidr:{blocked_ip}, check_sasl_access texthash:{blocked_login}, check_sender_access texthash:{blocked_address}, check_recipient_access regexp:{{{{/[<>]/ REJECT invalid address}}}}
smtpd_sender_restrictions = check_sender_access regexp:{{{{/^<>$$/ DUNNO}},{{/[<>]/ REJECT invalid address}}}}
# ohne Relay (retry-Transport) annehmen und in die Warteschlange legen statt 450 beim RCPT
smtpd_reject_unlisted_recipient = no
# d= und s= jeder DKIM-Signatur protokollieren (domains.py), sonst wird nichts geprüft oder geändert
header_checks = regexp:{{{{/^DKIM-Signature:.*[;[:space:]]d=([^;[:space:]]+).*[;[:space:]]s=([^;[:space:]]+)/ INFO dkim d=$$1 s=$$2}},{{/^DKIM-Signature:.*[;[:space:]]s=([^;[:space:]]+).*[;[:space:]]d=([^;[:space:]]+)/ INFO dkim d=$$2 s=$$1}}}}
smtpd_tls_cert_file = {tls_cert}
smtpd_tls_key_file = {tls_key}
smtpd_tls_security_level = may
smtpd_tls_auth_only = yes
smtpd_sasl_type = dovecot
smtpd_sasl_path = {auth_socket}
smtpd_sasl_auth_enable = no

# Auslieferung an die Relays
smtp_tls_security_level = {tls_level}
smtp_tls_CApath = /etc/ssl/certs
smtp_connect_timeout = 10s
minimal_backoff_time = 120s
maximal_backoff_time = 900s
queue_run_delay = 60s
transport_maps = {transport}
smtp_fallback_relay = {fallback}
"""


def nexthop(relay: dict) -> str:
    return f"[{relay['host']}]:{relay['port']}"


TLS_LEVELS = {"may": "may", "encrypt": "encrypt", "verify": "secure"}
QUEUES = ("incoming", "active", "deferred", "maildrop", "hold")
FLUSH_MIN_INTERVAL = 60


def size_limit(cfg, relays: list[dict]) -> int:
    """Kleinstes Limit aus der eingestellten Mailgröße und den per EHLO SIZE angekündigten Limits
    der benutzbaren Relays (0 = unbekannt/unbegrenzt wird ignoriert). So wird eine zu große
    Mail schon bei der Einlieferung abgelehnt statt später auf einem Teil der Relays zu bouncen."""
    limits = [r.get("size_limit") or 0 for r in relays if r["active"] or not r["blocked"]]
    limits = [x for x in [cfg.message_size_limit, *limits] if x and x > 0]
    return min(limits) if limits else 0


def _randmap(relays) -> str:
    """randmap wählt jeden Eintrag gleich oft: Gewichte (Hochfahren) durch mehrfache Einträge"""
    w = [r.get("weight", 100) for r in relays]
    g = math.gcd(*w)
    return "randmap:{" + ", ".join("smtp:" + nexthop(r) for r, x in zip(relays, w) for _ in range(x // g)) + "}"


def block_file(cfg, kind: str) -> str:
    return os.path.join(cfg.postfix_dir, f"blocked_{kind}")


def route_file(cfg, i: int) -> str:
    return os.path.join(cfg.postfix_dir, f"route_{i}")


def render_main_cf(cfg, relays: list[dict], relay_tls: str = "may", routes: dict | None = None) -> str:
    """relays: Zeilen aus der DB (mit active/blocked/healthy). Welche Relays aktiv sind,
    entscheidet selector.plan – auch ein gesperrtes, wenn sonst keines erreichbar ist."""
    active = [r for r in relays if r["active"]]
    standby = [r for r in relays if not r["active"] and not r["blocked"] and r["healthy"]]
    standby.sort(key=lambda r: bool(r.get("warm")))     # geschonte Relays zuletzt
    if active:
        # Anbieter mit eigenen Relays (agents.routes), davor geprüft: Muster je Domain -> Zufallswahl.
        # Muster statt texthash: randmap antwortet schon auf die ganze Adresse, Postfix fragt mit der
        # Domain allein also nie. Ersetzungen ($1) erlaubt trivial-rewrite nicht.
        transport = ", ".join(["pipemap:{regexp:" + route_file(cfg, i) + ", " + _randmap(rs) + "}"
                               for i, (_, rs) in enumerate((routes or {}).values())] + [_randmap(active)])
    else:
        transport = "static:{retry:4.3.0 Kein Relay verfuegbar}"
    fallback = ", ".join(nexthop(r) for r in standby + active) if active else ""
    return MAIN_CF.format(
        spool=cfg.spool_dir, log_file=cfg.log_file, data_dir=cfg.data_dir,
        hostname=cfg.hostname, inet_protocols=cfg.inet_protocols,
        mynetworks=" ".join(f"[{n.split('/')[0]}]/{n.split('/')[1]}" if ":" in n else n
                            for n in cfg.mynetworks),
        size_limit=size_limit(cfg, relays), tls_cert=cfg.tls_cert, tls_key=cfg.tls_key,
        auth_socket=cfg.auth_socket, transport=transport, fallback=fallback,
        tls_level=TLS_LEVELS.get(relay_tls, "may"),
        **{f"blocked_{k}": block_file(cfg, k) for k in guard.KINDS})


def _raise(e):
    raise e


class Postfix:
    def __init__(self, cfg):
        self.cfg = cfg
        self.started = False
        self.applied = None             # zuletzt erfolgreich übernommene main.cf
        self.applied_tables = {}        # deren Tabellen (einzelne Anbieter, gesperrte Absender)
        self.applied_active = set()     # deren aktive Relays (Nexthops)
        self.applied_protocols = None   # deren inet_protocols (Änderung braucht stop + start)
        self.start_failed = False       # letztes stop + start gescheitert: Postfix läuft nicht
        self.restart_lock = threading.Lock()   # Watchdog wartet, solange stop + start läuft
        self.flush_lock = threading.Lock()
        self.flush_timer = None
        self.last_flush = 0.0

    def _run(self, *args, check=True, timeout=60):
        try:
            return subprocess.run(args, check=check, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            if check:
                raise
            log.warning("%s: Zeitüberschreitung", " ".join(args))
            return subprocess.CompletedProcess(args, TIMEOUT_RC, "", "Zeitüberschreitung")
        except OSError as e:
            if check:
                raise
            log.warning("%s: %s", " ".join(args), e)
            return subprocess.CompletedProcess(args, TIMEOUT_RC, "", str(e))

    def write_master(self):
        with open(os.path.join(self.cfg.postfix_dir, "master.cf"), "w") as f:
            f.write(MASTER_CF.format(smtp_port=self.cfg.smtp_port,
                                     submission_port=self.cfg.submission_port))

    def apply(self, relays: list[dict], relay_tls: str = "may", routes: dict | None = None,
              blocks: dict | None = None) -> bool:
        """Schreibt main.cf und lädt Postfix neu, wenn sie sich gegenüber dem zuletzt
        erfolgreich übernommenen Stand geändert hat (ein fehlgeschlagenes reload wird
        beim nächsten Aufruf wiederholt)."""
        path = os.path.join(self.cfg.postfix_dir, "main.cf")
        new = render_main_cf(self.cfg, relays, relay_tls, routes)
        tables = {route_file(self.cfg, i): "".join(f"/@{re.escape(d)}$/ x\n" for d in doms)
                  for i, (doms, _) in enumerate((routes or {}).values())}
        # Spam-Bremse: gesperrte IPs, Logins und Absenderadressen (guard.blocks)
        tables.update({block_file(self.cfg, k): "".join(f"{x} {guard.REPLY}\n" for x in (blocks or {}).get(k, []))
                       for k in guard.KINDS})
        active = {nexthop(r) for r in relays if r["active"]}
        if (new, tables) == (self.applied, self.applied_tables) and not self.start_failed:
            return False
        for file, text in tables.items():       # vor main.cf, die darauf verweist
            with open(file + ".tmp", "w") as f:
                f.write(text)
            os.replace(file + ".tmp", file)
        self.applied_tables = tables
        try:
            with open(path) as f:
                old = f.read()
        except FileNotFoundError:
            old = ""
        if old != new:
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                f.write(new)
            os.replace(tmp, path)
        protocols = self.cfg.inet_protocols
        if not self.started:            # `postfix start` liest die Datei
            self.applied, self.applied_active, self.applied_protocols = new, active, protocols
            return True
        if self.start_failed or (self.applied_protocols is not None and protocols != self.applied_protocols):
            # inet_protocols übernimmt Postfix nicht per reload, nur bei stop + start
            if not self.restart():
                return True             # wird beim nächsten Abgleich wiederholt
            log.info("Postfix neu gestartet (inet_protocols = %s)", protocols)
        else:
            r = self._run("postfix", "reload", check=False)
            if r.returncode != 0:
                log.error("postfix reload fehlgeschlagen (wird wiederholt): %s", r.stderr.strip())
                self.applied_tables = None
                return True
            log.info("Postfix neu geladen")
        added = active - self.applied_active
        self.applied, self.applied_active, self.applied_protocols = new, active, protocols
        if added:
            # zurückgestellte Mails über das neu aktive Relay versuchen
            self.schedule_flush()
        return True

    def schedule_flush(self):
        """Höchstens ein wartender Flush, frühestens FLUSH_MIN_INTERVAL nach dem letzten
        (kurz warten, bis die Postfix-Prozesse die neue main.cf haben)."""
        with self.flush_lock:
            if self.flush_timer is not None:
                return
            delay = max(2.0, self.last_flush + FLUSH_MIN_INTERVAL - time.time())
            self.flush_timer = threading.Timer(delay, self._timed_flush)
            self.flush_timer.daemon = True
            self.flush_timer.start()

    def _timed_flush(self):
        with self.flush_lock:
            self.flush_timer = None
        self.flush()

    def start(self):
        os.makedirs(self.cfg.spool_dir, exist_ok=True)
        # das Log enthält vollständige Adressen: nur root (postlogd öffnet es vor dem
        # Rechteabgeben als root, ebenso `postfix logrotate` und der Tailer)
        logdir = os.path.dirname(self.cfg.log_file)
        os.makedirs(logdir, mode=0o700, exist_ok=True)
        os.chmod(logdir, 0o700)
        r = self._run("postfix", "start", check=False, timeout=120)
        if r.returncode != 0:
            raise RuntimeError(f"postfix start: {r.stdout}{r.stderr}")
        self.started = True

    def stop(self):
        if self.started:
            self._run("postfix", "stop", check=False)
            self.started = False

    def restart(self) -> bool:
        """stop + start (Mails in der Warteschlange bleiben im Spool). Der Watchdog wartet
        währenddessen. Scheitert der Start (start_failed), macht das Dashboard die Änderung
        rückgängig; sonst versucht es der nächste Abgleich bzw. der Watchdog."""
        with self.restart_lock:
            self._run("postfix", "stop", check=False, timeout=120)
            r = self._run("postfix", "start", check=False, timeout=120)
        self.start_failed = r.returncode != 0
        if self.start_failed:
            log.error("postfix start nach stop fehlgeschlagen: %s", (r.stdout + r.stderr).strip())
            return False
        return True

    def running(self) -> bool:
        with self.restart_lock:
            # hängt `postfix status` nur, gilt Postfix weiter als laufend (Watchdog)
            return self._run("postfix", "status", check=False, timeout=30).returncode in (0, TIMEOUT_RC)

    def queue(self, limit=200) -> dict:
        r = self._run("postqueue", "-j", check=False, timeout=30)
        if r.returncode != 0:
            # nie "0" melden, wenn die Warteschlange nicht lesbar war
            err = (r.stderr or "").strip() or f"postqueue: Exit {r.returncode}"
            return {"count": None, "items": [], "error": err[:300]}
        items, count = [], 0
        for line in r.stdout.splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            count += 1
            if len(items) < limit:
                rc = m.get("recipients", [])
                items.append({
                    "qid": m.get("queue_id"), "queue": m.get("queue_name"),
                    "arrival": m.get("arrival_time"), "size": m.get("message_size"),
                    "sender_domain": (m.get("sender") or "").rpartition("@")[2] or "(bounce)",
                    "rcpt_domains": sorted({(x.get("address") or "").rpartition("@")[2] for x in rc}),
                    "reason": mask_addresses(next(
                        (x.get("delay_reason") for x in rc if x.get("delay_reason")), "")),
                })
        return {"count": count, "items": items}

    def queue_count(self) -> int | None:
        """Anzahl Mails aus den Spool-Dateien (billig, für die Übersicht alle 10 s);
        None, wenn das Spool-Verzeichnis nicht lesbar ist."""
        n = 0
        try:
            for q in QUEUES:
                d = os.path.join(self.cfg.spool_dir, q)
                if not os.path.isdir(d):
                    continue
                for _, _, files in os.walk(d, onerror=_raise):
                    n += len(files)
        except OSError:
            return None
        return n

    def flush(self):
        self.last_flush = time.time()
        self._run("postqueue", "-f", check=False, timeout=30)

    def rotate_log(self, max_bytes=50 * 1024 * 1024, keep=5):
        try:
            if os.path.getsize(self.cfg.log_file) < max_bytes:
                return
        except OSError:
            return
        self._run("postfix", "logrotate", check=False)
        d = os.path.dirname(self.cfg.log_file)
        base = os.path.basename(self.cfg.log_file) + "."
        old = sorted(f for f in os.listdir(d) if f.startswith(base))
        for f in old[:-keep]:
            os.unlink(os.path.join(d, f))
