"""Dashboard-Login: ein Admin, Argon2-Hash, Sitzungen in der DB, Bremse gegen Durchprobieren."""
import hashlib
import secrets
import threading
import time

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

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
    if len(password) < 10:
        raise ValueError("Passwort muss mindestens 10 Zeichen haben")
    db.set("admin_hash", _ph.hash(password))
    db.x("DELETE FROM sessions")


def has_admin_password(db) -> bool:
    return bool(db.get("admin_hash"))


def verify_admin(db, password: str) -> bool:
    h = db.get("admin_hash")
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


def create_session(db) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.x("INSERT INTO sessions(token, expires, created) VALUES(?,?,?)",
         (_digest(token), now + SESSION_TTL, now))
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


def drop_session(db, token: str | None):
    if token:
        db.x("DELETE FROM sessions WHERE token=?", (_digest(token),))
