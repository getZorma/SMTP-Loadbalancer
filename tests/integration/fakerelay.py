#!/usr/bin/env python3
"""Mini-SMTP-Senken für den Integrationstest (nur stdlib).

    fakerelay.py --control 2699 2601 2602 127.0.0.13:2603 127.0.0.14:2604 [--size 2603=20971520]

Jeder Port (optional mit eigener Loopback-IP) nimmt Mails an und zählt sie. Steuerung per HTTP auf --control:
  GET  /counts                  -> {"2601": {"count": n, "rcpts": [...], "mode": "accept"}, ...}
  POST /mode/<port>/<mode>      mode: accept | down (Port geschlossen, Verbindung abgelehnt)
                                      | close (annehmen und sofort schließen) | tempfail (421)
  POST /reset                   Zähler auf 0
"""
import argparse
import json
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
STATE = {}    # port -> {"count", "rcpts", "mode"}
SERVERS = {}  # port -> TCPServer
HOSTS = {}    # port -> IP
SIZES = {}    # port -> per EHLO angekündigtes SIZE (Standard 104857600)


class SMTPHandler(socketserver.StreamRequestHandler):
    timeout = 30

    def send(self, line):
        self.wfile.write(line.encode() + b"\r\n")
        self.wfile.flush()

    def handle(self):
        port = self.server.server_address[1]
        mode = STATE[port]["mode"]
        if mode == "close":
            return
        if mode == "tempfail":
            self.send("421 fake relay busy")
            return
        self.send(f"220 fake-relay-{port} ESMTP")
        rcpts, mail_from = [], None
        while True:
            raw = self.rfile.readline(65536)
            if not raw:
                return
            cmd = raw.decode("latin-1").rstrip("\r\n")
            verb = cmd[:4].upper()
            if verb in ("EHLO", "HELO"):
                self.send(f"250-fake-relay-{port}\r\n250-8BITMIME\r\n250 SIZE {SIZES.get(port, 104857600)}")
            elif verb == "MAIL":
                mail_from, rcpts = cmd[10:].strip(), []
                self.send("250 ok")
            elif verb == "RCPT":
                rcpts.append(cmd[8:].strip().strip("<>").split(">")[0])
                self.send("250 ok")
            elif verb == "DATA":
                self.send("354 go")
                while True:
                    line = self.rfile.readline(1 << 20)
                    if not line or line in (b".\r\n", b".\n"):
                        break
                with LOCK:
                    STATE[port]["count"] += 1
                    STATE[port]["rcpts"] += rcpts
                    STATE[port]["mails"].append([mail_from, *rcpts])
                self.send(f"250 2.0.0 Ok: queued as F{port}{STATE[port]['count']:06}")
            elif verb == "RSET":
                rcpts = []
                self.send("250 ok")
            elif verb == "NOOP":
                self.send("250 ok")
            elif verb == "QUIT":
                self.send("221 bye")
                return
            else:
                self.send("502 not implemented")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def listen(host, port):
    srv = Server((host, port), SMTPHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    SERVERS[port] = srv


def set_mode(port, mode):
    with LOCK:
        old = STATE[port]["mode"]
        STATE[port]["mode"] = mode
    if mode == "down" and port in SERVERS:
        srv = SERVERS.pop(port)
        srv.shutdown()
        srv.server_close()
    elif mode != "down" and old == "down":
        listen(HOSTS[port], port)


class Control(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/counts":
            with LOCK:
                return self.reply({str(p): dict(s) for p, s in STATE.items()})
        self.reply({"error": "not found"}, 404)

    def do_POST(self):
        parts = self.path.strip("/").split("/")
        if parts == ["reset"]:
            with LOCK:
                for s in STATE.values():
                    s["count"], s["rcpts"], s["mails"] = 0, [], []
            return self.reply({"ok": True})
        if len(parts) == 3 and parts[0] == "mode" and int(parts[1]) in STATE \
                and parts[2] in ("accept", "down", "close", "tempfail"):
            set_mode(int(parts[1]), parts[2])
            return self.reply({"ok": True})
        self.reply({"error": "bad request"}, 400)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--control", type=int, required=True)
    ap.add_argument("--size", action="append", default=[], help="port=bytes (SIZE im EHLO)")
    ap.add_argument("ports", nargs="+", help="[ip:]port")
    a = ap.parse_args()
    for spec in a.size:
        p, _, n = spec.partition("=")
        SIZES[int(p)] = int(n)
    for spec in a.ports:
        host, _, p = spec.rpartition(":")
        p = int(p)
        HOSTS[p] = host or a.host
        STATE[p] = {"count": 0, "rcpts": [], "mails": [], "mode": "accept"}
        listen(HOSTS[p], p)
    ctl = ThreadingHTTPServer(("127.0.0.1", a.control), Control)
    print("fakerelay bereit", flush=True)
    ctl.serve_forever()


if __name__ == "__main__":
    main()
