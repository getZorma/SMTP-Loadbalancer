"""Zustandslogik: Sperren, Freigeben, aktive Relays festlegen, Hintergrundprüfungen."""
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
import time

from . import agents, dnsbl, guard, health, history
from .selector import plan, warm_step

log = logging.getLogger("smtplb.core")


def label(relay: dict) -> str:
    return relay["host"] if relay["port"] == 25 else f"{relay['host']}:{relay['port']}"


class Core:
    def __init__(self, cfg, db, postfix):
        self.cfg, self.db, self.postfix = cfg, db, postfix
        self.lock = threading.RLock()
        self.health_lock = threading.Lock()  # Schleife und "Jetzt prüfen" nicht doppelt zählen
        self.stop_event = threading.Event()
        self.wake_dnsbl = threading.Event()
        self._routes = (None, 0.0, {})      # (Anlass, Zeitpunkt, Domains je Anbieter)

    # ---------- Auswahl ----------
    def reconcile(self):
        """Abgelaufene Sperren aufheben, aktive Relays festlegen, Postfix anpassen."""
        with self.lock:
            now = int(time.time())
            for r in self.db.relays():
                if r["blocked"] and r["block_until"] and r["block_until"] <= now:
                    if not r["block_auto"] and self._still_listed(r):
                        # gelistet und Auto-Sperre an: nicht für einen Zyklus freigeben
                        self.db.x("UPDATE relays SET block_auto=1, block_until=NULL, block_reason=?, "
                                  "block_ts=? WHERE id=?",
                                  ("Blacklist: " + ", ".join(r["dnsbl_listed"]), now, r["id"]))
                        self.db.audit("system", "gesperrt", f"{label(r)}: Sperre abgelaufen, aber "
                                      f"weiterhin gelistet ({', '.join(r['dnsbl_listed'])}) – "
                                      "jetzt automatisch gesperrt")
                    else:
                        self._unblock(r, "system", "Sperre abgelaufen")
            relays = self.db.relays()
            want = set(plan(relays, self.db.get_int("active_percent", 50)))
            for r in relays:
                if r["id"] in want and not r["active"]:
                    self.db.x("UPDATE relays SET active=1, active_since=? WHERE id=?", (now, r["id"]))
                    self.db.audit("system", "aktiviert", label(r))
                elif r["id"] not in want and r["active"]:
                    self.db.x("UPDATE relays SET active=0, active_since=NULL WHERE id=?", (r["id"],))
                    self.db.audit("system", "deaktiviert", label(r))
            days = self.db.get_int("warmup_days", 3)
            relays = self.db.relays()
            for r in relays:
                if r["warm"] < 0 and r["active"] and days > 0:
                    r["warm"] = now
                    self.db.x("UPDATE relays SET warm=? WHERE id=?", (now, r["id"]))
                    self.db.audit("system", "fährt hoch", f"{label(r)}: volle Last in {days} Tag{'en' if days > 1 else ''}")
                r["weight"], _ = warm_step(r, days, now)
                if r["warm"] and r["weight"] == 100:
                    if days > 0:
                        self.db.audit("system", "hochgefahren", f"{label(r)}: wieder volle Last")
                    r["warm"] = 0
                    self.db.x("UPDATE relays SET warm=0 WHERE id=?", (r["id"],))
            history.sync(self.db, now)
            self.postfix.apply(relays, relay_tls=self.db.get("relay_tls", "may"), routes=self._provider_routes(relays),
                               blocks=guard.blocks(self.db, now))

    def _provider_routes(self, relays) -> dict:
        """agents.routes; neu gelernte Domains höchstens alle 10 Minuten (jede Änderung lädt Postfix neu)"""
        new = agents.routes(self.db, relays)
        key, at, doms = self._routes
        if key != tuple(new) or time.monotonic() - at > 600:
            doms = {p: d for p, (d, _) in new.items()}
            self._routes = (tuple(new), time.monotonic(), doms)
        return {p: (doms[p], rs) for p, (_, rs) in new.items()}

    def _still_listed(self, r) -> bool:
        """Würde die Blacklist-Automatik dieses Relay jetzt sperren (gespeicherte Listung)?"""
        if not (self.db.get_int("dnsbl_enabled", 1) and self.db.get_int("dnsbl_auto_block", 1)
                and dnsbl.zones_from_settings(self.db)):
            return False
        listed = set(r["dnsbl_listed"])
        if r["dnsbl_ignore"] and listed <= set(r["dnsbl_ignore"]):
            return False
        return len(listed) >= max(1, self.db.get_int("dnsbl_threshold", 1))

    # ---------- Sperren ----------
    def block(self, relay_id: int, actor: str, reason: str, until: int | None = None, auto=False):
        with self.lock:
            r = self._relay(relay_id)
            extra = f" bis {time.strftime('%d.%m.%Y %H:%M', time.localtime(until))}" if until else ""
            self.db.x("UPDATE relays SET blocked=1, block_reason=?, block_until=?, block_auto=?, "
                      "block_ts=? WHERE id=?",
                      (reason[:300], until, 1 if auto else 0, int(time.time()), relay_id))
            self.db.audit(actor, "gesperrt", f"{label(r)}: {reason}{extra}")
            self.reconcile()

    def unblock(self, relay_id: int, actor: str, why: str = "", manual: bool = False):
        """manual=True: Freigabe durch den Admin. Ist das Relay gerade gelistet, merkt sich die
        Automatik diese Listen und sperrt es deswegen nicht wieder (bis es nicht mehr oder
        zusätzlich auf einer anderen Liste steht)."""
        with self.lock:
            r = self._relay(relay_id)
            self._unblock(r, actor, why)
            if manual and r["dnsbl_listed"]:
                self.db.x("UPDATE relays SET dnsbl_ignore=? WHERE id=?",
                          (json.dumps(r["dnsbl_listed"]), relay_id))
                self.db.audit(actor, "Auto-Sperre übersteuert",
                              f"{label(r)}: gelistet auf {', '.join(r['dnsbl_listed'])} – wird deswegen "
                              "nicht automatisch gesperrt, bis die Listung endet oder eine weitere "
                              "Liste dazukommt")
            self.reconcile()

    def _unblock(self, r, actor, why=""):
        self.db.x("UPDATE relays SET blocked=0, block_reason='', block_until=NULL, block_auto=0, "
                  "block_ts=NULL, warm=-1 WHERE id=?", (r["id"],))
        self.db.audit(actor, "freigegeben", label(r) + (f": {why}" if why else ""))

    def _relay(self, relay_id):
        for r in self.db.relays():
            if r["id"] == relay_id:
                return r
        raise KeyError(relay_id)

    # ---------- Erreichbarkeit ----------
    def check_health(self, only: list[int] | None = None):
        with self.health_lock:
            return self._check_health(only)

    def _check_health(self, only=None):
        changed = False
        relays = [r for r in self.db.relays() if only is None or r["id"] in only]
        # parallel prüfen, damit ein hängendes Relay die anderen nicht aufhält
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda r: health.probe(r["host"], r["port"], self.cfg.hostname,
                                       protocols=self.cfg.inet_protocols), relays))
        for r, (ok, msg, ip, size) in zip(relays, results):
            with self.lock:
                cur = self.db.one("SELECT host, port, healthy, health_fails, health_oks, health_ts, "
                                  "size_limit FROM relays WHERE id=?", (r["id"],))
                if cur is None or (cur["host"], cur["port"]) != (r["host"], r["port"]):
                    continue  # gelöscht oder während der Prüfung geändert
                fails = 0 if ok else cur["health_fails"] + 1
                oks = cur["health_oks"] + 1 if ok else 0
                healthy = cur["healthy"]
                if cur["health_ts"] is None and not healthy:
                    # neues bzw. geändertes Relay: die erste Prüfung entscheidet
                    if ok:
                        healthy = 1
                    else:
                        self.db.audit("system", "nicht erreichbar", f"{label(r)}: {msg}")
                # zwei Fehlversuche bzw. zwei Erfolge in Folge, damit nichts flattert
                elif healthy and fails >= 2:
                    healthy = 0
                    self.db.audit("system", "nicht erreichbar", f"{label(r)}: {msg}")
                elif not healthy and oks >= 2:
                    healthy = 1
                    self.db.audit("system", "wieder erreichbar", label(r))
                changed |= healthy != cur["healthy"]
                self.db.x("UPDATE relays SET healthy=?, health_fails=?, health_oks=?, health_msg=?, "
                          "health_ts=?, last_ip=CASE WHEN ?='' THEN last_ip ELSE ? END, "
                          "size_limit=? WHERE id=?",
                          (healthy, fails, oks, msg, int(time.time()), ip, ip,
                           size if ok else cur["size_limit"], r["id"]))
        self.reconcile()
        return changed

    # ---------- Blacklists ----------
    def release_auto_blocks(self, why: str):
        """Automatische Sperren aufheben, wenn die Automatik sie nicht mehr verwalten kann."""
        with self.lock:
            stale = [r for r in self.db.relays() if r["blocked"] and r["block_auto"]]
            for r in stale:
                self._unblock(r, "system", why)
            if stale:
                self.reconcile()

    def check_dnsbl(self):
        try:
            self._check_dnsbl()
        finally:
            with self.lock:
                history.sync(self.db)

    def _check_dnsbl(self):
        enabled = bool(self.db.get_int("dnsbl_enabled", 1))
        auto = bool(self.db.get_int("dnsbl_auto_block", 1))
        zones = dnsbl.zones_from_settings(self.db) if enabled else []
        if not enabled:
            self.release_auto_blocks("Blacklist-Prüfung ausgeschaltet")
            return
        if not auto:
            self.release_auto_blocks("automatische Sperre ausgeschaltet")
        elif not zones:
            self.release_auto_blocks("keine Blacklists konfiguriert")
        threshold = max(1, self.db.get_int("dnsbl_threshold", 1))
        resolver, fallback = (dnsbl.make_resolver(self.cfg.dns_port) if zones else (None, False))
        if fallback:
            log.warning("Eigener Resolver (127.0.0.1:%s) antwortet nicht – benutze System-Resolver",
                        self.cfg.dns_port)
        # Listen, die den RFC-5782-Testeintrag falsch beantworten, gelten in diesem Lauf als Fehler
        bad = dnsbl.sanity_check(zones, resolver) if zones else []
        if bad:
            log.warning("Blacklist(s) beantworten den Testeintrag falsch, werden ignoriert: %s",
                        ", ".join(bad))
        for r in self.db.relays():
            ip, note = dnsbl.public_ip_of(r)
            if not ip or not zones:
                self.db.x("UPDATE relays SET dnsbl_listed='[]', dnsbl_note=?, dnsbl_ts=? WHERE id=?",
                          (note or "keine Listen konfiguriert", int(time.time()), r["id"]))
                continue
            res = dnsbl.check_ip(ip, zones, resolver)
            listed = [z for z in res["listed"] if z not in bad]
            errors = [z for z, _ in zones if z in res["errors"] or z in bad]
            note = f"geprüft: {ip}"
            if fallback:
                note += " (eigener Resolver antwortet nicht – System-Resolver benutzt," \
                        " Spamhaus antwortet darüber evtl. nicht)"
            if bad:
                note += " – Testeintrag falsch beantwortet (ignoriert): " + ", ".join(bad)
            noanswer = [z for z in errors if z not in bad]
            if noanswer:
                note += " – keine Antwort von: " + ", ".join(noanswer)
            with self.lock:
                cur = next((x for x in self.db.relays() if x["id"] == r["id"]), None)
                if cur is None:
                    continue
                # ohne Antwort gilt der bisherige Stand der Liste weiter
                prev = set(cur["dnsbl_listed"])
                effective = [z for z, _ in zones if z in listed or (z in prev and z in errors)]
                self.db.x("UPDATE relays SET dnsbl_listed=?, dnsbl_note=?, dnsbl_ts=? WHERE id=?",
                          (json.dumps(effective), note, int(time.time()), r["id"]))
                ignore = set(cur["dnsbl_ignore"])
                if ignore and not (effective and set(effective) <= ignore):
                    self.db.x("UPDATE relays SET dnsbl_ignore='[]' WHERE id=?", (r["id"],))
                    new = [z for z in effective if z not in ignore]
                    self.db.audit("system", "Übersteuerung beendet", label(cur) + (
                        f": zusätzlich gelistet auf {', '.join(new)}" if effective
                        else ": nicht mehr gelistet"))
                    ignore = set()
                if not auto:
                    continue
                if len(effective) >= threshold and not cur["blocked"]:
                    if ignore:
                        continue  # vom Admin freigegeben, Listung unverändert
                    others = [o for o in self.db.relays() if o["id"] != r["id"] and not o["blocked"]
                              and o["healthy"] and o["health_ts"]]
                    if others:
                        self.block(r["id"], "system", "Blacklist: " + ", ".join(effective), auto=True)
                    else:
                        log.warning("%s ist gelistet, bleibt aber als letztes Relay aktiv", label(r))
                elif cur["blocked"] and cur["block_auto"] and len(effective) < threshold \
                        and len(errors) < len(zones):
                    self.unblock(r["id"], "system", "nicht mehr gelistet")

    # ---------- Hintergrundschleifen ----------
    def health_loop(self):
        while not self.stop_event.is_set():
            try:
                agents.update_avoid(self.db)
                self.check_health()
            except Exception:
                log.exception("Health-Check fehlgeschlagen")
            self.stop_event.wait(max(10, self.db.get_int("health_interval", 30)))

    def dnsbl_loop(self):
        self.stop_event.wait(5)  # Unbound kurz Zeit zum Starten geben
        while not self.stop_event.is_set():
            try:
                self.check_dnsbl()
            except Exception:
                log.exception("Blacklist-Check fehlgeschlagen")
            self.wake_dnsbl.wait(max(5, self.db.get_int("dnsbl_interval_min", 15)) * 60)
            self.wake_dnsbl.clear()

    def maintenance_loop(self):
        while not self.stop_event.is_set():
            try:
                now = int(time.time())
                keep = max(1, self.db.get_int("retention_days", 90)) * 86400
                detail = max(1, self.db.get_int("detail_retention_days", 14)) * 86400
                self.db.x("DELETE FROM agg_hour WHERE hour < ?", (now - keep,))
                self.db.x("DELETE FROM agg_addr WHERE hour < ?", (now - keep,))
                self.db.x("DELETE FROM agg_client WHERE hour < ?", (now - keep,))
                self.db.x("DELETE FROM agg_reject WHERE hour < ?", (now - keep,))
                self.db.x("DELETE FROM deliveries WHERE ts < ?", (now - detail,))
                self.db.x("DELETE FROM queue_meta WHERE ts < ?", (now - 8 * 86400,))
                self.db.x("DELETE FROM relay_history WHERE end < ?", (now - 400 * 86400,))
                self.db.x("DELETE FROM guard_events WHERE ts < ? AND until < ?", (now - 90 * 86400, now))
                self.db.x("DELETE FROM relay_results WHERE ts < ?", (now - detail,))
                self.db.x("DELETE FROM agg_final WHERE hour < ?", (now - keep,))
                self.db.x("DELETE FROM relay_qid WHERE ts < ?", (now - 8 * 86400,))
                self.db.x("DELETE FROM provider_domains WHERE ts < ?", (now - 90 * 86400,))
                self.db.x("DELETE FROM agents WHERE relay_id NOT IN (SELECT id FROM relays)")
                self.db.x("DELETE FROM audit WHERE ts < ?", (now - 365 * 86400,))
                self.db.x("DELETE FROM sessions WHERE expires < ?", (now,))
                self.postfix.rotate_log()
            except Exception:
                log.exception("Wartung fehlgeschlagen")
            self.stop_event.wait(600)
