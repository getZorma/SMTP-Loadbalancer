"""SMTP-Erreichbarkeitsprüfung eines Relays (Banner + EHLO)."""
import re
import socket
import threading
import time

MAX_LINES = 50          # mehr Zeilen in Banner/EHLO-Antwort gelten als Fehler
MAX_LINE = 1024
SIZE_RE = re.compile(r"^SIZE(?:\s+(\d+))?\s*$", re.I)


def probe(host: str, port: int, helo: str, timeout: float = 10.0,
          deadline: float | None = None) -> tuple[bool, str, str, int]:
    """-> (ok, meldung, ip, size). size = per EHLO angekündigte Maximalgröße (0 = unbekannt).

    `deadline` (Sekunden, Standard 2*timeout) begrenzt die ganze Prüfung: ein Relay, das
    Zeile für Zeile tröpfelt, hält die Prüfung (und damit health_lock) nicht auf."""
    ip = ""
    total = deadline if deadline is not None else 2 * timeout
    end = time.monotonic() + total
    try:
        with socket.create_connection((host, port), timeout=min(timeout, total)) as s:
            ip = s.getpeername()[0]
            # harte Grenze: nach Ablauf wird die Verbindung von außen geschlossen
            killer = threading.Timer(max(0.0, end - time.monotonic()), _shutdown, (s,))
            killer.daemon = True
            killer.start()
            try:
                f = s.makefile("rwb")

                def reply() -> list[str]:
                    lines = []
                    while len(lines) < MAX_LINES:
                        left = end - time.monotonic()
                        if left <= 0:
                            raise TimeoutError()
                        s.settimeout(min(timeout, left))
                        line = f.readline(MAX_LINE).decode("latin-1").rstrip()
                        if not line:
                            raise OSError("Verbindung geschlossen")
                        lines.append(line)
                        if len(line) < 4 or line[3] != "-":
                            return lines
                    raise OSError(f"Antwort mit mehr als {MAX_LINES} Zeilen")

                banner = reply()[-1]
                if not banner.startswith("220"):
                    return False, banner[:200], ip, 0
                f.write(f"EHLO {helo}\r\n".encode()); f.flush()
                ehlo = reply()
                f.write(b"QUIT\r\n"); f.flush()
                if not ehlo[-1].startswith("250"):
                    return False, ehlo[-1][:200], ip, 0
                return True, "ok", ip, _size(ehlo)
            finally:
                killer.cancel()
    except (OSError, UnicodeError) as e:
        if time.monotonic() >= end - 0.05:
            return False, f"Zeitlimit der Prüfung überschritten ({total:g} s)", ip, 0
        return False, str(e)[:200] or e.__class__.__name__, ip, 0


def _size(ehlo: list[str]) -> int:
    for line in ehlo[1:]:
        m = SIZE_RE.match(line[4:].strip())
        if m:
            return int(m[1] or 0)
    return 0


def _shutdown(s):
    try:
        s.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
