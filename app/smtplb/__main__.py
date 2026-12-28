"""Einstiegspunkt: `python -m smtplb run | set-admin-password | version`."""
import logging
import os
import signal
import subprocess
import sys
import threading
import time

from . import __version__, auth, config, dovecot
from .core import Core
from .db import DB
from .logparse import Tailer
from .postfix import Postfix
from .resolver import Resolver

log = logging.getLogger("smtplb")


def ensure_tls(cfg):
    if os.path.exists(cfg.tls_cert) and os.path.exists(cfg.tls_key):
        return
    os.makedirs(os.path.dirname(cfg.tls_cert), exist_ok=True)
    log.info("Erzeuge selbstsigniertes TLS-Zertifikat für %s", cfg.hostname)
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
         "-subj", f"/CN={cfg.hostname}", "-addext", f"subjectAltName=DNS:{cfg.hostname}",
         "-keyout", cfg.tls_key, "-out", cfg.tls_cert],
        check=True, capture_output=True)
    os.chmod(cfg.tls_key, 0o600)


def seed_relays(cfg, db):
    if db.get("relays_seeded"):
        return
    for r in cfg.relays_seed:
        # healthy=0 bis zur ersten Prüfung: ein Tippfehler erscheint nie als "ok"
        db.x("INSERT OR IGNORE INTO relays(host,port,public_ip,healthy) VALUES(?,?,?,0)",
             (r["host"], r["port"], r["public_ip"]))
    db.set("relays_seeded", "1")


def _terminate(signum, frame):
    # uvicorn fängt SIGTERM/SIGINT selbst ab und löst das Signal nach dem Herunterfahren
    # erneut aus; ohne eigenen Handler würde der Prozess dann sofort sterben und
    # Postfix/Dovecot nicht sauber beenden.
    raise SystemExit(0)


def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    import uvicorn
    from .web import create_app

    signal.signal(signal.SIGTERM, _terminate)
    signal.signal(signal.SIGINT, _terminate)
    cfg = config.load()
    db = DB(cfg.db_path)
    seed_relays(cfg, db)
    ensure_tls(cfg)
    postfix = Postfix(cfg)
    core = Core(cfg, db, postfix)
    unbound = Resolver(cfg)
    dove = dovecot.Dovecot(cfg, db)
    try:
        unbound.start()
        dove.start()
        postfix.write_master()
        core.reconcile()
        postfix.start()
        log.info("smtplb %s gestartet: SMTP %s, Submission %s, Dashboard %s:%s, DNS 127.0.0.1:%s",
                 __version__, cfg.smtp_port, cfg.submission_port, cfg.http_bind, cfg.http_port,
                 cfg.dns_port)
        if not auth.has_admin_password(db):
            log.warning("Noch kein Admin-Passwort gesetzt: ./setup.sh passwd")

        def watchdog():
            # nur ohne Postfix ist der Dienst tot; Dovecot und Unbound werden neu gestartet
            while not core.stop_event.wait(15):
                if not postfix.running():
                    if core.stop_event.is_set():  # Herunterfahren läuft
                        return
                    log.error("Postfix läuft nicht mehr – beende Container")
                    os._exit(1)

        def resolver_loop():
            unbound.supervise(core.stop_event)

        def dovecot_loop():
            dove.supervise(core.stop_event)

        tailer = Tailer(cfg.log_file, db, core.stop_event)
        for fn in (core.health_loop, core.dnsbl_loop, core.maintenance_loop, tailer.run, watchdog,
                   resolver_loop, dovecot_loop):
            threading.Thread(target=fn, daemon=True, name=fn.__name__).start()

        uvicorn.run(create_app(cfg, db, core), host=cfg.http_bind, port=cfg.http_port,
                    log_level="warning", access_log=False)
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        log.info("Beende Dienste")
        core.stop_event.set()
        core.wake_dnsbl.set()
        postfix.stop()
        dove.stop()
        unbound.stop()


def set_admin_password():
    cfg = config.load()
    pw = sys.stdin.readline().rstrip("\n")
    try:
        auth.set_admin_password(DB(cfg.db_path), pw)
    except ValueError as e:
        raise SystemExit(str(e))
    print("Admin-Passwort gesetzt.")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run":
        run()
    elif cmd == "set-admin-password":
        set_admin_password()
    elif cmd == "version":
        print(__version__)
    else:
        raise SystemExit(f"Unbekannter Befehl: {cmd}")


if __name__ == "__main__":
    main()
