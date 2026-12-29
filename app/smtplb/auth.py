"""Dashboard-Login: Argon2-Hash, Zwei-Faktor (TOTP), Sitzungen in der DB, Bremse gegen Durchprobieren.

Konten: der Haupt-Admin (Schlüssel "", Name in den Einstellungen, Passwort über setup.sh rücksetzbar)
und beliebig viele weitere in dash_users (Rolle admin oder viewer)."""
import base64
import hashlib
import hmac
import json
import secrets
import struct
import threading
import time

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

ROLES = ("admin", "viewer")
MIN_PASSWORD = 10

SESSION_TTL = 12 * 3600          # gleitend
SESSION_MAX = 7 * 86400          # absolut, ab Anmeldung
MAX_FAILS = 5
FAIL_WINDOW = 600
MAX_PARALLEL_VERIFY = 2          # Argon2 braucht je Prüfung 64 MiB

_ph = PasswordHasher()
_fails: dict[str, list[float]] = {}
_lock = threading.Lock()
_verify_slots = threading.BoundedSemaphore(MAX_PARALLEL_VERIFY)


def set_admin_password(db, password: str):
    db.set("admin_hash", hash_password(password))
    db.x("DELETE FROM sessions WHERE username=''")


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Passwort muss mindestens {MIN_PASSWORD} Zeichen haben")
    return _ph.hash(password)


# ---------- Konten ----------
_FIELDS = {"hash": "admin_hash", "totp": "admin_totp", "totp_pending": "admin_totp_pending",
           "totp_step": "admin_totp_step", "codes": "admin_totp_codes"}


def find(db, admin_user: str, name: str) -> str | None:
    """Anmeldename -> Kontoschlüssel"""
    if name == admin_user:
        return ""
    row = db.one("SELECT username FROM dash_users WHERE username=?", (name.strip().lower(),))
    return row["username"] if row else None


def account(db, key: str) -> dict | None:
    if key == "":
        a = {f: db.get(s) for f, s in _FIELDS.items()}
        a["role"] = "admin"
    else:
        row = db.one("SELECT * FROM dash_users WHERE username=?", (key,))
        if not row:
            return None
        a = dict(row)
    a["totp_step"], a["codes"] = int(a["totp_step"] or 0), json.loads(a["codes"] or "[]")
    return a


def update(db, key: str, **fields):
    for f, v in fields.items():
        v = json.dumps(v) if f == "codes" else v
        if key == "":
            db.set(_FIELDS[f], v)
        else:
            assert f in (*_FIELDS, "role")
            db.x(f"UPDATE dash_users SET {f}=? WHERE username=?", (v, key))


def set_password(db, key: str, password: str):
    if key == "":
        return set_admin_password(db, password)
    update(db, key, hash=hash_password(password))
    db.x("DELETE FROM sessions WHERE username=?", (key,))


# ---------- Zwei-Faktor (TOTP, RFC 6238: SHA-1, 6 Ziffern, 30 s) ----------
def totp(secret: str, step: int) -> str:
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    o = mac[-1] & 15
    return f"{(struct.unpack('>I', mac[o:o + 4])[0] & 0x7FFFFFFF) % 10**6:06}"


def _match_totp(secret: str, code: str, after: int) -> int | None:
    """-> Zeitschritt des Codes (eine Stufe Abweichung erlaubt); jeder Code gilt nur einmal"""
    now = int(time.time()) // 30
    return next((s for s in (now, now - 1, now + 1) if s > after and hmac.compare_digest(totp(secret, s), code)), None)


def begin_totp(db, key: str) -> str:
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    update(db, key, totp_pending=secret)
    return secret


def enable_totp(db, key: str, code: str) -> list[str] | None:
    """Bestätigt die Einrichtung -> Ersatzcodes (nur jetzt im Klartext)"""
    with db.tx():
        a = account(db, key)
        step = _match_totp(a["totp_pending"], _clean(code), 0) if a["totp_pending"] else None
        if step is None:
            return None
        codes = [base64.b32encode(secrets.token_bytes(5)).decode().lower() for _ in range(8)]
        update(db, key, totp=a["totp_pending"], totp_pending="", totp_step=step, codes=[_digest(c) for c in codes])
    return codes


def disable_totp(db, key: str):
    update(db, key, totp="", totp_pending="", totp_step=0, codes=[])


def _clean(code) -> str:
    return "".join(c for c in str(code) if c.isascii() and c.isalnum()).lower()


def check_second(db, key: str, code: str) -> bool:
    """Code aus der App oder ein noch nicht benutzter Ersatzcode"""
    code = _clean(code)
    with db.tx():
        a = account(db, key)
        if len(code) == 6:
            step = _match_totp(a["totp"], code, a["totp_step"])
            if step is not None:
                update(db, key, totp_step=step)
                return True
        d = _digest(code)
        if d in a["codes"]:
            update(db, key, codes=[c for c in a["codes"] if c != d])
            return True
    return False


def has_admin_password(db) -> bool:
    return bool(db.get("admin_hash"))


def verify(db, key: str | None, password: str) -> bool:
    """Unbekanntes Konto (None): trotzdem rechnen, die Antwortzeit verrät sonst vorhandene Namen"""
    a = account(db, key) if key else None
    ok = verify_admin(db, password, a["hash"] if a else None)
    return ok and key is not None


def verify_admin(db, password: str, h: str | None = None) -> bool:
    h = h or db.get("admin_hash")
    if not h:
        return False
    with _verify_slots:
        try:
            return _ph.verify(h, password)
        except (Argon2Error, InvalidHashError):
            return False


def _recent(ip: str, now: float) -> list[float]:
    recent = [t for t in _fails.get(ip, []) if now - t < FAIL_WINDOW]
    if recent:
        _fails[ip] = recent
    else:
        _fails.pop(ip, None)
    return recent


def locked(ip: str) -> bool:
    with _lock:
        return len(_recent(ip, time.time())) >= MAX_FAILS


def begin_attempt(ip: str) -> bool:
    """Zählt den Versuch *vor* der Passwortprüfung als Fehlversuch (clear_fails nach Erfolg).
    So kommen auch parallele Anfragen nie über MAX_FAILS Versuche hinaus. -> False = gesperrt"""
    now = time.time()
    with _lock:
        if len(_recent(ip, now)) >= MAX_FAILS:
            return False
        _fails.setdefault(ip, []).append(now)
        return True


def note_fail(ip: str):
    with _lock:
        _fails.setdefault(ip, []).append(time.time())


def clear_fails(ip: str):
    with _lock:
        _fails.pop(ip, None)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db, key: str = "") -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.x("INSERT INTO sessions(token, expires, created, username) VALUES(?,?,?,?)",
         (_digest(token), now + SESSION_TTL, now, key))
    return token


def check_session(db, token: str | None) -> bool:
    if not token:
        return False
    now = int(time.time())
    row = db.one("SELECT expires, created FROM sessions WHERE token=?", (_digest(token),))
    if not row or row["expires"] < now:
        return False
    hard = row["created"] + SESSION_MAX
    if hard <= now:
        db.x("DELETE FROM sessions WHERE token=?", (_digest(token),))
        return False
    new = min(now + SESSION_TTL, hard)  # gleitende Verlängerung, höchstens bis SESSION_MAX
    if new - row["expires"] >= 600:
        db.x("UPDATE sessions SET expires=? WHERE token=?", (new, _digest(token)))
    return True


def session_key(db, token: str | None) -> str | None:
    """Konto der gültigen Sitzung (None = nicht angemeldet)"""
    if not check_session(db, token):
        return None
    row = db.one("SELECT username FROM sessions WHERE token=?", (_digest(token),))
    return row["username"] if row else None


def drop_session(db, token: str | None):
    if token:
        db.x("DELETE FROM sessions WHERE token=?", (_digest(token),))
