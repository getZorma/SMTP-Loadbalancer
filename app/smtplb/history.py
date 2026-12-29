"""Relay-Historie (wann aktiv, gesperrt, nicht erreichbar, gelistet) und Verursacher-Analyse."""
import re
import time

KINDS = ("active", "blocked", "down", "listed")
BASE_DAYS = 7           # so viele Tage vor dem Zeitraum gelten als „üblich“
CULPRITS = 10


def _label(r) -> str:
    return r["host"] if r["port"] == 25 else f"{r['host']}:{r['port']}"


def current(relays) -> dict:
    """Laufende Zustände: {(relay_id, kind, detail)}; gelistet je Blacklist einzeln."""
    out = set()
    for r in relays:
        if r["active"]:
            out.add((r["id"], "active", ""))
        if r["blocked"]:
            out.add((r["id"], "blocked", r["block_reason"]))
        if not r["healthy"] and r["health_ts"]:
            out.add((r["id"], "down", ""))
        out |= {(r["id"], "listed", z) for z in r["dnsbl_listed"]}
    return out


def sync(db, now=None):
    """Gleicht die offenen Einträge mit dem aktuellen Zustand ab (nach jeder Änderung aufrufen)."""
    now = int(now or time.time())
    with db.tx():
        want = current(db.relays())
        have = {(r["relay_id"], r["kind"], r["detail"]): r["id"]
                for r in db.q("SELECT * FROM relay_history WHERE end IS NULL")}
        for key in have.keys() - want:
            db.x("UPDATE relay_history SET end=? WHERE id=?", (now, have[key]))
        for key in sorted(want - have.keys()):
            db.x("INSERT INTO relay_history(relay_id,kind,detail,start) VALUES(?,?,?,?)", (*key, now))


_AUDIT = {"aktiviert": ("active", True), "deaktiviert": ("active", False),
          "gesperrt": ("blocked", True), "freigegeben": ("blocked", False),
          "nicht erreichbar": ("down", True), "wieder erreichbar": ("down", False)}


def backfill(db):
    """Einmalig beim Update: Historie aus dem Protokoll, soweit es noch vorhanden ist. Listungen kennt
    das Protokoll nur, wenn sie zu einer automatischen Sperre führten."""
    if db.get("history_backfill"):
        return
    with db.tx():
        by_label = {_label(r): r["id"] for r in db.relays()}
        open_, now_open = {}, current(db.relays())

        def close(key, ts):
            start = open_.pop(key, None)
            if start is not None and ts > start:
                db.x("INSERT INTO relay_history(relay_id,kind,detail,start,end) VALUES(?,?,?,?,?)", (*key, start, ts))
        marks = ",".join("?" * len(_AUDIT))
        for a in db.q(f"SELECT * FROM audit WHERE action IN ({marks}) ORDER BY id", tuple(_AUDIT)):
            name, _, why = a["detail"].partition(": ")
            rid = by_label.get(name)
            if rid is None:
                continue
            kind, on = _AUDIT[a["action"]]
            for key in [k for k in open_ if k[0] == rid and (k[1] == kind or kind == "blocked" and k[1] == "listed")]:
                close(key, a["ts"])
            if on:
                zones = why.removeprefix("Blacklist: ") if kind == "blocked" and why.startswith("Blacklist: ") else ""
                open_[rid, kind, why if kind == "blocked" else ""] = a["ts"]
                for z in filter(None, re.split(r",\s*", zones)):
                    open_[rid, "listed", z] = a["ts"]
        reasons = {k[0]: k for k in now_open if k[1] == "blocked"}
        for key, start in open_.items():
            if key[1] == "blocked":     # im Protokoll steht hinter dem Grund evtl. noch das Ablaufdatum
                key = reasons.get(key[0], key)
            if key in now_open:         # läuft noch: sync() führt den Eintrag weiter
                db.x("INSERT INTO relay_history(relay_id,kind,detail,start) VALUES(?,?,?,?)", (*key, start))
        db.set("history_backfill", "1")


def timeline(db, since: int, now: int) -> list[dict]:
    out = []
    for r in db.relays():
        rows = db.q("SELECT kind, detail, start, end FROM relay_history WHERE relay_id=? AND "
                    "(end IS NULL OR end>?) AND start<=? ORDER BY start, id", (r["id"], since, now))
        items = [dict(x) for x in rows]
        total = {k: _covered([(max(x["start"], since), x["end"] or now) for x in items if x["kind"] == k])
                 for k in KINDS}
        first = db.one("SELECT MIN(start) s FROM relay_history WHERE relay_id=?", (r["id"],))["s"]
        out.append({"id": r["id"], "label": _label(r), "items": items, "seconds": total, "first": first,
                    "listings": sum(1 for x in items if x["kind"] == "listed" and x["start"] >= since)})
    return out


def _covered(spans) -> int:
    """Gesamtdauer, Überschneidungen (mehrere Listen gleichzeitig) nur einmal gezählt."""
    total, until = 0, 0
    for a, b in sorted(spans):
        total += max(0, b - max(a, until))
        until = max(until, b)
    return total


def _flags(row, base) -> dict:
    factor = row["total"] / base if base else None
    rate = row["bounced"] / row["total"] if row["total"] else 0
    flags = []
    if row["total"] >= 20:
        if not base:
            flags.append("new")
        elif factor >= 3:
            flags.append("spike")
    if row["bounced"] >= 10 and rate >= 0.1:
        flags.append("bounces")
    # Menge, verstärkt durch Anstieg (neu zählt wie Faktor 5) und Fehlerquote
    row.update(usual=round(base, 1), factor=round(factor, 1) if factor else None, flags=flags,
               score=row["total"] * min(10, max(0.2, factor if factor is not None else 5)) * (1 + 4 * rate))
    return row


def culprits(db, relay_id: int, until: int, hours: int) -> dict:
    """Wer hat in den `hours` Stunden vor `until` über dieses Relay verschickt, verglichen mit dem
    Üblichen (Durchschnitt gleich langer Zeiträume in den BASE_DAYS Tagen davor, über alle Relays, damit
    ein Wechsel des aktiven Relays nicht wie ein Anstieg aussieht)."""
    end = -(-until // 3600) * 3600
    start = end - hours * 3600
    b0 = start - BASE_DAYS * 86400
    first = db.one("SELECT MIN(hour) h FROM agg_hour")["h"]
    periods = max(0, start - max(b0, first if first is not None else start)) / (hours * 3600)
    out = {}
    cols = "SUM(count) total, SUM(CASE WHEN status='bounced' THEN count ELSE 0 END) bounced"
    ok = "status IN ('sent','bounced')"     # Wiederholungen (zurückgestellt) sind keine neuen Mails

    def finish(kind, rows, base_of):
        res = [_flags(r, base_of(r) / periods if periods >= 1 else 0) for r in rows]
        if periods < 1:         # noch keine Vergleichsdaten: nichts als „neu“ verdächtigen
            for r in res:
                r["flags"] = [f for f in r["flags"] if f != "new"]
        out[kind] = sorted(res, key=lambda r: -r["score"])[:CULPRITS]

    rows = [dict(r) for r in db.q(
        f"SELECT sender_domain name, {cols} FROM agg_hour WHERE hour>=? AND hour<? AND relay_id=? AND {ok} "
        "GROUP BY sender_domain ORDER BY total DESC LIMIT 100", (start, end, relay_id))]
    base = {r["n"]: r["c"] for r in db.q(
        f"SELECT sender_domain n, SUM(count) c FROM agg_hour WHERE hour>=? AND hour<? AND {ok} GROUP BY 1",
        (b0, start))} if rows else {}
    finish("domains", rows, lambda r: base.get(r["name"], 0))

    rows = [dict(r) for r in db.q(
        f"SELECT address name, {cols} FROM agg_addr WHERE hour>=? AND hour<? AND kind='sender' AND relay_id=? "
        f"AND {ok} GROUP BY address ORDER BY total DESC LIMIT 100", (start, end, relay_id))]
    names = {r["name"] for r in rows}
    abase = {r["n"]: r["c"] for r in db.q(
        f"SELECT address n, SUM(count) c FROM agg_addr WHERE hour>=? AND hour<? AND kind='sender' AND {ok} "
        "GROUP BY 1", (b0, start)) if r["n"] in names} if rows else {}
    finish("addresses", rows, lambda r: abase.get(r["name"], 0))

    # Client bzw. Login je Relay steht nur in den Einzelzustellungen
    detail = int(time.time()) - max(1, db.get_int("detail_retention_days", 14)) * 86400
    out["clients_known"] = start >= detail
    rows = [dict(r) for r in db.q(
        "SELECT client, sasl_user, COUNT(*) total, SUM(status='bounced') bounced FROM deliveries "
        f"WHERE ts>=? AND ts<? AND relay_id=? AND {ok} GROUP BY client, sasl_user ORDER BY total DESC LIMIT 100",
        (start, end, relay_id))]
    cbase = {(r["client"], r["sasl_user"]): r["c"] for r in db.q(
        f"SELECT client, sasl_user, SUM(count) c FROM agg_client WHERE hour>=? AND hour<? AND {ok} "
        "GROUP BY 1, 2", (b0, start))} if rows else {}
    for r in rows:
        r["name"] = r["client"]
    finish("clients", rows, lambda r: cbase.get((r["client"], r["sasl_user"]), 0))
    total = db.one(f"SELECT COALESCE(SUM(count),0) c FROM agg_hour WHERE hour>=? AND hour<? AND relay_id=? AND {ok}",
                   (start, end, relay_id))["c"]
    for r in out["domains"] + out["addresses"] + out["clients"]:
        r["share"] = r["total"] / total if total else 0
        del r["score"]
    return {"since": start, "until": end, "total": total, "base_days": BASE_DAYS, "has_base": periods >= 1, **out}
