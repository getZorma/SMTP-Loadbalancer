"""Hilfsprozess (Unbound, Dovecot) starten und bei Absturz neu starten."""
import logging
import subprocess
import threading

log = logging.getLogger("smtplb.service")


class Service:
    """Unterklassen liefern name und spawn() (-> Popen oder None)."""
    name = "Dienst"

    def __init__(self, cfg):
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def spawn(self) -> subprocess.Popen | None:
        raise NotImplementedError

    def start(self):
        with self.lock:
            try:
                self.proc = self.spawn()
            except OSError as e:
                log.error("%s nicht startbar: %s", self.name, e)
                self.proc = None

    def running(self) -> bool:
        with self.lock:
            return self.proc is not None and self.proc.poll() is None

    def supervise(self, stop_event):
        backoff = 5
        while not stop_event.wait(backoff):
            if self.running():
                backoff = 5
                continue
            code = self.proc.returncode if self.proc else None
            log.warning("%s läuft nicht (Exit %s) – starte neu", self.name, code)
            self.start()
            backoff = min(backoff * 2, 300)

    def stop(self):
        with self.lock:
            p, self.proc = self.proc, None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
