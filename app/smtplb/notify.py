"""Benachrichtigung per E-Mail, wenn andere Relays aktiv werden (Blacklist, Ausfall, Sperre …).

Verglichen wird der Satz der aktiven Relays mit dem zuletzt gemeldeten (Einstellung notify_state).
So geht über einen Neustart nichts verloren, und mehrere Wechsel kurz hintereinander ergeben eine Mail.
Die Mail geht über das eigene Postfix, also über die gerade aktiven Relays; ist keines verfügbar,
wartet sie dort in der Warteschlange."""
import json
import logging
import re
import smtplib
import time
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, make_msgid

from .core import label
from .selector import notice_of, state_of

log = logging.getLogger("smtplb.notify")

SETTLE = 15             # so lange muss die Auswahl unverändert sein, bevor gemeldet wird
POLL = 5
RETRY_MAX = 3600
ADDRESS_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@"
                        r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z][A-Za-z0-9-]{0,61}[A-Za-z0-9]")
STATES = {"active": "aktiv", "standby": "Reserve", "blocked": "gesperrt", "down": "nicht erreichbar"}


def parse_address(value, what="Benachrichtigungsadresse") -> str:
    """Eine Adresse oder leer (= keine Benachrichtigung bzw. Standard-Absender)."""
    if value is None:
        return ""
    v = value.strip() if isinstance(value, str) else "?"
    if v and (len(v) > 254 or not ADDRESS_RE.fullmatch(v)):
        raise ValueError(f"{what} ungültig: genau eine E-Mail-Adresse angeben, "
                         "z. B. admin@example.com (ohne Umlaute)")
    return v


def sender(cfg) -> str:
    return cfg.notify_from or f"notify@{cfg.hostname}"


def _why(r) -> str:
    """Zustand eines Relays in einer Zeile, mit Grund."""
    state = state_of(r)
    text = notice_of(r) or STATES[state]
    if state == "blocked" and r["block_reason"]:
        text += f" ({r['block_reason']})"
    elif state == "down" and r["health_msg"]:
        text += f" ({r['health_msg']})"
    if r["dnsbl_listed"] and not (state == "blocked" and r["block_auto"]):
        text += f", gelistet auf {', '.join(r['dnsbl_listed'])}"
    return " ".join(text.split())


def send(cfg, to: str, subject: str, text: str):
    m = EmailMessage(policy=SMTP)
    m["From"], m["To"], m["Subject"] = sender(cfg), to, subject
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = make_msgid(domain=cfg.hostname)
    m["Auto-Submitted"] = "auto-generated"
    m.set_content(text, cte="quoted-printable")
    host = "::1" if cfg.inet_protocols == "ipv6" else "127.0.0.1"
    with smtplib.SMTP(host, cfg.smtp_port, local_hostname=cfg.hostname, timeout=15) as c:
        c.send_message(m, from_addr=sender(cfg), to_addrs=[to])


def send_test(cfg, to: str):
    send(cfg, to, f"Testmail von {cfg.hostname}",
         f"Diese Testmail wurde im Dashboard von {cfg.hostname} ausgelöst.\n\n"
         "An diese Adresse gehen künftig Nachrichten bei Relay-Wechseln und Alarmen.\n")


def change_mail(cfg, old: dict, relays: list[dict]) -> tuple[str, str]:
    """old: zuletzt gemeldete aktive Relays {id: Name} -> (Betreff, Text)"""
    by_id = {r["id"]: r for r in relays}
    new = {r["id"]: r for r in relays if r["active"]}
    out = [(name, _why(by_id[i]) if i in by_id else "gelöscht") for i, name in old.items() if i not in new]
    into = [label(r) for i, r in new.items() if i not in old]
    head = []
    if out:
        head.append("nicht mehr aktiv: " + ", ".join(n for n, _ in out))
    if into:
        head.append("neu aktiv: " + ", ".join(into))
    if not new:
        head.append("KEIN Relay aktiv")
    lines = [f"Auf {cfg.hostname} haben die aktiven Relays gewechselt.", ""]
    if out:
        lines += ["Nicht mehr aktiv:", *(f"  - {n}: {why}" for n, why in out), ""]
    if into:
        lines += ["Neu aktiv:", *(f"  - {n}" for n in into), ""]
    if not new:
        lines += ["Es ist kein Relay mehr aktiv. Mails bleiben in der Warteschlange, bis eines verfügbar ist.", ""]
    lines += ["Alle Relays:", *(f"  - {label(r)}: {_why(r)}" for r in relays), "",
              f"Stand: {time.strftime('%d.%m.%Y %H:%M:%S')}"]
    return "Relay-Wechsel: " + "; ".join(head), "\n".join(lines) + "\n"


class Notifier:
    def __init__(self, cfg, db, stop_event):
        self.cfg, self.db, self.stop = cfg, db, stop_event
        self.seen, self.since = None, 0.0       # zuletzt gesehene Auswahl, seit wann unverändert
        self.retry_at, self.fails = 0.0, 0

    def _last(self):
        try:
            return {int(k): str(v) for k, v in json.loads(self.db.get("notify_state", "")).items()}
        except (ValueError, AttributeError):
            return None         # noch nie gespeichert

    def step(self, now=None):
        now = time.monotonic() if now is None else now
        relays = self.db.relays()
        active = {r["id"]: label(r) for r in relays if r["active"]}
        if self.seen != set(active):
            self.seen, self.since = set(active), now
            self.retry_at, self.fails = 0.0, 0
        from . import alerts
        last, to, hook = self._last(), self.db.get("notify_email"), alerts.webhook_of(self.db)
        if last is None or not (to or hook) or set(last) == set(active):
            # nichts zu melden: Stand übernehmen (ohne Adresse nichts für später ansammeln)
            if last != active:
                self.db.set("notify_state", json.dumps(active))
            return
        if now - self.since < SETTLE or now < self.retry_at:
            return
        subject, text = change_mail(self.cfg, last, relays)
        try:
            if to:
                send(self.cfg, to, subject, text)
        except (OSError, smtplib.SMTPException) as e:
            self.fails += 1
            wait = min(RETRY_MAX, 30 * 2 ** min(self.fails, 10))
            self.retry_at = now + wait
            log.warning("Benachrichtigung an %s nicht eingeliefert (%s) – neuer Versuch in %d s", to, e, wait)
            return
        self.db.set("notify_state", json.dumps(active))
        alerts.enqueue(self.db, subject, text, email=False)
        if to:
            self.db.audit("system", "Benachrichtigung verschickt", f"an {to}: {subject}")

    def run(self):
        while not self.stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("Benachrichtigung fehlgeschlagen")
            self.stop.wait(POLL)
