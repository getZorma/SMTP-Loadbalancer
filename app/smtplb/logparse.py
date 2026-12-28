"""Postfix-Log auswerten: Zustellungen pro Relay, Absender-/Empfängerdomain, Client."""
import logging
import os
import re
import time

log = logging.getLogger("smtplb.log")

LINE_RE = re.compile(
    r"^(?:(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d+) (?P<time>\d\d:\d\d:\d\d)|(?P<iso>\d{4}-\d\d-\d\dT\S+))"
    r" \S+ postfix(?:/[\w-]+)*/(?P<prog>[\w-]+)\[\d+\]: (?P<msg>.*)$")
QID = r"(?P<qid>[0-9A-Za-z]{6,})"
CLIENT_RE = re.compile(rf"^{QID}: client=(?P<host>[^\[]*)\[(?P<ip>[^\]]+)\]"
                       r"(?:.*?sasl_username=(?P<sasl>[^,\s]+))?")
FROM_RE = re.compile(rf"^{QID}: from=<(?P<from>[^>]*)>, size=(?P<size>\d+), nrcpt=")
EXPIRED_RE = re.compile(rf"^{QID}: from=<(?P<from>[^>]*)>, status=expired, returned to sender")
TO_RE = re.compile(rf"^{QID}: to=<(?P<to>[^>]*)>,(?: orig_to=<[^>]*>,)? relay=(?P<relay>[^,]+),"
                   r".*? delay=(?P<delay>[\d.]+),.*? dsn=(?P<dsn>[\d.]+), status=(?P<status>\w+)"
                   r"(?: \((?P<detail>.*)\))?$")
REMOVED_RE = re.compile(rf"^{QID}: removed$")
REJECT_RE = re.compile(r"^NOQUEUE: reject: \w+ from (?P<host>[^\[]*)\[(?P<ip>[^\]]+)\]: "
                       r"(?P<code>\d{3}) (?P<dsn>[\d.]+) (?P<detail>.*?);"
                       r"(?: from=<(?P<from>[^>]*)>)?(?: to=<(?P<to>[^>]*)>)?")
RELAY_RE = re.compile(r"^(?P<host>[^\[]+)\[(?P<ip>[^\]]+)\]:(?P<port>\d+)$")
MONTHS = {m: i + 1 for i, m in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
STATUS_MAP = {"sent": "sent", "deferred": "deferred", "bounced": "bounced", "expired": "bounced"}
REJECTED = "(abgelehnt)"       # Statistik-Schlüssel für Ablehnungen (Domains wählt der Client)
REJECT_ROWS_PER_HOUR = 20      # Detailzeilen je Client-IP und Stunde
# Adressen in SMTP-Antworten: nur die Domain bleibt (die Datenbank enthält keine Postfächer)
_ANGLE_ADDR = re.compile(r"<(?:\"[^\"]*\"|[^<>\s\"]*)@([^<>@\s]+)>")
_BARE_ADDR = re.compile(r"(?:\"[^\"]*\"|[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+)@(\[[^\]\s]*\]|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)")


def mask_addresses(text: str) -> str:
    """'<max.muster@example.com>' und 'max.muster@example.com' -> '…@example.com'"""
    if not text or "@" not in text:
        return text
    return _BARE_ADDR.sub(r"…@\1", _ANGLE_ADDR.sub(r"…@\1", text))


def domain_of(addr: str) -> str:
    if not addr:
        return "(bounce)"
    d = addr.rpartition("@")[2].lower().strip(".")
    return d[:255] or "(unbekannt)"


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
        r = REJECT_RE.match(msg)
        if r:
            return {"type": "reject", "ts": parse_ts(m, now), "client": r["ip"], "dsn": r["dsn"],
                    "sender_domain": domain_of(r["from"]) if r["from"] is not None else "(unbekannt)",
                    "rcpt_domain": domain_of(r["to"]) if r["to"] else "(unbekannt)",
                    "detail": mask_addresses(f"{r['code']} {r['detail']}")[:300]}
        return None
    if prog == "qmgr":
        f = FROM_RE.match(msg)
        if f:
            return {"type": "from", "qid": f["qid"], "sender_domain": domain_of(f["from"]),
                    "size": int(f["size"])}
        x = EXPIRED_RE.match(msg)
        if x:  # Zustellfrist abgelaufen: eine Zeile je Mail, keine to=-Zeilen mehr
            return {"type": "expired", "ts": parse_ts(m, now), "qid": x["qid"],
                    "sender_domain": domain_of(x["from"])}
    if prog in ("qmgr", "postsuper"):
        r = REMOVED_RE.match(msg)
        if r:
            return {"type": "removed", "qid": r["qid"]}
        return None
    t = TO_RE.match(msg)
    if t and t["status"] in STATUS_MAP:
        ev = {"type": "delivery", "ts": parse_ts(m, now), "qid": t["qid"],
              "rcpt_domain": domain_of(t["to"]), "status": STATUS_MAP[t["status"]],
              "dsn": t["dsn"], "delay": float(t["delay"]),
              "detail": mask_addresses(t["detail"] or "")[:300],
              "relay_host": "", "relay_ip": "", "relay_port": 0}
        rm = RELAY_RE.match(t["relay"])
        if rm:
            ev.update(relay_host=rm["host"].lower(), relay_ip=rm["ip"], relay_port=int(rm["port"]))
        return ev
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

    def _delivery(self, ts, qid, rcpt, rid, status, dsn, delay, detail, sender=None):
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

    def process(self, lines, now=None, pos=None):
        """Wertet Zeilen aus; `pos` (Log-Position danach) wird in derselben Transaktion
        gespeichert, damit nach einem Absturz nichts doppelt oder gar nicht gezählt wird."""
        events = [e for e in (parse_line(l, now) for l in lines) if e]
        if not events:
            if pos is not None:
                self.db.set("log_pos", pos)
            return 0
        n = 0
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
                    self.db.x("INSERT INTO queue_meta(qid,ts,sender_domain,size) VALUES(?,?,?,?) "
                              "ON CONFLICT(qid) DO UPDATE SET sender_domain=excluded.sender_domain, "
                              "size=excluded.size",
                              (ev["qid"], int(now or time.time()), ev["sender_domain"], ev["size"]))
                elif t == "removed":
                    self.db.x("DELETE FROM queue_meta WHERE qid=?", (ev["qid"],))
                elif t == "delivery":
                    self._delivery(ev["ts"], ev["qid"], ev["rcpt_domain"], self._relay_id(ev, relays),
                                   ev["status"], ev["dsn"], ev["delay"], ev["detail"])
                    n += 1
                elif t == "expired":
                    self._delivery(ev["ts"], ev["qid"], "(unbekannt)", 0, "bounced", "", 0,
                                   "Zustellfrist abgelaufen, an den Absender zurückgeschickt",
                                   ev["sender_domain"])
                    n += 1
                elif t == "reject":
                    hour = ev["ts"] - ev["ts"] % 3600
                    # Detailzeilen je Client begrenzen; gezählt wird trotzdem jede Ablehnung
                    seen = self.db.one("SELECT COUNT(*) c FROM deliveries WHERE status='rejected' "
                                       "AND client=? AND ts>=? AND ts<?",
                                       (ev["client"], hour, hour + 3600))["c"]
                    if seen < REJECT_ROWS_PER_HOUR:
                        self.db.x(
                            "INSERT INTO deliveries(ts,qid,sender_domain,rcpt_domain,relay_id,status,"
                            "dsn,delay,size,client,sasl_user,detail) "
                            "VALUES(?,'',?,?,0,'rejected',?,0,0,?,'',?)",
                            (ev["ts"], ev["sender_domain"], ev["rcpt_domain"], ev["dsn"], ev["client"],
                             ev["detail"]))
                    self._count(ev["ts"], 0, REJECTED, REJECTED, "rejected", 0, ev["client"], "")
                    n += 1
            if pos is not None:
                self.db.set("log_pos", pos)
        return n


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
