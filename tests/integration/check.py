#!/usr/bin/env python3
"""Szenario-Prüfungen gegen einen laufenden Container (wird von run.sh gestartet).

Umgebung: CONTAINER, HTTP_PORT, SMTP_PORT, SUBMISSION_PORT, CTL_PORT, RELAY_PORTS (Komma),
ADMIN_PASSWORD.
"""
import http.cookiejar
import json
import os
import smtplib
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
C = os.environ["CONTAINER"]
HTTP = int(os.environ["HTTP_PORT"])
SMTP = int(os.environ["SMTP_PORT"])
SUB = int(os.environ["SUBMISSION_PORT"])
CTL = int(os.environ["CTL_PORT"])
PORTS = [int(p) for p in os.environ["RELAY_PORTS"].split(",")]
PW = os.environ["ADMIN_PASSWORD"]

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
failures = []


# ---------- Hilfen ----------
def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def check(cond, msg):
    if cond:
        log("OK   " + msg)
    else:
        log("FAIL " + msg)
        failures.append(msg)
    return cond


def fatal(msg):
    log("FATAL " + msg)
    sys.exit(1)


def api(method, path, body=None, expect=200):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{HTTP}{path}", data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if method != "GET":
        req.add_header("X-Requested-With", "smtplb")
    try:
        with opener.open(req, timeout=60) as r:
            code, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read()
    if code != expect:
        fatal(f"{method} {path}: HTTP {code} (erwartet {expect}): {raw[:300]!r}")
    return json.loads(raw) if raw else None


def ctl(method, path):
    req = urllib.request.Request(f"http://127.0.0.1:{CTL}{path}", method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def counts():
    return {int(p): s["count"] for p, s in ctl("GET", "/counts").items()}


def send(count, tag, sender="sender@absender-test.example", rcpt_domain="empfaenger-test.example",
         port=None, host="127.0.0.1", extra=(), expect_fail=False):
    cmd = [sys.executable, os.path.join(HERE, "smtpsend.py"), "--host", host,
           "--port", str(port or SMTP), "--count", str(count), "--tag", tag,
           "--sender", sender, "--rcpt-domain", rcpt_domain, *extra]
    if expect_fail:
        cmd.append("--expect-fail")
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    return r.returncode == 0, out


def smtp_try(sender, rcpt, port=None, size=0):
    """Ein Einlieferungsversuch -> (code, text) der ersten Ablehnung bzw. (250, '') bei Annahme."""
    with smtplib.SMTP("127.0.0.1", port or SMTP, local_hostname="client.test", timeout=30) as c:
        c.ehlo()
        opts = [f"SIZE={size}"] if size and c.has_extn("size") else []
        code, msg = c.mail(f"<{sender}>", opts)
        if code != 250:
            return code, msg.decode(errors="replace")
        code, msg = c.rcpt(f"<{rcpt}>")
        if code != 250:
            return code, msg.decode(errors="replace")
        code, msg = c.data(b"Subject: check\r\n\r\nx\r\n")
        return code, msg.decode(errors="replace") if code != 250 else ""


def wait_for(pred, timeout, what, interval=1.0):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(interval)
    log(f"Zeitüberschreitung beim Warten auf: {what}")
    return None


def overview():
    return api("GET", "/api/overview")


def relay_by_port(ov):
    return {r["port"]: r for r in ov["relays"]}


def active_ports(ov):
    return sorted(r["port"] for r in ov["relays"] if r["state"] == "active")


def wait_delivered(base, n, timeout=90):
    """Wartet, bis die Fake-Relays zusammen n Mails mehr als `base` haben."""
    def done():
        c = counts()
        return c if sum(c.values()) - sum(base.values()) >= n else None
    c = wait_for(done, timeout, f"{n} Zustellungen") or counts()
    return {p: c[p] - base.get(p, 0) for p in c}


def docker(*args, check=True):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def transport():
    return docker("exec", C, "postconf", "-h", "transport_maps").stdout.strip()


def queue_count():
    return overview()["queue"]


def local_nonloopback_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None
    finally:
        s.close()


# ---------- Szenario ----------
def main():
    log("Anmeldung")
    api("POST", "/api/login", {"username": "admin", "password": "falsch-falsch"}, expect=401)
    api("POST", "/api/login", {"username": "admin", "password": PW})
    check(api("GET", "/api/me")["authenticated"], "Sitzung aktiv")
    req = urllib.request.Request(f"http://127.0.0.1:{HTTP}/api/check", data=b"{}", method="POST")
    try:
        opener.open(req, timeout=10)
        check(False, "POST ohne X-Requested-With wird abgelehnt")
    except urllib.error.HTTPError as e:
        check(e.code == 403, f"POST ohne X-Requested-With wird abgelehnt (HTTP {e.code})")

    api("PUT", "/api/settings", {"health_interval": 10, "dnsbl_enabled": 0})
    st = api("GET", "/api/settings")
    check(st["health_interval"] == 10, "health_interval = 10 s gesetzt")
    check("zen.spamhaus.org" in st["dnsbl_zones"].split(), "zen.spamhaus.org ist Standard-Blacklist")

    # 1) 2 von 4 aktiv
    ov = wait_for(lambda: (o := overview()) and all(r["health_ts"] for r in o["relays"]) and o, 30,
                  "erste Erreichbarkeitsprüfung") or overview()
    check(len(ov["relays"]) == 4, f"4 Relays angelegt ({len(ov['relays'])})")
    check(ov["target_active"] == 2, f"Ziel: 2 aktiv (target_active={ov['target_active']})")
    act = active_ports(ov)
    check(len(act) == 2, f"2 Relays aktiv: {act}")
    check(sorted(r["state"] for r in ov["relays"]).count("standby") == 2, "2 Relays in Reserve")
    t = transport()
    check(all(f":{p}" in t for p in act) and t.count("smtp:") == 2, f"transport_maps = {t}")

    # 1b) SIZE: Relay 2603 kündigt 20 MiB an -> message_size_limit = kleinstes Limit
    rb = relay_by_port(ov)
    check(rb[2603]["size_limit"] == 20971520 and rb[2601]["size_limit"] == 104857600,
          f"SIZE der Relays erkannt: {[rb[p]['size_limit'] for p in PORTS]}")
    check(ov["message_size_limit"] == 20971520, f"wirksames Größenlimit {ov['message_size_limit']}")
    pc = docker("exec", C, "postconf", "-h", "message_size_limit").stdout.strip()
    check(pc == "20971520", f"main.cf message_size_limit = {pc}")
    code, msg = smtp_try("big@absender-test.example", "x@empfaenger-test.example", size=21 * 1024 * 1024)
    check(code == 552, f"zu große Mail bei der Einlieferung abgelehnt ({code} {msg[:60]})")

    # 1c) Adressen mit < oder > (gefälschte Logfelder) werden abgewiesen, normale/quoted nicht
    code, _ = smtp_try("a@absender-test.example",
                       '"x>, relay=evil[192.0.2.1]:25, delay=1, dsn=2.0.0, status=sent"@empfaenger-test.example')
    check(code == 554, f"Empfänger mit '>' abgelehnt ({code})")
    code, _ = smtp_try('"y>, size=1"@absender-test.example', "b@empfaenger-test.example")
    check(code == 554, f"Absender mit '>' abgelehnt ({code})")
    base0 = counts()
    for s_, r_ in (('"john doe"@absender-test.example', '"jane, doe"@empfaenger-test.example'),
                   ("", "bounce@empfaenger-test.example")):
        code, msg = smtp_try(s_, r_)
        check(code == 250, f"MAIL FROM:<{s_}> / RCPT <{r_}> angenommen ({code} {msg[:60]})")
    wait_delivered(base0, 2)

    # 2) Verteilung über die aktiven Relays
    base = counts()
    ok, out = send(40, "dist")
    check(ok, f"40 Mails über Port {SMTP} eingeliefert ({out})")
    got = wait_delivered(base, 40)
    pre = {p: base[p] for p in PORTS}                       # Zustellungen vor Schritt 2 (aus 1c)
    log(f"Verteilung: {got}")
    check(sum(got.values()) == 40, f"alle 40 Mails zugestellt ({sum(got.values())})")
    check(all(got[p] == 0 for p in PORTS if p not in act), "Reserve-Relays haben nichts bekommen")
    check(all(got[p] >= 5 for p in act), f"beide aktiven Relays benutzt: {[got[p] for p in act]}")
    dist = dict(got)

    # 3) Statistik/Übersicht stimmen mit den Fake-Relays überein
    def stats_ready():
        o = overview()
        return o if o["total_h1"] >= 40 + sum(pre.values()) else None
    ov = wait_for(stats_ready, 30, "Log-Auswertung") or overview()
    rb = relay_by_port(ov)
    check(all(rb[p]["h1"].get("sent", 0) == dist[p] + pre[p] for p in PORTS),
          "overview h1.sent je Relay = " + str({p: rb[p]["h1"].get("sent", 0) for p in PORTS}))
    s = api("GET", "/api/stats?range=24h")
    senders = {x["name"]: x["sent"] for x in s["senders"]}
    rcpts = {x["name"]: x["sent"] for x in s["recipients"]}
    per_relay = {x["name"]: x["sent"] for x in s["relays"]}
    check(senders.get("absender-test.example") == 41 and senders.get("(bounce)") == 1,
          f"stats senders: {senders}")
    check(rcpts.get("empfaenger-test.example") == 42, f"stats recipients: {rcpts}")
    check(all(per_relay.get(rb[p]["label"], 0) == dist[p] + pre[p] for p in PORTS), f"stats relays: {per_relay}")
    check(s["totals"]["sent"] == 42, f"stats totals: {s['totals']}")
    clients = {(x["name"], x["sasl_user"]): x["sent"] for x in s["clients"]}
    check(clients.get(("127.0.0.1", "")) == 42, f"stats clients: {clients}")
    dl = api("GET", "/api/deliveries?limit=5")["items"]
    check(dl and dl[0]["relay"] and dl[0]["status"] == "sent", "deliveries enthält Relay-Namen")

    # 3b) relay_tls: Fake-Relays können kein STARTTLS -> "encrypt" stellt zurück (kein Bounce)
    api("PUT", "/api/settings", {"relay_tls": "encrypt"})
    pc = docker("exec", C, "postconf", "-h", "smtp_tls_security_level").stdout.strip()
    check(pc == "encrypt", f"relay_tls=encrypt -> smtp_tls_security_level = {pc}")
    time.sleep(2)
    base = counts()
    ok, out = send(2, "tlsenc")
    check(ok, "2 Mails mit relay_tls=encrypt eingeliefert")

    def tls_deferred():
        items = api("GET", "/api/deliveries?status=deferred&q=tls+is+required&limit=50")["items"]
        return items if len(items) >= 2 else None
    items = wait_for(tls_deferred, 30, "zurückgestellte Mails wegen TLS")
    check(items is not None and all(i["dsn"].startswith("4.") for i in items),
          f"ohne STARTTLS zurückgestellt (4.x): {[i['dsn'] for i in items or []]}")
    check(sum(counts().values()) == sum(base.values()), "mit encrypt nichts unverschlüsselt zugestellt")
    check(not api("GET", "/api/deliveries?status=bounced&limit=5")["items"], "kein Bounce")
    api("PUT", "/api/settings", {"relay_tls": "may"})
    pc = docker("exec", C, "postconf", "-h", "smtp_tls_security_level").stdout.strip()
    check(pc == "may", f"relay_tls=may -> smtp_tls_security_level = {pc}")
    api("POST", "/api/queue/flush")
    got = wait_delivered(base, 2, timeout=60)
    check(sum(got.values()) == 2, f"mit relay_tls=may zugestellt: {got}")

    # 4) Aktives Relay sperren -> Reserve rückt nach, Mail meidet das gesperrte
    a_port = act[0]
    a_id = rb[a_port]["id"]
    api("POST", f"/api/relays/{a_id}/block", {"reason": "Integrationstest"})
    ov = overview()
    rb = relay_by_port(ov)
    act2 = active_ports(ov)
    check(rb[a_port]["state"] == "blocked", f"Relay {a_port} gesperrt")
    check(len(act2) == 2 and a_port not in act2 and act[1] in act2,
          f"Reserve nachgerückt, das zweite aktive bleibt: {act} -> {act2}")
    check(f":{a_port}" not in transport(), "gesperrtes Relay nicht mehr in transport_maps")
    time.sleep(2)
    base = counts()
    ok, out = send(30, "blk")
    check(ok, "30 Mails eingeliefert")
    got = wait_delivered(base, 30)
    log(f"Verteilung nach Sperre: {got}")
    check(got[a_port] == 0, "gesperrtes Relay bekommt nichts")
    check(sum(got[p] for p in act2) == 30 and all(got[p] > 0 for p in act2),
          f"Mails gehen an die neuen aktiven {act2}")

    # 5) Freigeben -> keine Rotation
    api("POST", f"/api/relays/{a_id}/unblock")
    ov = overview()
    check(active_ports(ov) == act2, f"nach Freigabe bleiben die aktiven: {active_ports(ov)}")
    check(relay_by_port(ov)[a_port]["state"] == "standby", "freigegebenes Relay ist Reserve")

    # 6) Aktives Relay fällt aus -> Fallback sofort, nach Health-Checks ersetzt
    b_port = act2[0]
    ctl("POST", f"/mode/{b_port}/down")
    log(f"Fake-Relay {b_port} gestoppt")
    base = counts()
    ok, out = send(20, "down")
    check(ok, "20 Mails eingeliefert, während das Relay ausgefallen ist")
    got = wait_delivered(base, 20)
    log(f"Verteilung während Ausfall (smtp_fallback_relay): {got}")
    check(sum(got.values()) == 20 and got[b_port] == 0, "alle über andere Relays zugestellt (Fallback)")

    def replaced():
        o = overview()
        r = relay_by_port(o)
        return o if r[b_port]["state"] == "down" and len(active_ports(o)) == 2 else None
    t0 = time.time()
    ov = wait_for(replaced, 75, f"Relay {b_port} als down markiert")
    check(ov is not None, f"Relay {b_port} nach {time.time() - t0:.0f} s als down erkannt")
    ov = ov or overview()
    act3 = active_ports(ov)
    check(b_port not in act3 and len(act3) == 2, f"ersetzt: aktiv jetzt {act3}")
    check(f":{b_port}" not in transport(), "ausgefallenes Relay nicht mehr in transport_maps")
    base = counts()
    ok, _ = send(20, "after")
    got = wait_delivered(base, 20)
    log(f"Verteilung nach Ersatz: {got}")
    check(got[b_port] == 0 and sum(got[p] for p in act3) == 20, "Mails nur an die neuen aktiven")

    ctl("POST", f"/mode/{b_port}/accept")
    ov = wait_for(lambda: (o := overview()) and relay_by_port(o)[b_port]["state"] == "standby" and o,
                  60, f"Relay {b_port} wieder erreichbar")
    check(ov is not None, f"Relay {b_port} wieder erreichbar -> Reserve")
    check(ov is not None and active_ports(ov) == act3, "keine Rotation nach Wiederkehr")

    # 7) Statistik nach allem: Fake-Relay-Zähler == overview je Relay
    total = sum(counts().values())
    ov = wait_for(lambda: (o := overview()) and o["total_h1"] >= total and o, 30, "Log-Auswertung")
    ov = ov or overview()
    c = counts()
    rb = relay_by_port(ov)
    check(all(rb[p]["h1"].get("sent", 0) == c[p] for p in PORTS),
          f"overview je Relay {[rb[p]['h1'].get('sent', 0) for p in PORTS]} == Fake-Relays "
          f"{[c[p] for p in PORTS]}")

    # 8) Port 587: Login
    api("POST", "/api/smtp-users", {"username": "kunde1", "password": "zu-kurz"}, expect=400)
    api("POST", "/api/smtp-users", {"username": "kunde1", "password": "sehr-geheimes-pw-1"})
    check(any(u["username"] == "kunde1" for u in api("GET", "/api/smtp-users")["items"]),
          "SMTP-Benutzer angelegt")
    base = counts()
    ok, out = send(2, "sasl", sender="app@sasl-test.example", port=SUB,
                   extra=["--starttls", "--user", "kunde1", "--password", "sehr-geheimes-pw-1"])
    check(ok, f"Port {SUB}: AUTH PLAIN nach STARTTLS ({out})")
    ok, out = send(1, "sasl", sender="app@sasl-test.example", port=SUB,
                   extra=["--starttls", "--user", "kunde1", "--password", "sehr-geheimes-pw-1",
                          "--mech", "LOGIN"])
    check(ok, f"Port {SUB}: AUTH LOGIN nach STARTTLS ({out})")
    ok, out = send(1, "x", port=SUB, expect_fail=True,
                   extra=["--starttls", "--user", "kunde1", "--password", "falsches-passwort"])
    check(ok, f"Port {SUB}: falsches Passwort abgelehnt ({out})")
    ok, out = send(1, "x", port=SUB, expect_fail=True, extra=["--starttls"])
    check(ok, f"Port {SUB}: ohne Login abgelehnt ({out})")
    got = wait_delivered(base, 3)
    check(sum(got.values()) == 3, "3 authentifizierte Mails zugestellt")

    # 8b) Dovecot stirbt -> wird neu gestartet, Container und Port 25 laufen weiter
    docker("exec", C, "sh", "-c", "kill -9 $(cat /run/dovecot/master.pid)")
    sasl = ["--starttls", "--user", "kunde1", "--password", "sehr-geheimes-pw-1"]
    back = wait_for(lambda: send(1, "dovecot", sender="app@sasl-test.example", port=SUB, extra=sasl)[0],
                    60, "Anmeldung nach Dovecot-Absturz", interval=3)
    check(back is not None, "Dovecot nach Absturz neu gestartet, Anmeldung auf 587 geht wieder")
    check(docker("inspect", "-f", "{{.State.Running}}", C).stdout.strip() == "true",
          "Container läuft nach Dovecot-Absturz weiter")
    check(send(1, "dovecot25")[0], "Port 25 nimmt nach Dovecot-Absturz an")
    wait_delivered(base, 5)
    time.sleep(1.5)   # Dovecot prüft die passwd-Datei höchstens einmal pro Sekunde auf Änderungen
    api("DELETE", "/api/smtp-users/kunde1")
    time.sleep(1.5)
    ok, out = send(1, "x", port=SUB, expect_fail=True,
                   extra=["--starttls", "--user", "kunde1", "--password", "sehr-geheimes-pw-1"])
    check(ok, f"gelöschter Benutzer abgelehnt ({out})")

    def sasl_stats():
        s = api("GET", "/api/stats?range=24h")
        cl = {(x["name"], x["sasl_user"]): x["sent"] for x in s["clients"]}
        return s if cl.get(("127.0.0.1", "kunde1")) == 4 else None
    s = wait_for(sasl_stats, 20, "SASL-Benutzer in der Statistik")
    check(s is not None, "Statistik: Client 127.0.0.1 / kunde1 = 4")
    if s:
        check({x["name"]: x["sent"] for x in s["senders"]}.get("sasl-test.example") == 4,
              "Statistik: Absenderdomain sasl-test.example = 4")

    # 9) Port 25 von nicht freigegebener Adresse
    ip = local_nonloopback_ip()
    if ip:
        ok, out = send(1, "x", host=ip, expect_fail=True)
        check(ok, f"Port {SMTP} von {ip} (nicht in MYNETWORKS) abgelehnt ({out})")
        s = wait_for(lambda: (x := api("GET", "/api/stats?range=24h"))["totals"]["rejected"] >= 1 and x,
                     20, "Ablehnung in der Statistik")
        check(s is not None, "Ablehnung in der Statistik gezählt")
    else:
        log("SKIP keine Nicht-Loopback-Adresse gefunden")

    # 10) Kein Relay verfügbar -> annehmen und zurückstellen; Queue übersteht Neustart
    ids = [r["id"] for r in overview()["relays"]]
    for i in ids:
        api("POST", f"/api/relays/{i}/block", {"reason": "alle weg"})
    check("retry:" in transport(), f"ohne Relay: {transport()}")
    time.sleep(2)
    base = counts()
    q0 = queue_count()  # evtl. liegt noch eine Mail aus einem früheren Schritt in der Queue
    ok, out = send(3, "queued")
    check(ok, f"Mails ohne Relay trotzdem angenommen ({out})")
    q = wait_for(lambda: (n := queue_count()) >= q0 + 3 and n, 20, "Mails in der Warteschlange")
    check(q == q0 + 3, f"3 Mails zurückgestellt (Queue: {q}, vorher {q0})")
    check(sum(counts().values()) == sum(base.values()), "nichts zugestellt")

    log("Container neu starten (docker stop/start)")
    docker("stop", "-t", "30", C)
    code = docker("inspect", "-f", "{{.State.ExitCode}}", C).stdout.strip()
    check(code == "0", f"sauber beendet (Exit {code})")
    docker("start", C)
    if not wait_for(lambda: _healthy(), 60, "API nach Neustart"):
        fatal("Container kommt nach Neustart nicht hoch")
    api("POST", "/api/login", {"username": "admin", "password": PW})
    check(queue_count() == q, "Warteschlange hat den Neustart überstanden")
    for i in ids[:2]:
        api("POST", f"/api/relays/{i}/unblock")
    got = wait_delivered(base, 3, timeout=60)
    check(sum(got.values()) in (3, 3 + q0), f"zurückgestellte Mails nach Freigabe zugestellt: {got}")
    check(wait_for(lambda: queue_count() == 0, 30, "leere Queue") is not None, "Queue leer")

    # 10b) Unsauberer Stopp (docker kill): Container muss wieder starten (alte PID-Dateien)
    api("POST", "/api/smtp-users", {"username": "kunde2", "password": "noch-ein-geheimes-pw"})
    log("docker kill + docker start")
    docker("kill", C)
    docker("start", C)
    if not wait_for(lambda: _healthy(), 60, "API nach docker kill"):
        fatal("Container kommt nach docker kill nicht wieder hoch")
    time.sleep(8)
    st = docker("inspect", "-f", "{{.State.Running}} {{.RestartCount}}", C).stdout.strip()
    check(st.startswith("true") and _healthy(), f"nach docker kill wieder gesund ({st})")
    api("POST", "/api/login", {"username": "admin", "password": PW})
    base = counts()
    ok, out = send(3, "afterkill")
    check(ok, f"nach docker kill: Port {SMTP} nimmt an ({out})")
    ok, out = send(1, "afterkill", sender="app@sasl-test.example", port=SUB,
                   extra=["--starttls", "--user", "kunde2", "--password", "noch-ein-geheimes-pw"])
    check(ok, f"nach docker kill: Anmeldung auf {SUB} (Dovecot) geht ({out})")
    got = wait_delivered(base, 4, timeout=60)
    check(sum(got.values()) == 4, f"nach docker kill zugestellt: {got}")

    # 11) Watchdog: Postfix stirbt -> Container endet mit Fehler
    docker("exec", C, "sh", "-c", "kill -9 $(head -1 /data/spool/pid/master.pid | tr -d ' ')")
    st = wait_for(lambda: docker("inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", C)
                  .stdout.strip().startswith("exited") and
                  docker("inspect", "-f", "{{.State.ExitCode}}", C).stdout.strip(), 40, "Watchdog")
    check(st not in (None, "0"), f"Watchdog beendet Container nach Postfix-Absturz (Exit {st})")

    print()
    if failures:
        log(f"{len(failures)} Prüfung(en) fehlgeschlagen:")
        for f in failures:
            print("  - " + f)
        sys.exit(1)
    log("Alle Prüfungen bestanden")


def _healthy():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{HTTP}/api/health", timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


if __name__ == "__main__":
    main()
