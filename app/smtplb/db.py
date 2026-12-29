"""SQLite-Zugriff: eine Verbindung, per Lock serialisiert."""
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS relays (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  host TEXT NOT NULL,
  port INTEGER NOT NULL DEFAULT 25,
  public_ip TEXT NOT NULL DEFAULT '',
  blocked INTEGER NOT NULL DEFAULT 0,
  block_reason TEXT NOT NULL DEFAULT '',
  block_until INTEGER,
  block_auto INTEGER NOT NULL DEFAULT 0,
  block_ts INTEGER,
  healthy INTEGER NOT NULL DEFAULT 1,
  health_fails INTEGER NOT NULL DEFAULT 0,
  health_oks INTEGER NOT NULL DEFAULT 0,
  health_msg TEXT NOT NULL DEFAULT '',
  health_ts INTEGER,
  last_ip TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 0,
  active_since INTEGER,
  dnsbl_listed TEXT NOT NULL DEFAULT '[]',
  dnsbl_note TEXT NOT NULL DEFAULT '',
  dnsbl_ts INTEGER,
  dnsbl_ignore TEXT NOT NULL DEFAULT '[]',
  size_limit INTEGER NOT NULL DEFAULT 0,
  UNIQUE(host, port)
);
-- Zeiträume je Relay (kind: active, blocked, down, listed); end NULL = dauert an
CREATE TABLE IF NOT EXISTS relay_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT, relay_id INTEGER NOT NULL, kind TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '', start INTEGER NOT NULL, end INTEGER);
CREATE INDEX IF NOT EXISTS relay_history_relay ON relay_history(relay_id, start);
CREATE INDEX IF NOT EXISTS relay_history_open ON relay_history(relay_id) WHERE end IS NULL;
-- weitere Dashboard-Benutzer (auth.py); der Haupt-Admin steht in settings
CREATE TABLE IF NOT EXISTS dash_users (
  username TEXT PRIMARY KEY, hash TEXT NOT NULL, role TEXT NOT NULL, created INTEGER NOT NULL,
  totp TEXT NOT NULL DEFAULT '', totp_pending TEXT NOT NULL DEFAULT '', totp_step INTEGER NOT NULL DEFAULT 0,
  codes TEXT NOT NULL DEFAULT '[]');
-- SPF, DKIM, DMARC der Absenderdomains (domains.py)
CREATE TABLE IF NOT EXISTS dkim_seen (
  domain TEXT NOT NULL, selector TEXT NOT NULL, ts INTEGER NOT NULL, count INTEGER NOT NULL,
  PRIMARY KEY (domain, selector)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS domain_checks (domain TEXT PRIMARY KEY, ts INTEGER NOT NULL, result TEXT NOT NULL);
-- Spam-Bremse (guard.py): angenommene Empfänger je 5 Minuten, Warnungen und Sperren
CREATE TABLE IF NOT EXISTS intake (
  slot INTEGER NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, count INTEGER NOT NULL,
  PRIMARY KEY (slot, kind, key)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS guard_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
  action TEXT NOT NULL, count INTEGER NOT NULL, usual INTEGER NOT NULL, limit_ INTEGER NOT NULL,
  until INTEGER NOT NULL, released INTEGER NOT NULL, actor TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS guard_events_key ON guard_events(kind, key);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, channel TEXT NOT NULL, subject TEXT NOT NULL,
  text TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, next INTEGER NOT NULL);
-- Agenten auf den Relays (agents.py)
CREATE TABLE IF NOT EXISTS agents (
  relay_id INTEGER PRIMARY KEY, token TEXT NOT NULL DEFAULT '', code TEXT NOT NULL DEFAULT '',
  code_until INTEGER NOT NULL DEFAULT 0, seen INTEGER, version TEXT NOT NULL DEFAULT '',
  batch INTEGER NOT NULL DEFAULT 0, queue TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS relay_qid (
  relay_id INTEGER NOT NULL, rqid TEXT NOT NULL, ts INTEGER NOT NULL, qid TEXT NOT NULL,
  sender_domain TEXT NOT NULL, sender TEXT NOT NULL, client TEXT NOT NULL, sasl_user TEXT NOT NULL,
  PRIMARY KEY (relay_id, rqid)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS relay_qid_ts ON relay_qid(ts);
CREATE TABLE IF NOT EXISTS relay_results (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, relay_id INTEGER NOT NULL, rqid TEXT NOT NULL,
  rcpt_domain TEXT NOT NULL, provider TEXT NOT NULL, mx TEXT NOT NULL, status TEXT NOT NULL, dsn TEXT NOT NULL,
  category TEXT NOT NULL, detail TEXT NOT NULL, sender_domain TEXT NOT NULL, sender TEXT NOT NULL,
  client TEXT NOT NULL, sasl_user TEXT NOT NULL, known INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS relay_results_ts ON relay_results(ts, relay_id, provider, status, category);
CREATE INDEX IF NOT EXISTS relay_results_qid ON relay_results(relay_id, rqid);
CREATE INDEX IF NOT EXISTS relay_results_bad ON relay_results(ts) WHERE status!='sent';
CREATE TABLE IF NOT EXISTS agg_final (
  hour INTEGER NOT NULL, relay_id INTEGER NOT NULL, provider TEXT NOT NULL, status TEXT NOT NULL,
  category TEXT NOT NULL, count INTEGER NOT NULL,
  PRIMARY KEY (hour, relay_id, provider, status, category)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS provider_domains (domain TEXT PRIMARY KEY, provider TEXT NOT NULL, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS provider_avoid (
  relay_id INTEGER NOT NULL, provider TEXT NOT NULL, since INTEGER NOT NULL, until INTEGER NOT NULL,
  detail TEXT NOT NULL, PRIMARY KEY (relay_id, provider));
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, expires INTEGER NOT NULL, created INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS smtp_users (
  username TEXT PRIMARY KEY, hash TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL,
  actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS queue_meta (
  qid TEXT PRIMARY KEY, ts INTEGER NOT NULL, client TEXT NOT NULL DEFAULT '',
  sasl_user TEXT NOT NULL DEFAULT '', sender_domain TEXT NOT NULL DEFAULT '',
  size INTEGER NOT NULL DEFAULT 0, counted INTEGER NOT NULL DEFAULT 0,
  sender TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS deliveries (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, qid TEXT NOT NULL,
  sender_domain TEXT NOT NULL, rcpt_domain TEXT NOT NULL, relay_id INTEGER NOT NULL,
  status TEXT NOT NULL, dsn TEXT NOT NULL, delay REAL NOT NULL, size INTEGER NOT NULL,
  client TEXT NOT NULL, sasl_user TEXT NOT NULL, detail TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '', service TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS deliveries_ts ON deliveries(ts);
CREATE INDEX IF NOT EXISTS deliveries_relay ON deliveries(relay_id);
CREATE TABLE IF NOT EXISTS agg_hour (
  hour INTEGER NOT NULL, relay_id INTEGER NOT NULL, sender_domain TEXT NOT NULL,
  rcpt_domain TEXT NOT NULL, status TEXT NOT NULL,
  count INTEGER NOT NULL, bytes INTEGER NOT NULL,
  PRIMARY KEY (hour, relay_id, sender_domain, rcpt_domain, status)) WITHOUT ROWID;
-- wie agg_hour, je vollständiger Adresse (kind: 'sender' oder 'rcpt')
CREATE TABLE IF NOT EXISTS agg_addr (
  hour INTEGER NOT NULL, kind TEXT NOT NULL, domain TEXT NOT NULL, address TEXT NOT NULL,
  relay_id INTEGER NOT NULL, status TEXT NOT NULL, count INTEGER NOT NULL,
  PRIMARY KEY (hour, kind, domain, address, relay_id, status)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS agg_reject (
  hour INTEGER NOT NULL, reason TEXT NOT NULL, service TEXT NOT NULL, client TEXT NOT NULL,
  count INTEGER NOT NULL,
  PRIMARY KEY (hour, reason, service, client)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS agg_client (
  hour INTEGER NOT NULL, client TEXT NOT NULL, sasl_user TEXT NOT NULL,
  status TEXT NOT NULL, count INTEGER NOT NULL,
  PRIMARY KEY (hour, client, sasl_user, status)) WITHOUT ROWID;
"""

DEFAULT_SETTINGS = {
    "active_percent": "50",
    "health_interval": "30",
    "dnsbl_enabled": "1",
    "dnsbl_auto_block": "1",
    "dnsbl_interval_min": "15",
    "dnsbl_threshold": "1",
    "dnsbl_zones": "zen.spamhaus.org b.barracudacentral.org bl.spamcop.net psbl.surriel.com "
                   "bl.mailspike.net dnsbl-1.uceprotect.net dnsbl.dronebl.org",
    "spamhaus_dqs_key": "",
    "retention_days": "90",
    "detail_retention_days": "14",
    "relay_tls": "may",
    "notify_email": "",
    "notify_from": "",            # leer = notify@<Hostname>
    "warmup_days": "3",           # so lange fährt ein freigegebenes Relay hoch (0 = sofort volle Last)
    "provider_avoid": "1",        # lehnt ein Anbieter ein Relay ab, dorthin andere Relays benutzen
    "guard_mode": "warn",         # Spam-Bremse: warn, off, block (Login, Adresse), block_ip (auch IP)
    "guard_min": "500",           # Empfänger je Stunde, darunter passiert nie etwas
    "guard_factor": "3",          # Vielfaches der stärksten Stunde der letzten 14 Tage
    "guard_block_min": "60",
    "guard_ignore": "",
    "alert_listed": "1",
    "alert_queue": "500",         # 0 = aus
    "alert_bounce": "10",         # Prozent, 0 = aus
    "weekly_report": "0",
    "webhook_type": "", "webhook_url": "", "webhook_chat": "",
    "networkbox_domains": "",      # in den Domain-Ranglisten der Statistik ausgeblendet
}

# Spalten, die nach Version 1.0 dazukamen (bestehende Datenbanken werden ergänzt)
MIGRATIONS = [
    ("relays", "dnsbl_ignore", "TEXT NOT NULL DEFAULT '[]'"),
    ("relays", "size_limit", "INTEGER NOT NULL DEFAULT 0"),
    # schonendes Hochfahren: 0 = aus, -1 = beginnt, sobald das Relay aktiv wird, sonst Beginn
    ("relays", "warm", "INTEGER NOT NULL DEFAULT 0"),
    ("sessions", "username", "TEXT NOT NULL DEFAULT ''"),     # leer = Haupt-Admin
    ("sessions", "created", "INTEGER NOT NULL DEFAULT 0"),
    ("queue_meta", "counted", "INTEGER NOT NULL DEFAULT 0"),
    ("queue_meta", "sender", "TEXT NOT NULL DEFAULT ''"),
    # Ablehnungen mit Grund und Dienst (Port 25/587); alte Zeilen: backfill_rejections
    ("deliveries", "reason", "TEXT NOT NULL DEFAULT ''"),
    ("deliveries", "service", "TEXT NOT NULL DEFAULT ''"),
]
INDEXES = """
CREATE INDEX IF NOT EXISTS deliveries_ts_rs ON deliveries(ts, relay_id, status);
CREATE INDEX IF NOT EXISTS deliveries_relay_err ON deliveries(relay_id) WHERE status!='sent';
CREATE INDEX IF NOT EXISTS deliveries_rejected ON deliveries(client, ts) WHERE status='rejected';
CREATE INDEX IF NOT EXISTS deliveries_rejected_ts ON deliveries(ts) WHERE status='rejected';
"""


class DB:
    def __init__(self, path: str):
        if path != ":memory:":
            # Passwort-Hashes, Sitzungen, Adressen: nur für root lesbar
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            os.chmod(os.path.dirname(path), 0o700)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        for table, col, decl in MIGRATIONS:
            if col not in {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        self.conn.executescript(INDEXES)
        from .logparse import backfill_rejections
        backfill_rejections(self)
        from .history import backfill
        backfill(self)
        for k, v in DEFAULT_SETTINGS.items():
            self.conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
        if path != ":memory:":
            for f in (path, path + "-wal", path + "-shm"):
                if os.path.exists(f):
                    os.chmod(f, 0o600)

    def q(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchone()

    def x(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args)

    @contextmanager
    def tx(self):
        with self.lock:
            if self.conn.in_transaction:
                yield self
                return
            self.conn.execute("BEGIN")
            try:
                yield self
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                try:
                    self.conn.execute("COMMIT")
                except BaseException:
                    # sonst liefen alle folgenden tx() in der toten Transaktion mit
                    if self.conn.in_transaction:
                        self.conn.execute("ROLLBACK")
                    raise

    # --- settings ---
    def get(self, key, default=""):
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default

    def get_int(self, key, default=0):
        try:
            return int(self.get(key, str(default)))
        except ValueError:
            return default

    def set(self, key, value):
        self.x("INSERT INTO settings(key,value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def audit(self, actor, action, detail=""):
        self.x("INSERT INTO audit(ts,actor,action,detail) VALUES(?,?,?,?)",
               (int(time.time()), actor, action, detail))

    def relays(self):
        out = []
        for r in self.q("SELECT * FROM relays ORDER BY id"):
            d = dict(r)
            d["dnsbl_listed"] = json.loads(d["dnsbl_listed"] or "[]")
            d["dnsbl_ignore"] = json.loads(d["dnsbl_ignore"] or "[]")
            out.append(d)
        return out
