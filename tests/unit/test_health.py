import socket
import threading
import time

import pytest

from smtplb.health import probe


@pytest.fixture
def server():
    """Mini-SMTP-Server auf 127.0.0.1; script = Liste von Bytes, die nacheinander gesendet werden."""
    started = []

    def make(banner=b"220 mx.test ESMTP\r\n", ehlo=b"250-mx.test\r\n250 PIPELINING\r\n", close_after_banner=False):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        seen = []

        def run():
            try:
                c, _ = srv.accept()
                c.sendall(banner)
                if close_after_banner:
                    c.close()
                    return
                f = c.makefile("rb")
                seen.append(f.readline())
                c.sendall(ehlo)
                seen.append(f.readline())
                c.close()
            except OSError:
                pass
        t = threading.Thread(target=run, daemon=True)
        t.start()
        started.append(srv)
        make.threads.append(t)
        return srv.getsockname()[1], seen
    make.threads = []
    yield make
    for s in started:
        s.close()


def test_probe_ok(server):
    port, seen = server()
    ok, msg, ip, size = probe("127.0.0.1", port, "relay.example.org", timeout=3)
    assert (ok, msg, ip, size) == (True, "ok", "127.0.0.1", 0)
    server.threads[0].join(3)           # Server-Thread zuerst: er liest EHLO und QUIT
    assert seen[0] == b"EHLO relay.example.org\r\n" and seen[1] == b"QUIT\r\n"


def test_probe_uses_only_configured_protocols(server):
    """Postfix mit inet_protocols=ipv6 erreicht ein IPv4-Relay nicht: Es darf nicht als "ok" gelten."""
    port, _ = server()
    ok, msg, _, _ = probe("127.0.0.1", port, "h", timeout=3, protocols="ipv6")
    assert not ok and "nur ipv6" in msg
    assert probe("127.0.0.1", port, "h", timeout=3, protocols="ipv4")[:3] == (True, "ok", "127.0.0.1")
    ok, msg, _, _ = probe("127.0.0.1", 1, "h", timeout=3, protocols="ipv4")      # Port zu
    assert not ok and msg


def test_probe_bad_banner(server):
    port, _ = server(banner=b"554 no service\r\n")
    ok, msg, ip, _ = probe("127.0.0.1", port, "h", timeout=3)
    assert not ok and msg.startswith("554") and ip == "127.0.0.1"


def test_probe_ehlo_rejected(server):
    port, _ = server(ehlo=b"500 what\r\n")
    ok, msg, _, _ = probe("127.0.0.1", port, "h", timeout=3)
    assert not ok and msg.startswith("500")


def test_probe_closed_after_banner(server):
    port, _ = server(close_after_banner=True)
    ok, msg, _, _ = probe("127.0.0.1", port, "h", timeout=3)
    assert not ok and msg


def test_probe_connection_refused():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    ok, msg, ip, _ = probe("127.0.0.1", port, "h", timeout=2)
    assert not ok and msg and ip == ""


def test_probe_unresolvable_host(monkeypatch):
    def boom(*a, **k):
        raise socket.gaierror(-2, "Name or service not known")
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    ok, msg, ip, _ = probe("does-not-exist.invalid", 25, "h", timeout=2)
    assert not ok and msg and ip == ""


@pytest.mark.parametrize("ehlo,want", [
    (b"250-mx.test\r\n250-PIPELINING\r\n250-SIZE 10240000\r\n250 8BITMIME\r\n", 10240000),
    (b"250-mx.test\r\n250 SIZE 52428800\r\n", 52428800),
    (b"250-mx.test\r\n250-size 1000\r\n250 OK\r\n", 1000),
    (b"250-mx.test\r\n250 SIZE\r\n", 0),               # ohne Zahl: kein festes Limit
    (b"250-mx.test\r\n250 SIZE 0\r\n", 0),
    (b"250 mx.test\r\n", 0),
])
def test_probe_parses_size(server, ehlo, want):
    port, _ = server(ehlo=ehlo)
    ok, _, _, size = probe("127.0.0.1", port, "h", timeout=3)
    assert ok and size == want


def dribbler(lines, delay):
    """Server, der endlos (oder `lines` Mal) '220-' Zeilen mit Pause sendet."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def run():
        try:
            c, _ = srv.accept()
            for _ in range(lines):
                c.sendall(b"220-still here\r\n")
                time.sleep(delay)
            c.sendall(b"220 done\r\n")
            time.sleep(5)
            c.close()
        except OSError:
            pass
    threading.Thread(target=run, daemon=True).start()
    return srv


def test_probe_has_absolute_deadline():
    srv = dribbler(10_000, 0.2)          # jede Zeile kommt vor dem Einzel-Timeout
    try:
        t0 = time.monotonic()
        ok, msg, _, _ = probe("127.0.0.1", srv.getsockname()[1], "h", timeout=1, deadline=2)
        assert not ok and "Zeitlimit" in msg
        assert time.monotonic() - t0 < 4
    finally:
        srv.close()


def test_probe_limits_number_of_lines():
    srv = dribbler(200, 0)
    try:
        ok, msg, _, _ = probe("127.0.0.1", srv.getsockname()[1], "h", timeout=3)
        assert not ok and "50 Zeilen" in msg
    finally:
        srv.close()


def test_probe_deadline_also_without_newline():
    """Ein Byte pro 0,5 s ohne Zeilenende: der Watchdog schließt die Verbindung."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def run():
        try:
            c, _ = srv.accept()
            for _ in range(100):
                c.sendall(b"2")
                time.sleep(0.5)
        except OSError:
            pass
    threading.Thread(target=run, daemon=True).start()
    try:
        t0 = time.monotonic()
        ok, msg, _, _ = probe("127.0.0.1", srv.getsockname()[1], "h", timeout=1, deadline=2)
        assert not ok and time.monotonic() - t0 < 4
    finally:
        srv.close()
