#!/usr/bin/env python3
"""smtplb-agent: meldet dem Loadbalancer Warteschlange und Zustellergebnisse dieses Relays.

Nur Python-Standardbibliothek (ab 3.7). Verbindungen gehen ausschließlich von hier zum Loadbalancer
(HTTPS); der Agent öffnet keinen Port, nimmt keine Befehle entgegen und verändert an Postfix nichts.
Von Empfängern wird nur die Domain übertragen, Absender und Betreff gar nicht."""
import argparse
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

VERSION = "1"
STATE_DIR = os.environ.get("STATE_DIR", "/var/lib/smtplb-agent")
CONFIG = os.path.join(STATE_DIR, "config.json")
STATE = os.path.join(STATE_DIR, "state.json")
INTERVAL = 15               # Sekunden zwischen zwei Meldungen
QUEUE_EVERY = 60
MAX_EVENTS = 300            # je Meldung
MAX_BYTES = 48000           # der Loadbalancer nimmt höchstens 64 KiB an
MAX_READ = 4 * 1024 * 1024  # Log je Durchlauf
MAX_BACKLOG = 6 * 3600      # ältere Zeilen nach langem Stillstand überspringen
LOGS = ("/var/log/mail.log", "/var/log/maillog")

QID = r"(?P<qid>[0-9A-Za-z]{6,})"
LINE = re.compile(r"^(?:(?P<iso>\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:?\d\d)?)|(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d+)\s"
                  r"(?P<time>\d\d:\d\d:\d\d))\s+\S+\s+(?P<prog>[\w./-]+)\[\d+\]:\s(?P<msg>.*)$")
TO = re.compile(r"^" + QID + r": to=<(?P<to>[^>]*)>,(?: orig_to=<[^>]*>,)? relay=(?P<relay>[^,]+),.*? delay=(?P<delay>[\d.]+),"
                r".*? dsn=(?P<dsn>[\d.]+), status=(?P<status>sent|deferred|bounced|expired)(?: \((?P<text>.*)\))?$")
EXPIRED = re.compile(r"^" + QID + r": from=<[^>]*>, status=expired, returned to sender")
QUEUED = re.compile(r"queued as ([0-9A-Za-z]{6,})")
ADDR = re.compile(r"(?:\"[^\"]*\"|[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+)@(\[[^\]\s]*\]|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)")
MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, data):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def domain(addr):
    return (addr.rpartition("@")[2].lower().strip(".") if "@" in addr else "")[:255]


def when(m, now):
    if m.group("iso"):
        iso = m.group("iso").replace("Z", "+00:00")
        iso = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", iso)
        iso = re.sub(r"\.(\d+)", lambda x: "." + x.group(1)[:6].ljust(6, "0"), iso)
        try:
            return int(datetime.fromisoformat(iso).timestamp())
        except ValueError:
            return int(now)
    h, mi, s = (int(x) for x in m.group("time").split(":"))
    year = time.localtime(now).tm_year
    ts = time.mktime((year, MONTHS.get(m.group("mon"), 1), int(m.group("day")), h, mi, s, 0, 0, -1))
    if ts > now + 86400:        # Dezember-Zeile im Januar gelesen
        ts = time.mktime((year - 1, MONTHS.get(m.group("mon"), 1), int(m.group("day")), h, mi, s, 0, 0, -1))
    return int(ts)


def parse(line, now=None):
    """Eine Logzeile -> Ereignis oder None"""
    if " status=" not in line:
        return None
    m = LINE.match(line.rstrip("\n"))
    if not m or "postfix" not in m.group("prog"):
        return None
    ts, msg = when(m, now or time.time()), m.group("msg")
    x = EXPIRED.match(msg)
    if x:
        return {"t": ts, "q": x.group("qid"), "s": "expired", "d": "", "m": "", "c": "", "r": "Zustellfrist abgelaufen", "y": 0}
    t = TO.match(msg)
    prog = m.group("prog").rsplit("/", 1)[-1]
    if not t or prog in ("local", "virtual", "pipe", "discard"):
        return None
    text, host = t.group("text") or "", t.group("relay").split("[")[0].lower()
    if host in ("127.0.0.1", "localhost", "localhost.localdomain") or host.startswith("/"):
        # Inhaltsfilter (Amavis, Rspamd-Proxy …): die Mail kommt unter neuer Queue-ID zurück
        n = QUEUED.search(text)
        return {"t": ts, "q": t.group("qid"), "s": "link", "n": n.group(1)} if n and t.group("status") == "sent" else None
    return {"t": ts, "q": t.group("qid"), "s": t.group("status"), "d": domain(t.group("to")),
            "m": "" if host == "none" else host[:255], "c": t.group("dsn"),
            "r": ADDR.sub(r"...@\1", text)[:300], "y": round(float(t.group("delay")), 1)}


class LogFile:
    """Liest neue Zeilen; Position = {inode, off}. Übersteht logrotate (auch mit copytruncate)."""

    def __init__(self, path):
        self.path = path

    def read(self, pos):
        """-> (Zeilen, neue Position)"""
        try:
            st = os.stat(self.path)
        except OSError:
            return [], pos
        if not pos:
            return [], {"inode": st.st_ino, "off": st.st_size}      # beim ersten Start nur Neues
        path, off = self.path, pos.get("off", 0)
        rotated = pos.get("inode") != st.st_ino
        if rotated:                     # Rest der alten Datei zuerst
            path = self._old(pos.get("inode"))
            if path is None:
                return self.read({"inode": st.st_ino, "off": 0})
        elif st.st_size < off:
            off = 0                     # abgeschnitten
        with open(path, "rb") as f:
            f.seek(off)
            data = f.read(MAX_READ)
        end = data.rfind(b"\n") + 1
        if rotated and not end:
            return self.read({"inode": st.st_ino, "off": 0})
        lines = data[:end].decode("utf-8", "replace").splitlines()
        return lines, {"inode": pos.get("inode"), "off": off + end}

    def _old(self, inode):
        d, base = os.path.split(self.path)
        try:
            for n in os.listdir(d):
                p = os.path.join(d, n)
                if n.startswith(base) and n != base and not n.endswith((".gz", ".xz", ".bz2", ".zst")) \
                        and os.stat(p).st_ino == inode:
                    return p
        except OSError:
            pass
        return None


class Journal:
    """systemd-Journal, wenn es keine Logdatei gibt; Position = {cursor}."""

    def read(self, pos):
        cmd = ["journalctl", "-o", "json", "--no-pager", "-q", "-t", "postfix/smtp", "-t", "postfix/qmgr",
               "-t", "postfix/error", "-t", "postfix/lmtp", "-t", "postfix/relay/smtp"]
        cmd += ["--after-cursor", pos["cursor"]] if pos.get("cursor") else ["-n", "1"]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
        lines, cur = [], pos.get("cursor")
        for raw in r.stdout.splitlines()[:20000]:
            try:
                j = json.loads(raw)
                ts = datetime.fromtimestamp(int(j["__REALTIME_TIMESTAMP"]) / 1e6).astimezone().isoformat()
                msg = j["MESSAGE"]
                cur = j["__CURSOR"]
            except (ValueError, KeyError):
                continue
            if isinstance(msg, str):
                lines.append("%s host %s[1]: %s" % (ts, j.get("SYSLOG_IDENTIFIER", "postfix/smtp"), msg))
        return (lines if pos.get("cursor") else []), {"cursor": cur} if cur else pos


def find_log(cfg):
    if cfg.get("log"):
        return LogFile(cfg["log"])
    try:
        p = subprocess.run(["postconf", "-h", "maillog_file"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=10).stdout.decode().strip()
    except (OSError, subprocess.SubprocessError):
        p = ""
    for path in ([p] if p.startswith("/") and not p.startswith("/dev/") else []) + list(LOGS):
        if os.path.exists(path):
            return LogFile(path)
    return Journal()


def queue():
    """Lokale Warteschlange (postqueue -j) -> Zusammenfassung oder {'error': …}"""
    try:
        p = subprocess.Popen(["postqueue", "-j"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as e:
        return {"error": str(e)[:200]}
    timer = signal.alarm(45)        # eine riesige Warteschlange darf den Agenten nicht aufhalten
    counts, domains, reasons, oldest, size = {}, {}, {}, None, 0
    try:
        for raw in p.stdout:
            try:
                m = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            counts[m.get("queue_name", "?")] = counts.get(m.get("queue_name", "?"), 0) + 1
            size += m.get("message_size") or 0
            at = m.get("arrival_time")
            if at and (oldest is None or at < oldest):
                oldest = at
            for r in m.get("recipients", []):
                d = domain(r.get("address") or "")
                if d in domains or len(domains) < 5000:
                    domains[d] = domains.get(d, 0) + 1
                why = ADDR.sub(r"...@\1", r.get("delay_reason") or "")[:160]
                if why and (why in reasons or len(reasons) < 2000):
                    reasons[why] = reasons.get(why, 0) + 1
        if p.wait() != 0:
            return {"error": "postqueue: Exit %s" % p.returncode}
    except TimeoutError:
        p.kill()
        p.wait()
        return {"error": "postqueue: Zeitüberschreitung"}
    finally:
        signal.alarm(timer)

    def top(x, n):
        return sorted(x.items(), key=lambda kv: -kv[1])[:n]
    return {"count": sum(counts.values()), "queues": counts, "oldest": oldest, "size": size,
            "domains": top(domains, 5), "reasons": top(reasons, 5)}


def _alarm(signum, frame):
    raise TimeoutError()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None                 # der Schlüssel geht nie an eine andere Adresse


def post(url, path, body, token=None):
    req = urllib.request.Request(url.rstrip("/") + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "smtplb-agent/" + VERSION})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.build_opener(NoRedirect).open(req, timeout=30) as r:
        return json.loads(r.read().decode())


def http_error(e):
    """-> (Text, kam die Antwort vom Loadbalancer selbst und nicht von einem Proxy davor?)"""
    try:
        return "%s: %s" % (e.code, json.loads(e.read().decode())["detail"]), True
    except Exception:
        return "HTTP %s" % e.code, False


def pair(url, code):
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    try:
        r = post(url, "/api/agent/pair", {"code": code, "host": socket.gethostname()})
    except urllib.error.HTTPError as e:
        raise SystemExit("Anmeldung am Loadbalancer fehlgeschlagen (%s)" % http_error(e)[0])
    except (OSError, ValueError) as e:
        raise SystemExit("Loadbalancer %s nicht erreichbar: %s" % (url, e))
    old = load(CONFIG, {})
    old.update(url=url, token=r["token"])
    save(CONFIG, old)
    print("Verbunden als %s" % r["relay"])


def run():
    cfg = load(CONFIG, {})
    if not cfg.get("token"):
        raise SystemExit("Nicht eingerichtet: Installationsbefehl aus dem Dashboard ausführen")
    signal.signal(signal.SIGALRM, _alarm)
    src = find_log(cfg)
    log("smtplb-agent %s, Log: %s" % (VERSION, getattr(src, "path", "journal")))
    state = load(STATE, {})
    pos, batch, done = state.get("pos") or {}, int(state.get("batch", 0)), int(state.get("done", 0))
    pending, after, q, q_at, wait = [], pos, None, 0.0, INTERVAL
    while True:
        if not pending:
            try:
                lines, after = src.read(pos)
            except (OSError, subprocess.SubprocessError) as e:
                lines, after = [], pos
                log("Log nicht lesbar:", e)
            old = time.time() - MAX_BACKLOG
            # done: nach einem Neustart mitten im Paket schon gemeldete Ereignisse
            pending = [e for e in map(parse, lines) if e][done:]
            total = len(pending)
            pending = [e for e in pending if e["t"] >= old]
            if total > len(pending):
                log("%d Ereignisse älter als %d Stunden übersprungen" % (total - len(pending), MAX_BACKLOG // 3600))
        if time.monotonic() - q_at >= QUEUE_EVERY or q is None:
            q, q_at = queue(), time.monotonic()
        send = take(pending)
        try:
            # batch: eine nach einem Abbruch wiederholte Meldung zählt der Loadbalancer nicht doppelt
            post(cfg["url"], "/api/agent/report", {"version": VERSION, "batch": batch + 1, "events": send, "queue": q},
                 cfg["token"])
        except urllib.error.HTTPError as e:
            why, ours = http_error(e)
            if e.code == 401 and ours:
                raise SystemExit("Schlüssel nicht mehr gültig – Agent im Dashboard neu einrichten")
            if e.code in (400, 413, 422) and ours and send:      # nie an einer Meldung hängen bleiben
                log("Meldung abgelehnt (%s), %d Ereignisse übersprungen" % (why, len(send)))
            else:
                wait = min(300, wait * 2)
                log("Meldung fehlgeschlagen (%s), neuer Versuch in %d s" % (why, wait))
                time.sleep(wait)
                continue
        except (OSError, ValueError) as e:
            wait = min(300, wait * 2)
            log("Loadbalancer nicht erreichbar (%s), neuer Versuch in %d s" % (e, wait))
            time.sleep(wait)
            continue
        batch, wait = batch + 1, INTERVAL
        pending = pending[len(send):]
        if not pending:
            moved, pos, done = pos != after, after, 0
        else:
            moved, done = False, done + len(send)
        # Position erst speichern, wenn alles bis dorthin angekommen ist
        save(STATE, {"pos": pos, "batch": batch, "done": done})
        if not pending and not (moved and len(send) >= 50):
            time.sleep(INTERVAL)


def take(events):
    """So viele Ereignisse, wie in eine Meldung passen"""
    out, size = [], 0
    for e in events[:MAX_EVENTS]:
        size += len(json.dumps(e)) + 2
        if out and size > MAX_BYTES:
            break
        out.append(e)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pair", help="mit dem Einrichtungscode verbinden")
    p.add_argument("url")
    p.add_argument("code")
    sub.add_parser("run")
    sub.add_parser("version")
    a = ap.parse_args()
    if a.cmd == "pair":
        pair(a.url, a.code)
    elif a.cmd == "run":
        run()
    else:
        print(VERSION)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
