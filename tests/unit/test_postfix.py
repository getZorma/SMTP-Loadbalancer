import os
import re
import subprocess

import pytest

from smtplb import postfix as postfix_mod
from smtplb.postfix import MASTER_CF, Postfix, nexthop, render_main_cf


def R(i, host=None, port=25, active=False, blocked=False, healthy=True, size=0):
    return {"id": i, "host": host or f"mx{i}.example.net", "port": port, "active": int(active),
            "blocked": int(blocked), "healthy": int(healthy), "size_limit": size}


def params(text):
    out = {}
    for line in text.splitlines():
        if line and not line.startswith("#") and " = " in line:
            k, v = line.split(" = ", 1)
            out[k] = v
        elif line.endswith(" ="):
            out[line[:-2]] = ""
    return out


def render(cfg, relays):
    return params(render_main_cf(cfg, relays))


def test_nexthop():
    assert nexthop({"host": "mx.example.net", "port": 2525}) == "[mx.example.net]:2525"


def test_active_in_randmap_standby_first_in_fallback(cfg):
    relays = [R(1, active=True), R(2, active=True), R(3), R(4)]
    p = render(cfg, relays)
    assert p["transport_maps"] == "randmap:{smtp:[mx1.example.net]:25, smtp:[mx2.example.net]:25}"
    assert p["smtp_fallback_relay"] == \
        "[mx3.example.net]:25, [mx4.example.net]:25, [mx1.example.net]:25, [mx2.example.net]:25"


def test_blocked_inactive_relays_appear_nowhere(cfg):
    relays = [R(1, active=True), R(2, blocked=True), R(3), R(4, blocked=True)]
    text = render_main_cf(cfg, relays)
    assert "mx2.example.net" not in text and "mx4.example.net" not in text
    p = params(text)
    assert p["transport_maps"] == "randmap:{smtp:[mx1.example.net]:25}"
    assert p["smtp_fallback_relay"] == "[mx3.example.net]:25, [mx1.example.net]:25"


def test_active_blocked_relay_is_used(cfg):
    # selector.plan aktiviert ein (automatisch) gesperrtes Relay nur, wenn kein anderes
    # erreichbar ist – postfix.py vertraut "active" und filtert nicht noch einmal
    p = render(cfg, [R(1, active=True, blocked=True), R(2, blocked=True), R(3, healthy=False)])
    assert p["transport_maps"] == "randmap:{smtp:[mx1.example.net]:25}"
    assert p["smtp_fallback_relay"] == "[mx1.example.net]:25"


def test_unhealthy_standby_excluded_from_fallback_but_unhealthy_active_kept(cfg):
    relays = [R(1, active=True, healthy=False), R(2, healthy=False), R(3)]
    p = render(cfg, relays)
    assert "mx1.example.net" in p["transport_maps"]        # Auswahl entscheidet selector, nicht postfix.py
    assert p["smtp_fallback_relay"] == "[mx3.example.net]:25, [mx1.example.net]:25"
    assert "mx2.example.net" not in render_main_cf(cfg, relays)


def test_no_active_relay_uses_retry_map_and_empty_fallback(cfg):
    p = render(cfg, [R(1), R(2)])
    assert p["transport_maps"] == "static:{retry:4.3.0 Kein Relay verfuegbar}"
    assert p["smtp_fallback_relay"] == ""


def test_all_blocked_and_inactive_uses_retry(cfg):
    p = render(cfg, [R(1, blocked=True), R(2, blocked=True)])
    assert p["transport_maps"].startswith("static:")


@pytest.mark.parametrize("cfg_limit,relays,want", [
    (52428800, [R(1, active=True, size=10485760), R(2, size=20971520)], 10485760),
    (52428800, [R(1, active=True, size=0), R(2)], 52428800),               # unbekannt -> ignoriert
    (52428800, [R(1, active=True, size=104857600)], 52428800),             # größer als konfiguriert
    (52428800, [R(1, active=True), R(2, blocked=True, size=1000)], 52428800),  # gesperrt zählt nicht
    (52428800, [R(1, active=True, blocked=True, size=5000000)], 5000000),  # aktiv trotz Sperre zählt
    (0, [R(1, active=True, size=7000000), R(2)], 7000000),                 # 0 = unbegrenzt konfiguriert
    (0, [R(1, active=True)], 0),
])
def test_message_size_limit_is_minimum_of_relays(cfg, cfg_limit, relays, want):
    cfg.message_size_limit = cfg_limit
    assert render(cfg, relays)["message_size_limit"] == str(want)


@pytest.mark.parametrize("setting,want", [("may", "may"), ("encrypt", "encrypt"), ("verify", "secure"),
                                          ("unsinn", "may")])
def test_relay_tls_level(cfg, setting, want):
    p = params(render_main_cf(cfg, [R(1, active=True)], setting))
    assert p["smtp_tls_security_level"] == want
    assert params(render_main_cf(cfg, [R(1, active=True)]))["smtp_tls_security_level"] == "may"


def test_address_sanity_restrictions(cfg):
    p = render(cfg, [])
    assert p["smtpd_recipient_restrictions"] == \
        f"check_client_access cidr:{cfg.postfix_dir}/blocked_ip, check_sasl_access texthash:{cfg.postfix_dir}/blocked_login, " \
        f"check_sender_access texthash:{cfg.postfix_dir}/blocked_address, " \
        "check_recipient_access regexp:{{/[<>]/ REJECT invalid address}}"
    # Null-Absender <> (Bounces) muss durchgehen
    assert p["smtpd_sender_restrictions"] == \
        "check_sender_access regexp:{{/^<>$$/ DUNNO},{/[<>]/ REJECT invalid address}}"
    assert p["smtpd_relay_restrictions"] == "permit_mynetworks, reject"


def test_master_cf_port25_restricts_clients_but_not_submission():
    out = MASTER_CF.format(smtp_port=25, submission_port=587)
    port25, sub = out.split("587 inet")[0], out.split("587 inet")[1].split("pickup")[0]
    assert "-o smtpd_client_restrictions=permit_mynetworks,reject" in port25
    assert "-o smtpd_client_connection_rate_limit=" in port25
    assert "smtpd_client_restrictions" not in sub and "rate_limit" not in sub


def test_no_relays_at_all(cfg):
    p = render(cfg, [])
    assert p["transport_maps"].startswith("static:") and p["smtp_fallback_relay"] == ""


def test_single_active_no_standby(cfg):
    p = render(cfg, [R(1, active=True)])
    assert p["transport_maps"] == "randmap:{smtp:[mx1.example.net]:25}"
    assert p["smtp_fallback_relay"] == "[mx1.example.net]:25"


def test_custom_port(cfg):
    p = render(cfg, [R(1, port=2525, active=True)])
    assert p["transport_maps"] == "randmap:{smtp:[mx1.example.net]:2525}"


def test_mynetworks_ipv4_and_ipv6(cfg):
    cfg.mynetworks = ["127.0.0.0/8", "10.0.0.0/8", "::1/128", "2001:db8::/32", "fd00:1:2::/48"]
    p = render(cfg, [])
    assert p["mynetworks"] == "127.0.0.0/8 10.0.0.0/8 [::1]/128 [2001:db8::]/32 [fd00:1:2::]/48"


def test_basic_parameters(cfg):
    cfg.inet_protocols = "ipv4"
    cfg.message_size_limit = 1234
    p = render(cfg, [])
    assert p["myhostname"] == "relay.example.org"
    assert p["inet_protocols"] == "ipv4"
    assert p["message_size_limit"] == "1234"
    assert p["queue_directory"] == os.path.join(cfg.data_dir, "spool")
    assert p["maillog_file"] == os.path.join(cfg.data_dir, "log", "mail.log")
    assert p["smtpd_sasl_path"] == os.path.join(cfg.run_dir, "dovecot-auth")
    assert p["mydestination"] == ""
    assert p["smtpd_relay_restrictions"] == "permit_mynetworks, reject"


def test_no_unformatted_placeholders(cfg):
    text = render_main_cf(cfg, [R(1, active=True)])
    assert not re.search(r"\{(spool|log_file|data_dir|hostname|transport|fallback|mynetworks)\}", text)


def test_deterministic(cfg):
    relays = [R(1, active=True), R(2)]
    assert render_main_cf(cfg, relays) == render_main_cf(cfg, [dict(r) for r in relays])


def test_every_line_is_comment_blank_or_assignment(cfg):
    for line in render_main_cf(cfg, [R(1, active=True), R(2)]).splitlines():
        assert not line or line.startswith("#") or re.match(r"^[A-Za-z_0-9]+ =( .*)?$", line), line


def test_master_cf_formats(cfg):
    out = MASTER_CF.format(smtp_port=25, submission_port=587)
    assert out.startswith("# erzeugt")
    assert "25 inet n - n - - smtpd" in out and "587 inet n - n - - smtpd" in out
    assert "{" not in out


# ---------- Postfix.apply / write_master mit tmp-Verzeichnis ----------
@pytest.fixture
def pf(cfg):
    os.makedirs(cfg.postfix_dir)
    return Postfix(cfg)


def test_apply_writes_then_skips_identical(pf, cfg):
    relays = [R(1, active=True)]
    assert pf.apply(relays) is True
    path = os.path.join(cfg.postfix_dir, "main.cf")
    assert open(path).read() == render_main_cf(cfg, relays)
    assert pf.apply(relays) is False
    assert not os.path.exists(path + ".tmp")
    assert pf.apply([R(1, active=True), R(2, active=True)]) is True


class Done:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


@pytest.fixture
def spy(pf, monkeypatch):
    """Fängt Subprozesse und den verzögerten Queue-Flush ab."""
    calls, timers = [], []
    monkeypatch.setattr(pf, "_run", lambda *a, **k: calls.append(a) or Done())

    class FakeTimer:
        def __init__(self, delay, fn):
            timers.append((delay, fn))

        def start(self):
            pass
    monkeypatch.setattr(postfix_mod.threading, "Timer", FakeTimer)
    pf.calls, pf.timers = calls, timers
    return pf


def test_apply_reloads_only_when_started(spy):
    spy.apply([R(1, active=True)])
    assert spy.calls == []
    spy.started = True
    spy.apply([R(1, active=True), R(2, active=True)])
    assert spy.calls == [("postfix", "reload")]
    spy.apply([R(1, active=True), R(2, active=True)])      # unverändert -> kein Reload
    assert len(spy.calls) == 1


def test_apply_schedules_queue_flush_only_when_a_relay_is_added(spy, cfg):
    spy.started = True
    spy.apply([R(1, active=True)])
    assert len(spy.timers) == 1 and spy.timers[0][0] == 2
    assert spy.timers[0][1] == spy._timed_flush
    spy.timers[0][1]()                                      # Flush läuft
    assert spy.calls[-1] == ("postqueue", "-f")
    spy.apply([R(1, active=True)])                          # identisch
    assert len(spy.timers) == 1
    cfg.mynetworks = cfg.mynetworks + ["10.0.0.0/8"]        # Reload, aber gleiche aktive Relays
    spy.apply([R(1, active=True)])
    assert spy.calls[-1] == ("postfix", "reload") and len(spy.timers) == 1
    spy.apply([R(1, active=True), R(2)])                    # nur Standby-Wechsel
    assert len(spy.timers) == 1
    spy.apply([R(1)])                                       # nur entfernt -> kein Flush
    assert len(spy.timers) == 1
    spy.apply([R(2, active=True)])                          # neues aktives Relay
    assert len(spy.timers) == 2
    assert 55 <= spy.timers[1][0] <= 60                     # Mindestabstand zum letzten Flush


def test_at_most_one_pending_flush(spy):
    spy.started = True
    spy.apply([R(1, active=True)])
    spy.apply([R(2, active=True)])
    spy.apply([R(3, active=True)])
    assert len(spy.timers) == 1                             # Timer läuft noch: kein zweiter
    spy.timers[0][1]()
    spy.apply([R(4, active=True)])
    assert len(spy.timers) == 2 and spy.timers[1][0] >= 55


def test_apply_reload_failure_does_not_raise_or_flush_and_is_retried(spy, monkeypatch, cfg):
    rc = [1]
    monkeypatch.setattr(spy, "_run", lambda *a, **k: spy.calls.append(a) or Done(rc[0], "", "boom"))
    spy.started = True
    assert spy.apply([R(1, active=True)]) is True
    assert spy.timers == [] and spy.calls == [("postfix", "reload")]
    # main.cf liegt schon auf der Platte – trotzdem beim nächsten Abgleich erneut laden
    assert open(os.path.join(cfg.postfix_dir, "main.cf")).read() == render_main_cf(cfg, [R(1, active=True)])
    assert spy.apply([R(1, active=True)]) is True
    assert spy.calls == [("postfix", "reload")] * 2
    rc[0] = 0
    spy.apply([R(1, active=True)])
    assert len(spy.calls) == 3 and len(spy.timers) == 1
    assert spy.apply([R(1, active=True)]) is False          # jetzt übernommen
    assert len(spy.calls) == 3


def test_inet_protocols_change_needs_stop_and_start(spy, cfg):
    spy.apply([R(1, active=True)])                          # vor dem Start: nur Datei
    spy.started = True
    cfg.inet_protocols = "ipv4"
    assert spy.apply([R(1, active=True)]) is True
    assert spy.calls == [("postfix", "stop"), ("postfix", "start")]
    assert params(open(os.path.join(cfg.postfix_dir, "main.cf")).read())["inet_protocols"] == "ipv4"
    cfg.hostname = "other.example.org"                      # alles andere: reload genügt
    spy.apply([R(1, active=True)])
    assert spy.calls[2:] == [("postfix", "reload")]
    spy.apply([R(1, active=True)])
    assert len(spy.calls) == 3


def test_inet_protocols_restart_failure_is_retried(spy, monkeypatch, cfg):
    spy.apply([R(1, active=True)])
    spy.started = True
    rc = {"start": 1}
    monkeypatch.setattr(spy, "_run", lambda *a, **k: spy.calls.append(a) or Done(rc.get(a[1], 0), "", "boom"))
    cfg.inet_protocols = "ipv6"
    assert spy.apply([R(1, active=True)]) is True
    assert spy.calls == [("postfix", "stop"), ("postfix", "start")]
    rc["start"] = 0
    spy.apply([R(1, active=True)])                          # gleiche main.cf, aber noch nicht übernommen
    assert spy.calls[2:] == [("postfix", "stop"), ("postfix", "start")]
    spy.apply([R(1, active=True)])
    assert len(spy.calls) == 4


def test_watchdog_waits_while_postfix_restarts(pf, monkeypatch):
    """running() darf während stop + start nicht "tot" melden (sonst beendet der Watchdog den Container)."""
    import threading
    stopped = threading.Event()
    release = threading.Event()
    state = {"up": True}

    def run(*a, **k):
        if a[1] == "stop":
            state["up"] = False
            stopped.set()
            release.wait(5)
        elif a[1] == "start":
            state["up"] = True
        return Done(0 if state["up"] else 1)
    monkeypatch.setattr(pf, "_run", run)
    t = threading.Thread(target=pf.restart)
    t.start()
    stopped.wait(5)
    result = []
    w = threading.Thread(target=lambda: result.append(pf.running()))
    w.start()
    w.join(0.3)
    assert w.is_alive()                                     # wartet auf den Neustart
    release.set()
    t.join(5)
    w.join(5)
    assert result == [True]


def test_queue_error_never_reports_zero(pf, monkeypatch):
    monkeypatch.setattr(pf, "_run", lambda *a, **k: Done(69, "", "postqueue: fatal: Queue report unavailable"))
    q = pf.queue()
    assert q["count"] is None and q["items"] == [] and "unavailable" in q["error"]
    monkeypatch.setattr(pf, "_run", lambda *a, **k: Done(1, "", ""))
    assert pf.queue()["count"] is None and pf.queue()["error"]


def test_queue_count_from_spool_files(pf, cfg):
    assert pf.queue_count() == 0                            # noch kein Spool
    for q, names in {"deferred/A": ["A1", "A2"], "deferred/B": ["B1"], "active": ["X"], "incoming": ["I"],
                     "maildrop": ["M"], "hold": ["H"], "corrupt": ["C"], "pid": ["master.pid"]}.items():
        d = os.path.join(cfg.spool_dir, q)
        os.makedirs(d)
        for n in names:
            open(os.path.join(d, n), "w").close()
    assert pf.queue_count() == 7


def test_queue_count_none_when_unreadable(pf, cfg, monkeypatch):
    os.makedirs(os.path.join(cfg.spool_dir, "deferred"))

    def boom(path, onerror=None):
        onerror(PermissionError(13, "Permission denied", path))
        return iter(())
    monkeypatch.setattr(postfix_mod.os, "walk", boom)
    assert pf.queue_count() is None


def test_queue_reason_masks_addresses(pf, monkeypatch):
    out = ('{"queue_name":"deferred","queue_id":"A","arrival_time":1,"message_size":1,"sender":"a@b.c",'
           '"recipients":[{"address":"x@y.z","delay_reason":"550 <x@y.z>: unknown"}]}')
    monkeypatch.setattr(pf, "_run", lambda *a, **k: Done(0, out))
    assert pf.queue()["items"][0]["reason"] == "550 …@y.z: unknown"


def test_run_timeout_returns_synthetic_result(cfg, monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(a[0], 1)
    monkeypatch.setattr(subprocess, "run", boom)
    pf = Postfix(cfg)
    r = pf._run("postqueue", "-j", check=False)
    assert r.returncode == postfix_mod.TIMEOUT_RC
    with pytest.raises(subprocess.TimeoutExpired):
        pf._run("x", check=True)
    assert pf.queue() == {"count": None, "items": [], "error": "Zeitüberschreitung"}
    assert pf.running() is True            # hängendes `postfix status` gilt als "läuft"


def test_running_false_on_nonzero(pf, monkeypatch):
    monkeypatch.setattr(pf, "_run", lambda *a, **k: Done(1))
    assert pf.running() is False


def test_write_master(pf, cfg):
    cfg.smtp_port, cfg.submission_port = 2525, 2587
    pf.write_master()
    text = open(os.path.join(cfg.postfix_dir, "master.cf")).read()
    assert "2525 inet n - n - - smtpd" in text and "2587 inet n - n - - smtpd" in text


def test_queue_parses_postqueue_json(pf, monkeypatch):
    out = "\n".join([
        '{"queue_name":"deferred","queue_id":"ABC123","arrival_time":1714561202,"message_size":1234,'
        '"sender":"bob@example.com","recipients":[{"address":"a@gmail.com","delay_reason":"conn refused"},'
        '{"address":"b@gmx.de"}]}',
        '{"queue_name":"active","queue_id":"DEF456","arrival_time":1,"message_size":5,"sender":"","recipients":[]}',
        "not json",
    ])

    monkeypatch.setattr(pf, "_run", lambda *a, **k: Done(0, out))
    q = pf.queue(limit=1)
    assert q["count"] == 2 and len(q["items"]) == 1
    it = q["items"][0]
    assert (it["qid"], it["sender_domain"], it["rcpt_domains"], it["reason"]) == \
        ("ABC123", "example.com", ["gmail.com", "gmx.de"], "conn refused")
    assert pf.queue(limit=0) == {"count": 2, "items": []}
    assert pf.queue()["items"][1]["sender_domain"] == "(bounce)"


def test_no_unescaped_macro_dollars(cfg):
    """Ein einzelnes $ in main.cf ist Postfix-Makrosyntax (z. B. in /^<>$/ -> 'empty macro name')."""
    text = render_main_cf(cfg, [R(1, active=True)])
    for m in re.finditer(r"\$(.)", text.replace("$$", "")):
        assert m.group(1) in ("m", "{"), text[max(0, m.start() - 30):m.end() + 10]
    assert "$myhostname" in text and "/^<>$$/" in text


def test_failed_start_forces_restart_even_with_unchanged_main_cf(spy, monkeypatch, cfg):
    """Zurück auf die zuletzt übernommene main.cf: Postfix ist gestoppt und muss trotzdem starten."""
    spy.apply([R(1, active=True)])
    spy.started = True
    rc = {"start": 1}
    monkeypatch.setattr(spy, "_run", lambda *a, **k: spy.calls.append(a) or Done(rc.get(a[1], 0), "", "boom"))
    old, cfg.inet_protocols = cfg.inet_protocols, "ipv6"
    spy.apply([R(1, active=True)])
    assert spy.start_failed is True
    cfg.inet_protocols, rc["start"] = old, 0
    spy.calls.clear()
    assert spy.apply([R(1, active=True)]) is True
    assert spy.calls == [("postfix", "stop"), ("postfix", "start")] and spy.start_failed is False
    assert spy.apply([R(1, active=True)]) is False
