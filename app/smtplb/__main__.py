"""Einstiegspunkt: `python -m smtplb run | set-admin-password | reset-2fa [name] | get <name> | version`."""
import logging
import os
import signal
import subprocess
import sys
import threading
import time

from . import __version__, alerts, auth, config, domains, dovecot, settings
from .core import Core, label
from .db import DB
from .logparse import Tailer
from .notify import Notifier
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


def start_postfix(cfg, db, core):
    """Ohne IPv6 (bzw. IPv4) auf dem Server startet Postfix mit inet_protocols=ipv6 (ipv4) nicht. Die
    Einstellung steht in der Datenbank: ohne Dashboard ließe sie sich nicht mehr korrigieren."""
    try:
        core.postfix.start()
    except RuntimeError as e:
        old = cfg.inet_protocols
        if old == "all":
            raise
        log.error("Postfix startet mit inet_protocols = %s nicht (%s) – versuche \"all\"", old, e)
        cfg.inet_protocols = "all"
        core.reconcile()
        core.postfix.start()
        settings.persist(cfg, db, "inet_protocols")
        db.audit("system", "Einstellungen geändert", f"inet_protocols: {old} → all "
                 f"(Postfix startet mit „{old}“ auf diesem Server nicht)")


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
    settings.init(cfg, db)      # Hostname, Netze, Proxys …: Datenbank > Umgebung > Standard
    cfg.notify_from = db.get("notify_from")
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
        start_postfix(cfg, db, core)
        log.info("smtplb %s gestartet: SMTP %s, Submission %s, Dashboard %s:%s, DNS 127.0.0.1:%s",
                 __version__, cfg.smtp_port, cfg.submission_port, cfg.http_bind, cfg.http_port,
                 cfg.dns_port)
        if not auth.has_admin_password(db):
            log.warning("Noch kein Admin-Passwort gesetzt: ./setup.sh passwd")

        def watchdog():
            # nur ohne Postfix ist der Dienst tot; Dovecot und Unbound werden neu gestartet
            while not core.stop_event.wait(15):
                if not postfix.running():
                    with core.lock:     # läuft gerade eine Änderung (stop + start, evtl. zurück)?
                        alive = postfix.running()
                    if alive:
                        continue
                    if core.stop_event.is_set():  # Herunterfahren läuft
                        return
                    log.error("Postfix läuft nicht mehr – beende Container")
                    os._exit(1)

        def resolver_loop():
            unbound.supervise(core.stop_event)

        def domains_loop():
            domains.loop(cfg, db, core.stop_event)

        def dovecot_loop():
            dove.supervise(core.stop_event)

        tailer = Tailer(cfg.log_file, db, core.stop_event)
        notifier = Notifier(cfg, db, core.stop_event)
        for fn in (core.health_loop, core.dnsbl_loop, core.maintenance_loop, tailer.run, notifier.run,
                   alerts.Alerts(cfg, db, core).run, watchdog,
                   resolver_loop, dovecot_loop, domains_loop):
            threading.Thread(target=fn, daemon=True, name=fn.__name__).start()

        # proxy_headers=False: uvicorn glaubt sonst X-Forwarded-For von 127.0.0.1 immer, egal was
        # unter "Vertraute Proxys" steht; das wertet web.client_ip() aus
        uvicorn.run(create_app(cfg, db, core), host=cfg.http_bind, port=cfg.http_port,
                    log_level="warning", access_log=False, proxy_headers=False)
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


def reset_2fa(name: str | None):
    """Zwei-Faktor ausschalten, wenn App und Ersatzcodes verloren sind (ohne Name: Haupt-Admin)"""
    cfg = config.load()
    db = DB(cfg.db_path)
    key = "" if name is None else auth.find(db, settings.lookup(db, "admin_user"), name)
    if key is None:
        raise SystemExit(f"Benutzer {name} nicht gefunden")
    auth.disable_totp(db, key)
    db.audit("Konsole", "Zwei-Faktor ausgeschaltet", name or "Haupt-Admin")
    print("Zwei-Faktor-Anmeldung ausgeschaltet.")


GET_KEYS = (*settings.SETTINGS, "relays")


def get(name: str | None):
    """Gibt eine Einstellung aus (Listen kommagetrennt), z. B. für setup.sh status oder bei
    vergessenem Admin-Benutzernamen: docker exec smtp-relay smtplb get admin_user"""
    if name not in GET_KEYS:
        raise SystemExit(f"Verwendung: smtplb get <{'|'.join(GET_KEYS)}>")
    db = DB(config.load().db_path)
    if name == "relays":
        value = [label(r) for r in db.relays()]
    else:
        value = settings.lookup(db, name)
    print(", ".join(value) if isinstance(value, list) else value)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run":
        run()
    elif cmd == "set-admin-password":
        set_admin_password()
    elif cmd == "reset-2fa":
        reset_2fa(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "get":
        get(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "version":
        print(__version__)
    else:
        raise SystemExit(f"Unbekannter Befehl: {cmd}")


if __name__ == "__main__":
    main()
