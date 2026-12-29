"""Alarme per E-Mail und Webhook (Slack, Teams, Telegram, JSON) und der Wochenbericht.

Jeder Alarm geht je Kanal in die Tabelle outbox und wird von dort mit Wiederholungen verschickt. Bei
einem Totalausfall bleibt eine E-Mail in der eigenen Warteschlange liegen; der Webhook kommt trotzdem an."""
import json
import logging
import re
import smtplib
import time
import urllib.error
import urllib.parse
import urllib.request

from . import agents, guard, history, notify
from .core import label

log = logging.getLogger("smtplb.alerts")

POLL = 15
CLEAR_AFTER = 300               # so lange muss ein Problem weg sein, bevor Entwarnung kommt
MAX_AGE = 2 * 86400             # nicht zustellbare Alarme danach verwerfen
WEBHOOKS = ("", "slack", "teams", "telegram", "json")
TELEGRAM_RE = re.compile(r"\d{5,20}:[A-Za-z0-9_-]{20,80}")


def parse_webhook(kind: str, url: str, chat: str):
    """Prüft Adresse bzw. Bot-Token; wirft ValueError."""
    if not kind:
        return
    if kind == "telegram":
        if not TELEGRAM_RE.fullmatch(url):
            raise ValueError("Webhook: Telegram-Bot-Token ungültig (Form 123456789:ABC…)")
        if not re.fullmatch(r"-?\d{1,20}|@\w{3,40}", chat):
            raise ValueError("Webhook: Telegram-Chat-ID ungültig (Zahl oder @kanalname)")
        return
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname or re.search(r"\s", url) or len(url) > 2000 or not url.isascii():
        raise ValueError("Webhook: Adresse ungültig (muss mit https:// beginnen)")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def send_webhook(cfg, kind: str, url: str, chat: str, subject: str, text: str):
    title = f"{cfg.hostname}: {subject}"
    if kind == "telegram":
        url, body = f"https://api.telegram.org/bot{url}/sendMessage", {
            "chat_id": chat, "text": f"{title}\n\n{text}"[:4000], "disable_web_page_preview": True}
    elif kind == "teams":
        body = {"type": "message", "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive", "content": {
                "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4",
                "body": [{"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium", "wrap": True},
                         *({"type": "TextBlock", "text": p, "wrap": True} for p in text.strip().split("\n") if p)]}}]}
    elif kind == "slack":
        esc = f"*{title}*\n{text}".replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        body = {"text": esc[:39000]}
    else:
        body = {"host": cfg.hostname, "subject": subject, "text": text, "time": int(time.time())}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "smtplb"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=10) as r:
            r.read(1000)
    except urllib.error.HTTPError as e:     # ohne die Adresse: sie ist geheim
        raise OSError(f"Antwort {e.code} vom Webhook")
    except urllib.error.URLError as e:
        raise OSError(f"Webhook nicht erreichbar: {e.reason}")


def webhook_of(db):
    kind = db.get("webhook_type")
    return (kind, db.get("webhook_url"), db.get("webhook_chat")) if kind in WEBHOOKS[1:] and db.get("webhook_url") else None


def enqueue(db, subject: str, text: str, email=True, webhook=True):
    now = int(time.time())
    for channel, on in (("email", email and db.get("notify_email")), ("webhook", webhook and webhook_of(db))):
        if on:
            db.x("INSERT INTO outbox(ts,channel,subject,text,next) VALUES(?,?,?,?,?)", (now, channel, subject, text, now))


def flush(cfg, db, now: int | None = None):
    now = int(now or time.time())
    db.x("DELETE FROM outbox WHERE ts<?", (now - MAX_AGE,))
    down = set()
    for m in db.q("SELECT * FROM outbox WHERE next<=? ORDER BY id LIMIT 50", (now,)):
        ch = m["channel"]
        if ch in down:
            continue
        try:
            if ch == "email":
                to = db.get("notify_email")
                if to:
                    notify.send(cfg, to, m["subject"], m["text"])
            else:
                hook = webhook_of(db)
                to = hook and hook[0]
                if hook:
                    send_webhook(cfg, *hook, m["subject"], m["text"])
        except (OSError, smtplib.SMTPException, ValueError) as e:
            down.add(ch)
            wait = min(3600, 30 * 2 ** min(m["tries"] + 1, 10))
            db.x("UPDATE outbox SET tries=tries+1, next=? WHERE id=?", (now + wait, m["id"]))
            log.warning("Alarm über %s nicht verschickt (%s) – neuer Versuch in %d s", ch, e, wait)
            continue
        db.x("DELETE FROM outbox WHERE id=?", (m["id"],))
        if to:
            db.audit("system", "Alarm verschickt", f"{'an ' + to if ch == 'email' else 'Webhook ' + to}: {m['subject']}")


def _top_text(c: dict) -> list[str]:
    rows = [r for r in c["addresses"] if r["flags"]][:3] or c["addresses"][:3]
    names = {"spike": "stark gestiegen", "new": "neu", "bounces": "viele Fehler"}
    return [f"  - {r['name']}: {r['total']} Mails" + (f" ({', '.join(names[f] for f in r['flags'])})" if r["flags"] else "")
            for r in rows]


def conditions(cfg, db, queue_count, now: int, active: dict) -> dict:
    """Aktuelle Probleme: {Schlüssel: (Wartezeit, Betreff, Text)}. active: schon gemeldete, für sie gilt
    eine niedrigere Schwelle (sonst flattert der Alarm)."""
    out = {}
    relays = db.relays()
    if relays and all(r["health_ts"] for r in relays) and not any(r["active"] and r["healthy"] for r in relays):
        out["outage"] = (60, "KEIN Relay erreichbar", "Kein Relay nimmt Mails an. Eingehende Mails bleiben in der Warteschlange, "
                         "bis wieder eines erreichbar ist.\n\n" + "\n".join(f"  - {label(r)}: {notify._why(r)}" for r in relays))
    if db.get_int("alert_listed", 1):
        for r in relays:
            if r["dnsbl_listed"]:
                zones = ", ".join(r["dnsbl_listed"])
                key = f"listed:{r['id']}"
                text = f"{label(r)} steht auf: {zones}.\nZustand: {notify._why(r)}"
                if key not in active:
                    top = _top_text(history.culprits(db, r["id"], now, 24))
                    if top:
                        text += "\n\nAuffälligste Absender der letzten 24 Stunden über dieses Relay:\n" + "\n".join(top)
                    text += "\n\nMehr dazu im Dashboard unter Relay-Historie, Verursacher."
                out[key] = (0, f"{label(r)} auf Blacklist ({zones})", text)
    limit = db.get_int("alert_queue", 500)
    if limit > 0:
        def full(key, n):
            return n is not None and n >= (limit if key not in active else limit / 2)
        n = queue_count()
        if full("queue", n):
            out["queue"] = (300, f"Warteschlange voll: {n} Mails", f"In der Warteschlange des Loadbalancers liegen {n} Mails (Schwelle {limit}).")
        infos = agents.info(db, now)
        for r in relays:
            a, key = infos.get(r["id"]), f"rqueue:{r['id']}"
            if a and a["online"] and full(key, a["queue"].get("count")):
                n, why = a["queue"]["count"], a["queue"].get("reasons") or []
                out[key] = (300, f"{label(r)}: {n} Mails in der Warteschlange des Relays",
                            f"Auf {label(r)} warten {n} Mails (Schwelle {limit})."
                            + ("\n\nHäufigste Gründe:\n" + "\n".join(f"  - {c}x {t}" for t, c in why[:3]) if why else ""))
    else:
        infos = agents.info(db, now)
    for r in relays:
        a = infos.get(r["id"])
        if a and a["seen"] and now - a["seen"] > 900:
            out[f"agent:{r['id']}"] = (0, f"Agent auf {label(r)} meldet sich nicht",
                                       f"Letzte Meldung: {time.strftime('%d.%m.%Y %H:%M', time.localtime(a['seen']))}. "
                                       "Läuft auf dem Relay der Dienst smtplb-agent?")
    for a in db.q("SELECT * FROM provider_avoid"):
        r = next((r for r in relays if r["id"] == a["relay_id"]), None)
        if r:
            out[f"avoid:{r['id']}:{a['provider']}"] = (0, f"{a['provider']} lehnt Mails von {label(r)} ab",
                f"Mails an {a['provider']} gehen vorerst über andere Relays.\n\nLetzte Antwort: {a['detail']}")
    pct = db.get_int("alert_bounce", 10)
    if pct > 0:
        c = {r["status"]: r["c"] for r in db.q("SELECT status, COUNT(*) c FROM deliveries INDEXED BY deliveries_ts_rs "
                                               "WHERE ts>=? AND status IN ('sent','bounced') GROUP BY status", (now - 3600,))}
        bad, total = c.get("bounced", 0), sum(c.values())
        if bad >= 50 and bad * 100 >= total * (pct if "bounce" not in active else pct * 0.7):
            out["bounce"] = (0, f"Viele unzustellbare Mails: {bad} in einer Stunde",
                             f"{bad} von {total} Mails der letzten Stunde waren unzustellbar ({bad * 100 // total} %, Schwelle {pct} %).")
    return out


# ---------- Wochenbericht ----------
def _n(x) -> str:
    return f"{x:,}".replace(",", ".")


def weekly(cfg, db, now: int, boxed) -> tuple[str, str]:
    """Bericht über die letzten 7 Tage bis zur letzten vollen Stunde"""
    end = now - now % 3600
    since, before = end - 7 * 86400, end - 14 * 86400

    def totals(a, b):
        t = {r["status"]: r["c"] for r in db.q("SELECT status, SUM(count) c FROM agg_hour WHERE hour>=? AND hour<? GROUP BY status", (a, b))}
        return {k: t.get(k, 0) for k in ("sent", "deferred", "bounced", "rejected")}
    t, p = totals(since, end), totals(before, since)

    def line(name, key):
        diff = f" ({(t[key] - p[key]) * 100 // p[key]:+d} % zur Vorwoche)" if p[key] else ""
        return f"  {name + ':':<18}{_n(t[key]):>10}{diff}"
    day = "%d.%m.%Y"
    out = [f"Wochenbericht {cfg.hostname}", f"{time.strftime(day, time.localtime(since))} bis {time.strftime(day, time.localtime(end))}", "",
           "MAILS", line("Zugestellt", "sent"), line("Unzustellbar", "bounced"), line("Abgelehnt", "rejected"), "", "RELAYS"]
    per = {r["relay_id"]: r["c"] for r in db.q("SELECT relay_id, SUM(count) c FROM agg_hour WHERE hour>=? AND hour<? AND status='sent' "
                                               "GROUP BY relay_id", (since, end))}
    tl = history.timeline(db, since, now)
    for r in tl:
        share = per.get(r["id"], 0) * 100 // t["sent"] if t["sent"] else 0
        extra = [f"gelistet {r['seconds']['listed'] / 3600:.0f} Std."] if r["seconds"]["listed"] else []
        if r["seconds"]["down"] >= 300:
            extra.append(f"nicht erreichbar {r['seconds']['down'] // 60} Min.")
        out.append(f"  {r['label']}: {_n(per.get(r['id'], 0))} Mails ({share} %)" + (", " + ", ".join(extra) if extra else ""))
    out += ["", "BLACKLISTS"]
    lists = [(x["start"], r["label"], x) for r in tl for x in r["items"] if x["kind"] == "listed"]
    out += [f"  {time.strftime('%d.%m. %H:%M', time.localtime(s))}  {name} auf {x['detail']}, "
            + (f"{(x['end'] - s) / 3600:.0f} Std." if x["end"] else "dauert an") for s, name, x in sorted(lists, key=lambda x: x[0])[-20:]] \
        or ["  Keine Listung in dieser Woche."]
    fin = db.q("SELECT provider, SUM(CASE WHEN status='sent' THEN count ELSE 0 END) ok, SUM(CASE WHEN status='bounced' THEN count ELSE 0 END) bad "
               "FROM agg_final WHERE hour>=? AND hour<? GROUP BY provider HAVING ok+bad>0 ORDER BY ok+bad DESC LIMIT 8", (since, end))
    if fin:
        out += ["", "ANNAHME BEI DEN EMPFÄNGERN"] + [
            f"  {r['provider']}: {str(round(r['ok'] * 100 / (r['ok'] + r['bad']), 1)).replace('.', ',')} % von {_n(r['ok'] + r['bad'])}" for r in fin]
    top = [r for r in db.q("SELECT sender_domain d, SUM(count) c FROM agg_hour WHERE hour>=? AND hour<? AND status='sent' "
                           "GROUP BY 1 ORDER BY c DESC LIMIT 2100", (since, end)) if not r["d"].startswith("(") and not boxed(r["d"])][:10]
    if top:
        out += ["", "STÄRKSTE ABSENDERDOMAINS"] + [f"  {_n(r['c']):>10}  {r['d']}" for r in top]
    ev = db.q("SELECT * FROM guard_events WHERE ts>=? AND actor='system' ORDER BY id DESC LIMIT 10", (since,))
    if ev:
        out += ["", "SPAM-BREMSE"] + [f"  {time.strftime('%d.%m. %H:%M', time.localtime(e['ts']))}  {guard.KINDS[e['kind']]} {e['key']}: "
                                      f"{_n(e['count'])} in einer Stunde, {'gesperrt' if e['action'] == 'block' else 'Warnung'}" for e in ev]
    return f"Wochenbericht: {_n(t['sent'])} zugestellt, {len({x[1] for x in lists})} Relays gelistet", "\n".join(out) + "\n"


class Alerts:
    def __init__(self, cfg, db, core):
        self.cfg, self.db, self.core = cfg, db, core
        self.guard_at = 0.0

    def step(self, now: int | None = None):
        now = int(now or time.time())
        if now - self.guard_at >= 60:
            self.guard_at = now
            new = guard.check(self.db, self.cfg, now)
            for e in new:
                enqueue(self.db, *guard.message(self.cfg, e))
            if any(e["action"] == "block" for e in new):
                self.core.reconcile()
        self.problems(now)
        self.report(now)
        flush(self.cfg, self.db, now)

    def problems(self, now: int):
        try:
            state = json.loads(self.db.get("alert_state") or "{}")
        except ValueError:
            state = {}
        old = json.dumps(state, sort_keys=True)
        cur = conditions(self.cfg, self.db, self.core.postfix.queue_count, now, {k for k, s in state.items() if s["sent"]})
        for key, (hold, subject, text) in cur.items():
            s = state.setdefault(key, {"first": now, "sent": 0, "subject": subject})
            s["gone"] = 0
            # weitere Blacklist dazugekommen: neuer Alarm
            if s["sent"] and key.startswith("listed:") and s["subject"] != subject and len(subject) > len(s["subject"]):
                s["sent"] = 0
            if not s["sent"]:
                s["subject"] = subject
                if now - s["first"] >= hold:
                    s["sent"] = now
                    enqueue(self.db, subject, f"{text}\n\nStand: {time.strftime('%d.%m.%Y %H:%M', time.localtime(now))}\n")
        for key in [k for k in state if k not in cur]:
            s = state[key]
            s["gone"] = s.get("gone") or now
            if not s["sent"]:
                del state[key]
            elif now - s["gone"] >= CLEAR_AFTER:
                enqueue(self.db, f"Entwarnung: {s['subject']}", "Das Problem besteht nicht mehr.\n\n"
                        f"Gemeldet am {time.strftime('%d.%m.%Y %H:%M', time.localtime(s['sent']))}, "
                        f"behoben seit {time.strftime('%d.%m.%Y %H:%M', time.localtime(s['gone']))}.\n")
                del state[key]
        if json.dumps(state, sort_keys=True) != old:
            self.db.set("alert_state", json.dumps(state))

    def report(self, now: int):
        """montags ab 8 Uhr; war der Dienst da aus, beim nächsten Start in derselben Woche"""
        if not self.db.get_int("weekly_report", 0):
            if self.db.get("report_week"):
                self.db.set("report_week", "")
            return
        lt = time.localtime(now)
        week = time.strftime("%G-%V", lt)
        early = lt.tm_wday == 0 and lt.tm_hour < 8
        last = self.db.get("report_week")
        if not last:            # gerade eingeschaltet: ab dem nächsten Montag
            self.db.set("report_week", "warte" if early else week)
        elif last != week and not early:
            self.db.set("report_week", week)
            enqueue(self.db, *weekly(self.cfg, self.db, now, guard.domain_matcher(self.db.get("networkbox_domains").split())),
                    webhook=False)

    def run(self):
        stop = self.core.stop_event
        while not stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("Alarmprüfung fehlgeschlagen")
            stop.wait(POLL)
