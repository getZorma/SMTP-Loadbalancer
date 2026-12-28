"""Dovecot läuft nur als Login-Prüfer für Port 587 (SMTP AUTH)."""
import grp
import hashlib
import os
import secrets
import shutil
import subprocess
import threading

from argon2 import PasswordHasher

from .service import Service

BASE_DIR = "/run/dovecot"

CONF = """\
protocols = none
base_dir = {base_dir}
log_path = /dev/stderr
ssl = no
auth_mechanisms = plain login
disable_plaintext_auth = no
auth_username_format = %Lu
passdb {{
  driver = passwd-file
  args = scheme=ARGON2ID username_format=%Lu {passwd}
}}
userdb {{
  driver = static
  args = uid=65534 gid=65534 home=/nonexistent
}}
service auth {{
  unix_listener {socket} {{
    mode = 0660
    user = postfix
    group = postfix
  }}
}}
"""

_SALT = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
# OWASP-Mindestwerte für Argon2id (19 MiB, 2 Durchläufe): passt in das Speicherlimit
# des Dovecot-auth-Prozesses und hält parallele Anmeldungen bezahlbar
_ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)


def hash_password(password: str) -> str:
    """Dovecot-Schema {ARGON2ID}: {ARGON2ID}$argon2id$v=19$m=19456,t=2,p=1$<salt>$<hash>"""
    return "{ARGON2ID}" + _ph.hash(password)


def hash_password_pbkdf2(password: str, rounds: int = 100_000) -> str:
    """Altes Schema {PBKDF2} (bis Version 1.0): $1$<salt>$<rounds>$<hex(pbkdf2-sha1, 20 Byte)>.
    Vorhandene Hashes dieser Form funktionieren weiter (das Schema steht in jedem Hash)."""
    salt = "".join(secrets.choice(_SALT) for _ in range(16))
    key = hashlib.pbkdf2_hmac("sha1", password.encode(), salt.encode(), rounds, 20)
    return f"{{PBKDF2}}$1${salt}${rounds}${key.hex()}"


_write_lock = threading.Lock()


def write_passwd(cfg, db):
    """Die DB ist die Quelle; Dovecots auth-Prozess läuft als Benutzer dovecot und
    braucht Lesezugriff (root:dovecot 0640)."""
    try:
        gid = grp.getgrnam("dovecot").gr_gid
    except KeyError:
        gid = -1
    with _write_lock:
        rows = db.q("SELECT username, hash FROM smtp_users ORDER BY username")
        tmp = cfg.passwd_file + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(fd, "w") as f:
            if gid >= 0 and os.geteuid() == 0:
                os.fchown(f.fileno(), 0, gid)
            for r in rows:
                f.write(f"{r['username']}:{r['hash']}\n")
        os.replace(tmp, cfg.passwd_file)


def start(cfg, db) -> subprocess.Popen:
    os.makedirs(cfg.run_dir, exist_ok=True)
    os.chmod(cfg.run_dir, 0o755)
    write_passwd(cfg, db)
    conf = os.path.join(cfg.run_dir, "dovecot.conf")
    with open(conf, "w") as f:
        f.write(CONF.format(passwd=cfg.passwd_file, socket=cfg.auth_socket, base_dir=BASE_DIR))
    # Nach einem unsauberen Stopp (docker kill, Absturz) liegt sonst noch master.pid im
    # Container-Dateisystem und Dovecot verweigert den Start ("already running").
    # Hier läuft nur dieser eine Dovecot – das Verzeichnis ist immer veraltet.
    shutil.rmtree(BASE_DIR, ignore_errors=True)
    return subprocess.Popen(["dovecot", "-F", "-c", conf])


class Dovecot(Service):
    """Ein Absturz von Dovecot betrifft nur die Anmeldung auf Port 587: neu starten,
    statt den ganzen Container (und Port 25) zu beenden."""
    name = "Dovecot"

    def __init__(self, cfg, db):
        super().__init__(cfg)
        self.db = db

    def spawn(self):
        return start(self.cfg, self.db)
