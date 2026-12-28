"""Eigener rekursiver DNS-Resolver (Unbound) nur für die Blacklist-Abfragen.

Spamhaus & Co. beantworten keine Anfragen, die über große öffentliche Resolver
kommen. Unbound fragt deshalb selbst ab den Root-Servern (keine Forwarder) und
lauscht nur auf 127.0.0.1:DNS_PORT (Host-Netzwerk: nie Port 53).
"""
import logging
import os
import subprocess

from .service import Service

log = logging.getLogger("smtplb.resolver")

CONF = """\
# erzeugt von smtplb
server:
  interface: 127.0.0.1
  port: {port}
  access-control: 127.0.0.0/8 allow
  do-ip4: yes
  do-ip6: no
  do-udp: yes
  do-tcp: yes
  do-daemonize: no
  chroot: ""
  username: "{user}"
  directory: "{run_dir}"
  pidfile: ""
  use-syslog: no
  logfile: ""
  log-time-ascii: yes
  verbosity: 0
  num-threads: 1
  # keine DNSSEC-Validierung: ohne Trust-Anchor-Pflege im Container zu fragil
  module-config: "iterator"
  qname-minimisation: yes
  hide-identity: yes
  hide-version: yes
  harden-glue: yes
  msg-cache-size: 4m
  rrset-cache-size: 8m
remote-control:
  control-enable: no
"""


class Resolver(Service):
    """Startet Unbound und startet ihn neu, falls er stirbt (Blacklist-Prüfung
    ist nicht kritisch – deshalb kein Container-Abbruch, dnsbl fällt dann auf den
    System-Resolver zurück). Unbound legt keine PID-Datei an (pidfile: ""), ein
    unsauberer Stopp hinterlässt also nichts, was den Neustart verhindert."""
    name = "Unbound"

    def spawn(self):
        os.makedirs(self.cfg.run_dir, exist_ok=True)
        conf = os.path.join(self.cfg.run_dir, "unbound.conf")
        user = "unbound" if os.geteuid() == 0 and _user_exists("unbound") else ""
        with open(conf, "w") as f:
            f.write(CONF.format(port=self.cfg.dns_port, run_dir=self.cfg.run_dir, user=user))
        return subprocess.Popen(["unbound", "-d", "-c", conf])


def _user_exists(name: str) -> bool:
    import pwd
    try:
        pwd.getpwnam(name)
        return True
    except KeyError:
        return False
