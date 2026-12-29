"""Postfix-Log auswerten: Zustellungen pro Relay, Absender-/Empfängerdomain, Client, Ablehnungen."""
import glob
import gzip
import logging
import os
import re
import time
from collections import Counter

from . import guard

log = logging.getLogger("smtplb.log")

LINE_RE = re.compile(
    r"^(?:(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d+) (?P<time>\d\d:\d\d:\d\d)|(?P<iso>\d{4}-\d\d-\d\dT\S+))"
    r" \S+ (?P<svc>postfix(?:/[\w-]+)*)/(?P<prog>[\w-]+)\[\d+\]: (?P<msg>.*)$")
QID = r"(?P<qid>[0-9A-Za-z]{6,})"
CLIENT_RE = re.compile(rf"^{QID}: client=(?P<host>[^\[]*)\[(?P<ip>[^\]]+)\]"
                       r"(?:.*?sasl_username=(?P<sasl>[^,\s]+))?")
FROM_RE = re.compile(rf"^{QID}: from=<(?P<from>[^>]*)>, size=(?P<size>\d+), nrcpt=(?P<nrcpt>\d+)")
DKIM_RE = re.compile(rf"^{QID}: info: header DKIM-Signature: .*: dkim d=(?P<d>[A-Za-z0-9._-]{{1,253}}) "
                     r"s=(?P<s>[A-Za-z0-9._-]{1,200})$", re.S)
EXPIRED_RE = re.compile(rf"^{QID}: from=<(?P<from>[^>]*)>, status=expired, returned to sender")
TO_RE = re.compile(rf"^{QID}: to=<(?P<to>[^>]*)>,(?: orig_to=<[^>]*>,)? relay=(?P<relay>[^,]+),"
                   r".*? delay=(?P<delay>[\d.]+),.*? dsn=(?P<dsn>[\d.]+), status=(?P<status>\w+)"
                   r"(?: \((?P<detail>.*)\))?$")
REMOVED_RE = re.compile(rf"^{QID}: removed$")
REJECT_RE = re.compile(r"^(?:NOQUEUE|[0-9A-Za-z]{6,}): reject: \w+ from (?P<host>[^\[]*)\[(?P<ip>[^\]]+)\]: "
                       r"(?P<code>\d{3}) (?P<dsn>[\d.]+) (?P<rest>.*)$")
# Rest einer reject-Zeile. Absender und Empfänger wählt der Client; in Anführungszeichen dürfen sie
# auch < > und ganze Felder ("x>; from=<…") enthalten. Deshalb muss die Zeile vollständig und ohne
# weitere spitze Klammern passen, sonst gilt nur der von Postfix stammende Text (REJECT_TEXT_RE).
REJECT_REST_RE = re.compile(r"^(?P<subject><[^<>]*>: )?(?P<text>[^<>]*?);(?: from=<(?P<from>[^<>]*)>)?"
                            r"(?: to=<(?P<to>[^<>]*)>)?(?: proto=\S+)?(?: helo=<[^<>]*>)?$")
REJECT_TEXT_RE = re.compile(r"(?P<text>Client host rejected: Access denied|"
                            r"(?:Sender|Recipient) address rejected: (?:invalid address|Access denied)|"
                            r"(?:Client host|Sender address|SASL login name) rejected: Sending limit exceeded, temporarily blocked|"
                            r"Message size exceeds fixed limit); (?:from|to|proto)=")
DOMAIN_RE = re.compile(r"[\w.-]{1,255}|\[[0-9A-Fa-f:.IPv]{1,60}\]")
RELAY_RE = re.compile(r"^(?P<host>[^\[]+)\[(?P<ip>[^\]]+)\]:(?P<port>\d+)$")
# Ablehnungen ohne NOQUEUE-Zeile (Formate aus Postfix 3.7.11, im Container geprüft)
AUTH_FAIL_RE = re.compile(r"^warning: (?P<host>[^\[\s]*)\[(?P<ip>[^\]]+)\]: SASL (?P<mech>[\w-]+) "
                          r"authentication failed: (?P<why>.*?)(?:, sasl_username=(?P<user>.*))?$")
LIMIT_RE = re.compile(r"^warning: Connection (?P<kind>rate|concurrency) limit exceeded: (?P<n>\d+) "
                      r"from (?P<host>[^\[\s]*)\[(?P<ip>[^\]]+)\] for service \S+$")
SYNTAX_RE = re.compile(r"^warning: Illegal address syntax from (?P<host>[^\[\s]*)\[(?P<ip>[^\]]+)\] "
                       r"in (?P<cmd>MAIL|RCPT) command: ")
TOO_BIG_RE = re.compile(rf"^warning: {QID}: (?:queue file size limit exceeded|"      # DATA
                        r"BDAT request from [^\[\s]*\[(?P<ip>[^\]]+)\] exceeds message size limit)$")
DISCONNECT_RE = re.compile(r"^disconnect from (?P<host>[^\[\s]*)\[(?P<ip>[^\]]+)\](?P<stats>( \w+=\d+(/\d+)?)*)$")
# Befehle, die Postfix vor STARTTLS mit "530 5.7.0 Must issue a STARTTLS command first" abweist
# (das loggt Postfix nicht als reject; sichtbar ist es nur in der Statistik der disconnect-Zeile)
POST_TLS_CMDS = ("mail", "rcpt", "data", "bdat", "auth", "vrfy", "etrn", "expn")
CMD_STAT_RE = re.compile(r" (?P<cmd>\w+)=(?P<ok>\d+)/(?P<total>\d+)")

MONTHS = {m: i + 1 for i, m in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
STATUS_MAP = {"sent": "sent", "deferred": "deferred", "bounced": "bounced", "expired": "bounced"}
REJECTED = "(abgelehnt)"       # Statistik-Schlüssel für Ablehnungen (Domains wählt der Client)
REJECT_ROWS_PER_HOUR = 20      # Detailzeilen je Client-IP und Stunde (gezählt wird alles, agg_reject)
# Verschiedene Client-IPs je Stunde; darüber wird unter OTHER_CLIENTS gezählt (ein IPv6-/64 oder ein
# Botnetz könnte die Tabellen sonst unbegrenzt wachsen lassen)
REJECT_CLIENTS_PER_HOUR = 1000
OTHER_CLIENTS = "(weitere)"
UNKNOWN_CLIENT = "(unbekannt)"
CLIENT_BUCKETS = (OTHER_CLIENTS, UNKNOWN_CLIENT)    # stehen in der Spalte client, wo keine IP bekannt ist
# Gründe einer Ablehnung (feste Codes; die Oberfläche übersetzt sie)
REASONS = ("not_whitelisted", "auth_failed", "auth_required", "tls_required", "too_large",
           "invalid_address", "rate_limited", "sender_blocked", "other")
SERVICES = ("smtp", "submission")   # Port 25 bzw. 587 (Syslog-Name postfix/smtpd bzw. postfix/submission/smtpd)
# für alte Zeilen ohne Dienst: diese Gründe kommen nur auf einem Port vor
REASON_SERVICE = {"not_whitelisted": "smtp", "auth_required": "submission", "auth_failed": "submission",
                  "tls_required": "submission"}
# Adressen in SMTP-Antworten: nur die Domain bleibt (vollständige Adressen stehen nur in agg_addr/queue_meta)
_ANGLE_ADDR = re.compile(r"<(?:\"[^\"]*\"|[^<>\s\"]*)@([^<>@\s]+)>")
_BARE_ADDR = re.compile(r"(?:\"[^\"]*\"|[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+)@(\[[^\]\s]*\]|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)")


def mask_addresses(text: str) -> str:
    """'<max.muster@example.com>' und 'max.muster@example.com' -> '…@example.com'"""
    if not text or "@" not in text:
        return text
    return _BARE_ADDR.sub(r"…@\1", _ANGLE_ADDR.sub(r"…@\1", text))


def classify(text: str, service: str = "") -> str:
    """SMTP-Antwort bzw. Logtext einer Ablehnung -> Grund (REASONS). service: "smtp",
    "submission" oder "" (alte Zeilen)."""
    t = (text or "").lower()
    if "sending limit exceeded" in t:       # guard.REPLY
        return "sender_blocked"
    if "client host rejected: access denied" in t:
        return "not_whitelisted"
    if "relay access denied" in t or "recipient address rejected: access denied" in t:
        # Port 25 weist Clients außerhalb von mynetworks schon als "Client host rejected" ab;
        # auf Port 587 heißt "Access denied" beim Empfänger: nicht angemeldet
        return "not_whitelisted" if service == "smtp" else "auth_required"
    if "authentication required" in t or "not logged in" in t:
        return "auth_required"
    if "authentication failed" in t:
        return "auth_failed"
    if "must issue a starttls command" in t or "encryption required" in t:
        return "tls_required"
    if "5.3.4" in t or "size exceeds" in t or "file too big" in t or "size limit exceeded" in t:
        return "too_large"
    if "invalid address" in t or "address syntax" in t:
        return "invalid_address"
    if "limit exceeded" in t or "too many connections" in t:
        return "rate_limited"
    return "other"


def _login(user) -> str:
    """Versuchter Login-Name aus der Postfix-Zeile: nur druckbare Zeichen, höchstens 64."""
    if not user or user == "(unavailable)":    # Postfix kennt den Namen nicht (z. B. Unsinn statt Base64)
        return ""
    u = "".join(c for c in user.strip() if c.isprintable() and not c.isspace())
    return u[:64]


def domain_of(addr: str) -> str:
    if not addr:
        return "(bounce)"
    d = addr.rpartition("@")[2].lower().strip(".")
    return d[:255] or "(unbekannt)"


def norm_addr(addr: str) -> str:
    """Adresse für die Statistik: Groß-/Kleinschreibung zusammengefasst, Länge begrenzt."""
    return addr.strip().lower().rstrip(".")[:320]


def _reject_domain(addr: str) -> str:
    """Wie domain_of, für Ablehnungen (ungeprüfte Adresse): ohne gültige Domain nie Teile des Postfachs."""
    d = domain_of(addr)
    return d if d == "(bounce)" or "@" in addr and DOMAIN_RE.fullmatch(d) else "(unbekannt)"


def _subject(subject, ip) -> str:
    """'<adresse>: ' am Anfang der Antwort ohne Postfach; der Client selbst ('<host[ip]>: ') bleibt."""
    if not subject:
        return ""
    s = subject[1:-3]
    if re.fullmatch(r"[\w.-]*" + re.escape(f"[{ip}]"), s):
        return subject
    d = _reject_domain(s)
    return "…: " if d == "(unbekannt)" else f"…@{d}: "


def parse_ts(m, now=None) -> int:
    now = now or time.time()
    if m["iso"]:
        try:
            from datetime import datetime
            return int(datetime.fromisoformat(m["iso"]).timestamp())
        except ValueError:
            return int(now)
    lt = time.localtime(now)
    h, mi, s = (int(x) for x in m["time"].split(":"))
    year = lt.tm_year
    ts = time.mktime((year, MONTHS.get(m["mon"], lt.tm_mon), int(m["day"]), h, mi, s, 0, 0, -1))
    if ts > now + 86400:  # Jahreswechsel: Dezember-Zeile im Januar gelesen
        ts = time.mktime((year - 1, MONTHS.get(m["mon"], lt.tm_mon), int(m["day"]), h, mi, s, 0, 0, -1))
    return int(ts)


def parse_line(line: str, now=None) -> dict | None:
    """Eine Logzeile -> Ereignis-Dict oder None."""
    m = LINE_RE.match(line.rstrip("\n"))
    if not m:
        return None
    msg, prog = m["msg"], m["prog"]
    if prog == "smtpd":
        c = CLIENT_RE.match(msg)
        if c:
            return {"type": "client", "qid": c["qid"], "client": c["ip"], "sasl_user": c["sasl"] or ""}
        return _smtpd_reject(m, msg, now)
    if prog == "cleanup":
        k = DKIM_RE.match(msg)
        return {"type": "dkim", "ts": parse_ts(m, now), "domain": k["d"].lower().strip("."), "selector": k["s"].lower()} if k else None
    if prog == "qmgr":
        f = FROM_RE.match(msg)
        if f:
            return {"type": "from", "ts": parse_ts(m, now), "nrcpt": int(f["nrcpt"]), "qid": f["qid"], "sender_domain": domain_of(f["from"]),
                    "sender": norm_addr(f["from"]), "size": int(f["size"])}
        x = EXPIRED_RE.match(msg)
        if x:  # Zustellfrist abgelaufen: eine Zeile je Mail, keine to=-Zeilen mehr
            return {"type": "expired", "ts": parse_ts(m, now), "qid": x["qid"],
                    "sender_domain": domain_of(x["from"]), "sender": norm_addr(x["from"])}
    if prog in ("qmgr", "postsuper"):
        r = REMOVED_RE.match(msg)
        if r:
            return {"type": "removed", "qid": r["qid"]}
        return None
    t = TO_RE.match(msg)
    if t and t["status"] in STATUS_MAP:
        ev = {"type": "delivery", "ts": parse_ts(m, now), "qid": t["qid"],
              "rcpt_domain": domain_of(t["to"]), "rcpt": norm_addr(t["to"]), "status": STATUS_MAP[t["status"]],
              "dsn": t["dsn"], "delay": float(t["delay"]),
              "detail": mask_addresses(t["detail"] or "")[:300],
              "relay_host": "", "relay_ip": "", "relay_port": 0}
        rm = RELAY_RE.match(t["relay"])
        if rm:
            ev.update(relay_host=rm["host"].lower(), relay_ip=rm["ip"], relay_port=int(rm["port"]))
        return ev
    return None


def _reject_ev(m, now, service, reason, client, dsn, detail, sender="", rcpt="", login=""):
    return {"type": "reject", "ts": parse_ts(m, now), "client": client, "dsn": dsn,
            "sender_domain": sender, "rcpt_domain": rcpt, "detail": mask_addresses(detail)[:300],
            "reason": reason, "service": service, "sasl_user": login}


def _smtpd_reject(m, msg, now) -> dict | None:
    """Ablehnungen von smtpd (Port 25: postfix/smtpd, Port 587: postfix/submission/smtpd)."""
    service = "submission" if m["svc"].endswith("/submission") else "smtp"
    r = REJECT_RE.match(msg)
    if r:
        f = REJECT_REST_RE.match(r["rest"])
        if f:
            return _reject_ev(m, now, service, classify(f"{r['code']} {f['text']}", service), r["ip"], r["dsn"],
                              f"{r['code']} {_subject(f['subject'], r['ip'])}{f['text']}",
                              _reject_domain(f["from"]) if f["from"] is not None else "(unbekannt)",
                              _reject_domain(f["to"]) if f["to"] else "(unbekannt)")
        # Adresse mit < oder >: nichts davon übernehmen (Felder nicht sicher trennbar, Postfach unmaskiert)
        t = REJECT_TEXT_RE.search(r["rest"])
        text = f"{r['code']} {t['text'] if t else '(Antworttext nicht auswertbar)'}"
        return _reject_ev(m, now, service, classify(text, service), r["ip"], r["dsn"], text,
                          "(unbekannt)", "(unbekannt)")
    if not msg.startswith(("warning: ", "disconnect from ")):
        return None
    a = AUTH_FAIL_RE.match(msg)
    if a:   # falsches Passwort oder unbekannter Benutzer (kein reject-Eintrag, nur diese Warnung)
        return _reject_ev(m, now, service, "auth_failed", a["ip"], "5.7.8",
                          f"535 5.7.8 SASL {a['mech']} authentication failed: {a['why']}",
                          login=_login(a["user"]))
    lim = LIMIT_RE.match(msg)
    if lim:
        return _reject_ev(m, now, service, "rate_limited", lim["ip"], "4.7.0",
                          f"421 4.7.0 Connection {lim['kind']} limit exceeded: {lim['n']}")
    syn = SYNTAX_RE.match(msg)
    if syn:   # die Adresse selbst wird nicht gespeichert
        text = ("501 5.1.7 Bad sender address syntax" if syn["cmd"] == "MAIL"
                else "501 5.1.3 Bad recipient address syntax")
        return _reject_ev(m, now, service, "invalid_address", syn["ip"], text.split()[1], text)
    big = TOO_BIG_RE.match(msg)
    if big:   # zu groß erst nach DATA/BDAT: Login steht in der client=-Zeile derselben Queue-ID
        return {"type": "too_big", "ts": parse_ts(m, now), "qid": big["qid"], "service": service,
                "client": big["ip"] or ""}
    d = DISCONNECT_RE.match(msg) if service == "submission" else None
    if d and " starttls=" not in d["stats"]:
        failed = [x["cmd"] for x in CMD_STAT_RE.finditer(d["stats"])
                  if x["cmd"] in POST_TLS_CMDS and int(x["ok"]) < int(x["total"])]
        if failed:
            return _reject_ev(m, now, service, "tls_required", d["ip"], "5.7.0",
                              "530 5.7.0 Must issue a STARTTLS command first (Verbindung:"
                              f"{d['stats']})")
    return None


class Ingest:
    """Schreibt Ereignisse in die Datenbank."""

    def __init__(self, db):
        self.db = db

    def _relay_id(self, ev, relays) -> int:
        for r in relays:
            if r["port"] == ev["relay_port"] and r["host"] == ev["relay_host"]:
                return r["id"]
        for r in relays:
            if r["port"] == ev["relay_port"] and ev["relay_ip"] and \
                    ev["relay_ip"] in (r["last_ip"], r["host"]):
                return r["id"]
        # Postfix protokolliert bei wiederverwendeter Verbindung zum smtp_fallback_relay
        # Host/IP des Fallbacks, aber den Port des ursprünglichen Ziels -> Port ignorieren,
        # wenn Host bzw. IP eindeutig sind.
        for key in ("host", "ip"):
            hits = {r["id"] for r in relays
                    if (r["host"] == ev["relay_host"] if key == "host" else
                        ev["relay_ip"] and ev["relay_ip"] in (r["last_ip"], r["host"]))}
            if len(hits) == 1:
                return hits.pop()
        return 0

    def _count(self, ts, relay_id, sender, rcpt, status, size, client, sasl):
        hour = ts - ts % 3600
        self.db.x(
            "INSERT INTO agg_hour(hour,relay_id,sender_domain,rcpt_domain,status,count,bytes) "
            "VALUES(?,?,?,?,?,1,?) ON CONFLICT DO UPDATE SET count=count+1, bytes=bytes+excluded.bytes",
            (hour, relay_id, sender, rcpt, status, size))
        self.db.x(
            "INSERT INTO agg_client(hour,client,sasl_user,status,count) VALUES(?,?,?,?,1) "
            "ON CONFLICT DO UPDATE SET count=count+1", (hour, client, sasl, status))

    def _count_addr(self, ts, kind, domain, address, relay_id, status, n=1):
        if address:     # leer: Bounce, oder die Adresse stand nicht im Log
            self.db.x(
                "INSERT INTO agg_addr(hour,kind,domain,address,relay_id,status,count) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT DO UPDATE SET count=count+excluded.count",
                (ts - ts % 3600, kind, domain, address, relay_id, status, n))

    def _delivery(self, ts, qid, rcpt, rid, status, dsn, delay, detail, sender=None, sender_addr="", rcpt_addr=""):
        meta = self.db.one("SELECT * FROM queue_meta WHERE qid=?", (qid,))
        sender = sender or (meta["sender_domain"] if meta else "") or "(unbekannt)"
        client = meta["client"] if meta else ""
        sasl = meta["sasl_user"] if meta else ""
        size = meta["size"] if meta and status == "sent" else 0
        # Bytes einmal je Mail zählen, nicht je Empfänger
        counted = 0
        if size and not meta["counted"]:
            counted = size
            self.db.x("UPDATE queue_meta SET counted=1 WHERE qid=?", (qid,))
        self.db.x(
            "INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,"
            "delay,size,client,sasl_user,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, qid, sender, rcpt, rid, status, dsn, delay, size, client, sasl, detail))
        self._count(ts, rid, sender, rcpt, status, counted, client, sasl)
        self._count_addr(ts, "sender", sender, sender_addr or (meta["sender"] if meta else ""), rid, status)
        self._count_addr(ts, "rcpt", rcpt, rcpt_addr, rid, status)
        if status == "sent":
            from .agents import remember
            remember(self.db, rid, detail, ts, qid, sender, sender_addr or (meta["sender"] if meta else ""), client, sasl)

    def _tried_login(self, name) -> str:
        """Versuchter Login: angelegte SMTP-Benutzer im Klartext. Ein unbekannter Name in Form einer
        Adresse kann das Postfach irgendeines Dritten sein (Rateversuche): nur die Domain."""
        if "@" not in name or self.db.one("SELECT 1 FROM smtp_users WHERE username=?", (name.lower(),)):
            return name
        d = _reject_domain(name)
        return "…" if d == "(unbekannt)" else f"…@{d}"

    def _reject(self, ev):
        hour = ev["ts"] - ev["ts"] % 3600
        client = ev["client"]
        if client in ("", "unknown"):       # Postfix: "unknown[unknown]", wenn die Verbindung schon weg war
            client = UNKNOWN_CLIENT
        if not self.db.one("SELECT 1 FROM agg_client WHERE hour=? AND client=? AND sasl_user='' "
                           "AND status='rejected'", (hour, client)) and \
                self.db.one("SELECT COUNT(DISTINCT client) c FROM agg_reject WHERE hour=?",
                            (hour,))["c"] >= REJECT_CLIENTS_PER_HOUR:
            client = OTHER_CLIENTS
        reason = ev["reason"] if ev["reason"] in REASONS else "other"
        service = ev["service"] if ev["service"] in SERVICES else ""
        # Detailzeilen je Client und Stunde begrenzen; gezählt wird jede Ablehnung (agg_reject)
        seen = self.db.one("SELECT COUNT(*) c FROM deliveries WHERE status='rejected' "
                           "AND client=? AND ts>=? AND ts<?", (client, hour, hour + 3600))["c"]
        if seen < REJECT_ROWS_PER_HOUR:
            self.db.x(
                "INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,dsn,delay,size,"
                "client,sasl_user,detail,reason,service) VALUES(?,'',?,?,0,'rejected',?,0,0,?,?,?,?,?)",
                (ev["ts"], ev["sender_domain"], ev["rcpt_domain"], ev["dsn"], client,
                 self._tried_login(ev["sasl_user"]), ev["detail"], reason, service))
        # genaue Zahlen: je Stunde, Grund, Dienst und Client-IP (keine vom Client gewählten Domains)
        self.db.x("INSERT INTO agg_reject(hour,reason,service,client,count) VALUES(?,?,?,?,1) "
                  "ON CONFLICT DO UPDATE SET count=count+1", (hour, reason, service, client))
        self._count(ev["ts"], 0, REJECTED, REJECTED, "rejected", 0, client, "")

    def process(self, lines, now=None, pos=None):
        """Wertet Zeilen aus; `pos` (Log-Position danach) wird in derselben Transaktion
        gespeichert, damit nach einem Absturz nichts doppelt oder gar nicht gezählt wird."""
        events = [e for e in (parse_line(l, now) for l in lines) if e]
        if not events:
            if pos is not None:
                self.db.set("log_pos", pos)
            return 0
        n, boxed, exempt = 0, None, None
        with self.db.tx():
            relays = self.db.q("SELECT id, host, port, last_ip FROM relays")
            for ev in events:
                t = ev["type"]
                if t == "client":
                    self.db.x("INSERT INTO queue_meta(qid,ts,client,sasl_user) VALUES(?,?,?,?) "
                              "ON CONFLICT(qid) DO UPDATE SET client=excluded.client, "
                              "sasl_user=excluded.sasl_user",
                              (ev["qid"], int(now or time.time()), ev["client"], ev["sasl_user"]))
                elif t == "from":
                    # beim ersten Mal (Wiederholungen aus der Warteschlange loggt qmgr genauso) für die Spam-Bremse
                    old = self.db.one("SELECT client, sasl_user, sender_domain FROM queue_meta WHERE qid=?", (ev["qid"],))
                    if not old or not old["sender_domain"]:
                        if boxed is None:
                            boxed = guard.domain_matcher(self.db.get("networkbox_domains").split())
                            exempt = guard.exceptions(self.db.get("guard_ignore").split())
                        guard.count(self.db, boxed, ev["ts"], ev["nrcpt"], ev["sender"], ev["sender_domain"],
                                    old["client"] if old else "", old["sasl_user"] if old else "", exempt)
                    self.db.x("INSERT INTO queue_meta(qid,ts,sender_domain,sender,size) VALUES(?,?,?,?,?) "
                              "ON CONFLICT(qid) DO UPDATE SET sender_domain=excluded.sender_domain, "
                              "sender=excluded.sender, size=excluded.size",
                              (ev["qid"], int(now or time.time()), ev["sender_domain"], ev["sender"],
                               ev["size"]))
                elif t == "dkim":
                    # wer einliefert, wählt d= und s=: Tabelle begrenzen
                    if not self.db.x("UPDATE dkim_seen SET ts=?, count=count+1 WHERE domain=? AND selector=?",
                                     (ev["ts"], ev["domain"], ev["selector"])).rowcount:
                        self.db.x("INSERT INTO dkim_seen(domain,selector,ts,count) SELECT ?,?,?,1 "
                                  "WHERE (SELECT COUNT(*) FROM dkim_seen)<5000", (ev["domain"], ev["selector"], ev["ts"]))
                elif t == "removed":
                    self.db.x("DELETE FROM queue_meta WHERE qid=?", (ev["qid"],))
                elif t == "delivery":
                    self._delivery(ev["ts"], ev["qid"], ev["rcpt_domain"], self._relay_id(ev, relays),
                                   ev["status"], ev["dsn"], ev["delay"], ev["detail"], rcpt_addr=ev["rcpt"])
                    n += 1
                elif t == "expired":
                    self._delivery(ev["ts"], ev["qid"], "(unbekannt)", 0, "bounced", "", 0,
                                   "Zustellfrist abgelaufen, an den Absender zurückgeschickt",
                                   ev["sender_domain"], sender_addr=ev["sender"])
                    n += 1
                elif t == "reject":
                    self._reject(ev)
                    n += 1
                elif t == "too_big":
                    meta = self.db.one("SELECT client, sasl_user, sender_domain FROM queue_meta WHERE qid=?",
                                       (ev["qid"],))
                    self.db.x("DELETE FROM queue_meta WHERE qid=?", (ev["qid"],))   # Mail verworfen
                    self._reject({"ts": ev["ts"], "client": (meta["client"] if meta else "") or ev["client"],
                                  "dsn": "5.3.4", "sender_domain": meta["sender_domain"] if meta else "",
                                  "rcpt_domain": "", "detail": "552 5.3.4 Error: message file too big",
                                  "reason": "too_large", "service": ev["service"],
                                  "sasl_user": meta["sasl_user"] if meta else ""})
                    n += 1
            if pos is not None:
                self.db.set("log_pos", pos)
        return n


def backfill_addresses(db, path, stop=None):
    """Einmalig nach dem Update: Adressen (agg_addr) aus dem noch vorhandenen Postfix-Log nachtragen, bis
    zu der Stelle, die schon ausgewertet ist; alles danach zählt Ingest. Muss vor dem Tailer laufen."""
    if db.get("addr_backfill"):
        return
    inode, _, off = db.get("log_pos", "").partition(":")
    sources = [(p, None) for p in sorted(glob.glob(glob.escape(path) + ".*"))]
    try:
        if inode == str(os.stat(path).st_ino):
            sources.append((path, int(off)))
    except FileNotFoundError:
        pass
    if not db.one("SELECT 1 FROM agg_hour LIMIT 1"):    # neue Installation: nichts nachzutragen
        sources = []
    ingest = Ingest(db)
    relays = db.q("SELECT id, host, port, last_ip FROM relays")
    oldest = time.time() - max(1, db.get_int("retention_days", 90)) * 86400
    senders, counts = {}, Counter()
    for p, limit in sources:
        try:
            now = os.path.getmtime(p) + 60      # Zeilen ohne Jahr: am Alter der Datei ausrichten
            with (gzip.open if p.endswith(".gz") else open)(p, "rb") as f:
                read = 0
                for raw in f:
                    read += len(raw)
                    if limit is not None and read > limit:
                        break
                    if stop is not None and stop.is_set():
                        return                  # beim nächsten Start von vorn
                    if b"=<" not in raw and b": removed" not in raw:
                        continue
                    ev = parse_line(raw.decode("utf-8", "replace"), now)
                    if not ev:
                        continue
                    if ev["type"] == "from":
                        senders[ev["qid"]] = (ev["sender_domain"], ev["sender"])
                    elif ev["type"] == "removed":
                        senders.pop(ev["qid"], None)
                    elif ev["type"] in ("delivery", "expired"):
                        hour = ev["ts"] - ev["ts"] % 3600
                        if hour < oldest:
                            continue
                        if ev["type"] == "expired":
                            counts[hour, "sender", ev["sender_domain"], ev["sender"], 0, "bounced"] += 1
                            continue
                        rid = ingest._relay_id(ev, relays)
                        dom, addr = senders.get(ev["qid"], ("", ""))
                        counts[hour, "sender", dom, addr, rid, ev["status"]] += 1
                        counts[hour, "rcpt", ev["rcpt_domain"], ev["rcpt"], rid, ev["status"]] += 1
        except (OSError, EOFError, ValueError) as e:
            log.warning("Adressen aus %s nicht vollständig nachgetragen: %s", p, e)
    with db.tx():
        for (hour, *key), n in counts.items():
            ingest._count_addr(hour, *key, n)
        db.set("addr_backfill", "1")
    if counts:
        log.info("Adress-Statistik aus dem vorhandenen Postfix-Log nachgetragen")


def backfill_rejections(db):
    """Bei jedem Öffnen der Datenbank: Ablehnungen aus älteren Versionen nachtragen (ohne Grund bzw.
    nicht in agg_reject). Verglichen wird mit agg_client – dort ist die Zahl je Stunde und Client
    immer genau –, nachgetragen nur der Fehlbetrag: ein zweiter Aufruf, ein Absturz dazwischen oder
    ein zwischenzeitliches Zurück auf eine ältere Version zählt nichts doppelt. Verteilt wird nach
    den Detailzeilen, der Rest (über der Begrenzung je Stunde) geht an den häufigsten Grund, ohne
    Detailzeilen an "other"."""
    with db.tx():
        for r in db.q("SELECT id, detail FROM deliveries WHERE status='rejected' AND reason=''"):
            reason = classify(r["detail"])
            db.x("UPDATE deliveries SET reason=?, service=? WHERE id=?",
                 (reason, REASON_SERVICE.get(reason, ""), r["id"]))
        have = {}
        for r in db.q("SELECT hour, client, reason, service, count FROM agg_reject"):
            have.setdefault((r["hour"], r["client"]), {})[(r["reason"], r["service"])] = r["count"]
        for a in db.q("SELECT hour, client, SUM(count) c FROM agg_client WHERE status='rejected' "
                      "GROUP BY hour, client"):
            counted = have.get((a["hour"], a["client"]), {})
            missing = a["c"] - sum(counted.values())
            if missing <= 0:
                continue
            parts = [((x["reason"], x["service"]), x["n"]) for x in db.q(
                "SELECT reason, service, COUNT(*) n FROM deliveries WHERE status='rejected' AND client=? "
                "AND ts>=? AND ts<? GROUP BY reason, service ORDER BY n DESC, reason",
                (a["client"], a["hour"], a["hour"] + 3600))] or [(("other", ""), 0)]
            add = {}
            for key, n in parts:
                add[key] = min(missing, max(0, n - counted.get(key, 0)))
                missing -= add[key]
            add[parts[0][0]] += missing
            for (reason, service), n in add.items():
                if n:
                    db.x("INSERT INTO agg_reject(hour,reason,service,client,count) VALUES(?,?,?,?,?) "
                         "ON CONFLICT DO UPDATE SET count=count+excluded.count",
                         (a["hour"], reason, service, a["client"], n))


class Tailer:
    """Liest das Postfix-Log fortlaufend; merkt sich die Position über Neustarts."""

    def __init__(self, path, db, stop_event, rotate_grace=2.0):
        self.path, self.db, self.stop = path, db, stop_event
        self.ingest = Ingest(db)
        self.rotate_grace = rotate_grace  # postlogd schreibt nach dem Umbenennen kurz weiter
        self.failed_at = None             # (inode, offset) des zuletzt gescheiterten Blocks

    def _read(self, f, inode) -> bool:
        """Liest einen Block vollständiger Zeilen und wertet ihn aus. -> True, wenn gelesen."""
        start = f.tell()
        lines = f.readlines(1_000_000)
        if lines and not lines[-1].endswith(b"\n"):  # halbe Zeile: später nochmal
            f.seek(f.tell() - len(lines[-1]))
            lines.pop()
        if not lines:
            return False
        text = [l.decode("utf-8", "replace") for l in lines]
        pos = f"{inode}:{f.tell()}"
        try:
            self.ingest.process(text, pos=pos)
        except Exception:
            if self.failed_at != (inode, start):
                # einmal wiederholen (z. B. Datenbank kurz gesperrt)
                log.exception("Log-Auswertung fehlgeschlagen – wird wiederholt")
                self.failed_at = (inode, start)
                f.seek(start)
                raise _Retry()
            # zweiter Fehlschlag am selben Block: zeilenweise, fehlerhafte Zeilen überspringen
            log.exception("Log-Auswertung erneut fehlgeschlagen – werte zeilenweise aus")
            skipped = 0
            for line in text:
                try:
                    self.ingest.process([line])
                except Exception:
                    skipped += 1
            log.error("%d Logzeile(n) übersprungen", skipped)
            self.db.set("log_pos", pos)
        self.failed_at = None
        return True

    def run(self):
        try:
            backfill_addresses(self.db, self.path, self.stop)
        except Exception:
            log.exception("Adressen konnten nicht nachgetragen werden")
        f, inode = None, None
        while not self.stop.is_set():
            try:
                if f is None:
                    try:
                        f = open(self.path, "rb")
                    except FileNotFoundError:
                        self.stop.wait(2)
                        continue
                    inode = os.fstat(f.fileno()).st_ino
                    saved = self.db.get("log_pos", "")
                    if saved:
                        s_inode, _, s_off = saved.partition(":")
                        if s_inode == str(inode) and int(s_off) <= os.fstat(f.fileno()).st_size:
                            f.seek(int(s_off))
                if self._read(f, inode):
                    continue
                try:
                    rotated = os.stat(self.path).st_ino != inode
                except FileNotFoundError:
                    rotated = True
                if rotated:
                    # Rest der alten Datei noch auswerten, dann zur neuen wechseln
                    self.stop.wait(self.rotate_grace)
                    while self._read(f, inode):
                        pass
                    f.close()
                    f = None
                    self.db.set("log_pos", "")
                    continue
                self.stop.wait(1)
            except _Retry:
                self.stop.wait(2)
            except Exception:
                log.exception("Log-Auswertung fehlgeschlagen")
                self.stop.wait(5)


class _Retry(Exception):
    pass
