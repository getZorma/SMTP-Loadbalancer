import calendar
import threading
import time

import pytest

from conftest import add_relay
from smtplb import logparse
from smtplb.logparse import Ingest, Tailer, domain_of, parse_line

HOST = "relay"


@pytest.fixture(autouse=True)
def utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def utc_ts(y, mo, d, h=0, mi=0, s=0):
    return calendar.timegm((y, mo, d, h, mi, s))


NOW = utc_ts(2024, 5, 1, 12, 30, 0)
QID = "4Vq9XK3lZ7z1Bn2P"


def sys_line(prog, msg, ts="May  1 12:00:02"):
    return f"{ts} {HOST} postfix/{prog}[1234]: {msg}"


def to_line(qid=QID, to="carol@gmail.com", relay="mx1.example.net[198.51.100.1]:25", dsn="2.0.0",
            status="sent", detail="(250 2.0.0 OK 1714561202 abc - gsmtp)", extra="", ts="May  1 12:00:02"):
    return sys_line("smtp", f"{qid}: to=<{to}>,{extra} relay={relay}, delay=0.62, "
                    f"delays=0.05/0.01/0.31/0.25, dsn={dsn}, status={status} {detail}".rstrip(), ts)


# ---------- domain_of ----------
@pytest.mark.parametrize("addr,want", [
    ("bob@Example.COM", "example.com"), ("a@b@c.org", "c.org"), ("", "(bounce)"),
    ("postmaster", "postmaster"), ("x@", "(unbekannt)"), ("x@.example.com.", "example.com"),
    ("x@" + "a" * 300 + ".com", ("a" * 255)),
])
def test_domain_of(addr, want):
    assert domain_of(addr) == want


# ---------- parse_line: smtpd ----------
class TestSmtpd:
    def test_client_without_sasl(self):
        ev = parse_line(sys_line("smtpd", f"{QID}: client=unknown[192.0.2.10]"), NOW)
        assert ev == {"type": "client", "qid": QID, "client": "192.0.2.10", "sasl_user": ""}

    def test_client_with_sasl(self):
        ev = parse_line(sys_line(
            "smtpd", f"{QID}: client=mail.example.com[203.0.113.7], sasl_method=PLAIN, "
                     "sasl_username=alice@example.com"), NOW)
        assert ev["client"] == "203.0.113.7" and ev["sasl_user"] == "alice@example.com"

    def test_submission_syslog_name(self):
        line = f"May  1 12:00:01 {HOST} postfix/submission/smtpd[99]: {QID}: " \
               "client=host.example[10.1.2.3], sasl_method=LOGIN, sasl_username=bob"
        ev = parse_line(line, NOW)
        assert ev["type"] == "client" and ev["sasl_user"] == "bob" and ev["client"] == "10.1.2.3"

    def test_ipv6_client(self):
        ev = parse_line(sys_line("smtpd", f"{QID}: client=unknown[2001:db8::1]"), NOW)
        assert ev["client"] == "2001:db8::1"

    def test_long_queue_id(self):
        ev = parse_line(sys_line("smtpd", "4Kd8Zv2sXgz1BnYRqXY: client=unknown[1.2.3.4]"), NOW)
        assert ev["qid"] == "4Kd8Zv2sXgz1BnYRqXY"

    def test_short_queue_id(self):
        ev = parse_line(sys_line("smtpd", "A1B2C3D4E5: client=unknown[1.2.3.4]"), NOW)
        assert ev["qid"] == "A1B2C3D4E5"

    def test_sasl_username_does_not_leak_from_later_field(self):
        ev = parse_line(sys_line("smtpd", f"{QID}: client=u[1.2.3.4], sasl_method=PLAIN"), NOW)
        assert ev["sasl_user"] == ""

    def test_noqueue_reject(self):
        ev = parse_line(sys_line(
            "smtpd", "NOQUEUE: reject: RCPT from unknown[192.0.2.99]: 554 5.7.1 <foo@bar.com>: "
                     "Relay access denied; from=<spam@Evil.org> to=<foo@bar.com> proto=ESMTP "
                     "helo=<x.example>", "May  1 12:03:00"), NOW)
        assert ev == {"type": "reject", "ts": utc_ts(2024, 5, 1, 12, 3, 0), "client": "192.0.2.99",
                      "dsn": "5.7.1", "sender_domain": "evil.org", "rcpt_domain": "bar.com",
                      "detail": "554 …@bar.com: Relay access denied",
                      "reason": "not_whitelisted", "service": "smtp", "sasl_user": ""}

    def test_noqueue_reject_empty_sender(self):
        ev = parse_line(sys_line(
            "smtpd", "NOQUEUE: reject: RCPT from u[1.2.3.4]: 550 5.1.1 <x@y.org>: Recipient address "
                     "rejected: User unknown; from=<> to=<x@y.org> proto=ESMTP"), NOW)
        assert ev["sender_domain"] == "(bounce)" and ev["rcpt_domain"] == "y.org"

    def test_noqueue_reject_in_submission(self):
        line = (f"May  1 12:00:00 {HOST} postfix/submission/smtpd[7]: NOQUEUE: reject: RCPT from "
                "u[1.2.3.4]: 554 5.7.1 <a@b.c>: Relay access denied; from=<d@e.f> to=<a@b.c> proto=ESMTP")
        assert parse_line(line, NOW)["type"] == "reject"

    def test_reject_without_from_is_not_a_bounce(self):
        ev = parse_line(sys_line(
            "smtpd", "NOQUEUE: reject: CONNECT from unknown[1.2.3.4]: 450 4.7.1 Client host "
                     "rejected: cannot find your hostname; proto=SMTP"), NOW)
        assert ev["type"] == "reject"
        assert ev["sender_domain"] == "(unbekannt)"

    def test_reject_without_to(self):
        ev = parse_line(sys_line(
            "smtpd", "NOQUEUE: reject: MAIL from u[1.2.3.4]: 553 5.7.1 <a@b.c>: Sender address "
                     "rejected: not logged in; from=<a@b.c> proto=ESMTP"), NOW)
        assert ev["rcpt_domain"] == "(unbekannt)" and ev["sender_domain"] == "b.c"

    def test_reject_detail_truncated(self):
        ev = parse_line(sys_line("smtpd", "NOQUEUE: reject: RCPT from u[1.2.3.4]: 554 5.7.1 "
                                          + "x" * 500 + "; from=<a@b.c> to=<d@e.f>"), NOW)
        assert len(ev["detail"]) == 300

    @pytest.mark.parametrize("msg", [
        "connect from unknown[1.2.3.4]", "disconnect from unknown[1.2.3.4] ehlo=1 quit=1 commands=2",
        "warning: hostname x does not resolve to address 1.2.3.4",
        f"{QID}: message-id=<abc@example.com>", "lost connection after CONNECT from u[1.2.3.4]",
        "improper command pipelining after EHLO from u[1.2.3.4]: x",
    ])
    def test_other_smtpd_lines_ignored(self, msg):
        assert parse_line(sys_line("smtpd", msg), NOW) is None


# ---------- parse_line: qmgr / smtp ----------
class TestQmgrAndSmtp:
    def test_from(self):
        ev = parse_line(sys_line("qmgr", f"{QID}: from=<bob@Example.COM>, size=1234, nrcpt=1 (queue active)"), NOW)
        assert ev == {"type": "from", "qid": QID, "sender_domain": "example.com",
                      "sender": "bob@example.com", "size": 1234, "nrcpt": 1, "ts": ev["ts"]}

    def test_from_empty_sender(self):
        ev = parse_line(sys_line("qmgr", f"{QID}: from=<>, size=2000, nrcpt=1 (queue active)"), NOW)
        assert ev["sender_domain"] == "(bounce)" and ev["size"] == 2000

    def test_qmgr_expired_line(self):
        ev = parse_line(sys_line("qmgr", f"{QID}: from=<a@B.c>, status=expired, returned to sender",
                                 "May  1 12:03:00"), NOW)
        assert ev == {"type": "expired", "ts": utc_ts(2024, 5, 1, 12, 3, 0), "qid": QID, "sender_domain": "b.c",
                      "sender": "a@b.c"}

    def test_removed(self):
        assert parse_line(sys_line("qmgr", f"{QID}: removed"), NOW) == {"type": "removed", "qid": QID}

    def test_removed_by_postsuper(self):
        assert parse_line(sys_line("postsuper", f"{QID}: removed"), NOW) == {"type": "removed", "qid": QID}

    def test_postsuper_summary_ignored(self):
        assert parse_line(sys_line("postsuper", "Deleted: 1 message"), NOW) is None

    def test_sent(self):
        ev = parse_line(to_line(), NOW)
        assert ev == {"type": "delivery", "ts": utc_ts(2024, 5, 1, 12, 0, 2), "qid": QID,
                      "rcpt_domain": "gmail.com", "rcpt": "carol@gmail.com", "status": "sent", "dsn": "2.0.0", "delay": 0.62,
                      "detail": "250 2.0.0 OK 1714561202 abc - gsmtp", "relay_host": "mx1.example.net",
                      "relay_ip": "198.51.100.1", "relay_port": 25}

    def test_deferred_with_nested_parentheses(self):
        ev = parse_line(to_line(status="deferred", dsn="4.7.0", detail=(
            "(host mx1.example.net[198.51.100.1] said: 421 4.7.0 Try again later (in reply to RCPT TO command))")), NOW)
        assert ev["status"] == "deferred" and ev["dsn"] == "4.7.0"
        assert ev["detail"].endswith("(in reply to RCPT TO command)")
        assert ev["detail"].startswith("host mx1.example.net[198.51.100.1] said")

    def test_bounced(self):
        ev = parse_line(to_line(status="bounced", dsn="5.1.1", detail=(
            "(host g[1.2.3.4] said: 550-5.1.1 The email account does not exist (in reply to RCPT TO command))")), NOW)
        assert ev["status"] == "bounced" and ev["dsn"] == "5.1.1"

    def test_expired_counts_as_bounced(self):
        ev = parse_line(to_line(status="expired", dsn="4.4.7", detail="(delivery time expired)"), NOW)
        assert ev["status"] == "bounced"

    def test_unknown_status_ignored(self):
        assert parse_line(to_line(status="SOFTBOUNCE"), NOW) is None

    def test_relay_none(self):
        line = sys_line("smtp", f"{QID}: to=<x@y.org>, relay=none, delay=0.1, delays=0.05/0.01/0/0, "
                                "dsn=4.4.1, status=deferred (connect to mx[1.2.3.4]:25: Connection refused)")
        ev = parse_line(line, NOW)
        assert (ev["relay_host"], ev["relay_ip"], ev["relay_port"]) == ("", "", 0)
        assert ev["status"] == "deferred" and ev["rcpt_domain"] == "y.org"

    def test_error_transport_retry_line(self):
        # static:{retry:...} -> postfix/error
        line = sys_line("error", f"{QID}: to=<x@y.org>, relay=none, delay=0.1, delays=0.1/0/0/0, "
                                 "dsn=4.3.0, status=deferred (Kein Relay verfuegbar)")
        ev = parse_line(line, NOW)
        assert ev["status"] == "deferred" and ev["relay_port"] == 0

    def test_orig_to(self):
        ev = parse_line(to_line(to="real@dest.com", extra=" orig_to=<alias@dest.com>,"), NOW)
        assert ev["rcpt_domain"] == "dest.com" and ev["status"] == "sent"

    def test_status_without_detail(self):
        line = sys_line("smtp", f"{QID}: to=<x@y.org>, relay=m[1.2.3.4]:25, delay=1, delays=1/0/0/0, dsn=2.0.0, status=sent")
        assert parse_line(line, NOW)["detail"] == ""

    def test_integer_delay(self):
        ev = parse_line(sys_line("smtp", f"{QID}: to=<x@y.org>, relay=m[1.2.3.4]:25, delay=30, "
                                         "delays=0.1/0/30/0, dsn=2.0.0, status=sent (ok)"), NOW)
        assert ev["delay"] == 30.0

    def test_relay_host_lowercased_and_port(self):
        ev = parse_line(to_line(relay="MX1.Example.NET[198.51.100.1]:2525"), NOW)
        assert ev["relay_host"] == "mx1.example.net" and ev["relay_port"] == 2525

    def test_ipv6_relay(self):
        ev = parse_line(to_line(relay="mx6.example.net[2001:db8::5]:25"), NOW)
        assert ev["relay_ip"] == "2001:db8::5" and ev["relay_host"] == "mx6.example.net"

    def test_long_queue_id_in_delivery(self):
        ev = parse_line(to_line(qid="4Kd8Zv2sXgz1BnYRqXY"), NOW)
        assert ev["qid"] == "4Kd8Zv2sXgz1BnYRqXY"

    def test_detail_truncated(self):
        ev = parse_line(to_line(status="deferred", detail="(" + "x" * 600 + ")"), NOW)
        assert len(ev["detail"]) == 300

    def test_trailing_newline_ok(self):
        assert parse_line(to_line() + "\n", NOW)["type"] == "delivery"


@pytest.mark.parametrize("line", [
    "", "\n", "garbage", "May  1 12:00:00 relay sshd[1]: Accepted publickey for root",
    "May  1 12:00:00 relay postfix/smtp[5]: connect to mx[1.2.3.4]:25: Connection timed out",
    "May  1 12:00:00 relay postfix/smtp[5]: " + QID + ": host mx[1.2.3.4] said: 421 busy",
    "May  1 12:00:00 relay postfix/cleanup[5]: " + QID + ": message-id=<a@b>",
    "May  1 12:00:00 relay postfix/master[1]: daemon started -- version 3.7.11, configuration /etc/postfix",
    "May  1 12:00:00 relay postfix/smtp[5]: " + QID + ": to=<x@y>, relay=m[1.2.3.4]:25, status=sent",
    "\x00\x01\x02", "postfix/smtpd[1]: " + QID + ": client=u[1.2.3.4]",
])
def test_garbage_and_irrelevant_lines(line):
    assert parse_line(line, NOW) is None


# ---------- Zeitstempel ----------
class TestTimestamps:
    def test_syslog_format(self):
        ev = parse_line(to_line(ts="May  1 12:00:02"), NOW)
        assert ev["ts"] == utc_ts(2024, 5, 1, 12, 0, 2)

    def test_double_digit_day(self):
        ev = parse_line(to_line(ts="May 21 12:00:02"), utc_ts(2024, 5, 22))
        assert ev["ts"] == utc_ts(2024, 5, 21, 12, 0, 2)

    def test_iso_with_microseconds_and_offset(self):
        ev = parse_line(to_line(ts="2024-05-01T12:00:02.123456+02:00"), NOW)
        assert ev["ts"] == utc_ts(2024, 5, 1, 10, 0, 2)

    def test_iso_utc(self):
        ev = parse_line(to_line(ts="2024-05-01T12:00:02+00:00"), NOW)
        assert ev["ts"] == utc_ts(2024, 5, 1, 12, 0, 2)

    def test_iso_z_suffix(self):
        ev = parse_line(to_line(ts="2024-05-01T12:00:02Z"), NOW)
        assert ev["ts"] == utc_ts(2024, 5, 1, 12, 0, 2)

    def test_iso_garbage_falls_back_to_now(self):
        ev = parse_line(to_line(ts="2024-99-99T99:99:99"), NOW)
        assert ev is not None and ev["ts"] == NOW

    def test_year_rollover_december_line_read_in_january(self):
        now = utc_ts(2025, 1, 1, 0, 5, 0)
        ev = parse_line(to_line(ts="Dec 31 23:59:59"), now)
        assert ev["ts"] == utc_ts(2024, 12, 31, 23, 59, 59)

    def test_no_rollover_within_same_year(self):
        now = utc_ts(2025, 1, 2, 0, 5, 0)
        ev = parse_line(to_line(ts="Jan  1 23:59:59"), now)
        assert ev["ts"] == utc_ts(2025, 1, 1, 23, 59, 59)

    def test_slightly_future_line_stays_in_current_year(self):
        now = utc_ts(2024, 3, 10, 12, 0, 0)
        ev = parse_line(to_line(ts="Mar 10 13:00:00"), now)
        assert ev["ts"] == utc_ts(2024, 3, 10, 13, 0, 0)

    def test_reject_ts_also_parsed(self):
        now = utc_ts(2025, 1, 1, 0, 5, 0)
        ev = parse_line(sys_line("smtpd", "NOQUEUE: reject: RCPT from u[1.2.3.4]: 554 5.7.1 x; from=<a@b.c> to=<d@e.f>",
                                 "Dec 31 23:59:59"), now)
        assert ev["ts"] == utc_ts(2024, 12, 31, 23, 59, 59)

    def test_syslog_uses_local_timezone(self, monkeypatch):
        monkeypatch.setenv("TZ", "CET-1")      # UTC+1 ohne Zeitzonen-Datenbank
        time.tzset()
        ev = parse_line(to_line(ts="May  1 12:00:02"), NOW)
        assert ev["ts"] == utc_ts(2024, 5, 1, 11, 0, 2)

    def test_feb_29_line_in_non_leap_year_does_not_crash(self):
        now = utc_ts(2025, 3, 2, 12)
        # mktime normalisiert; wichtig ist nur: keine Exception, Zahl kommt zurück
        ev = parse_line(to_line(ts="Feb 29 12:00:00"), now)
        assert isinstance(ev["ts"], int)


# ---------- Ingest ----------
@pytest.fixture
def ing(db):
    add_relay(db, "mx1.example.net")                                    # id 1
    add_relay(db, "mx2.example.net", last_ip="198.51.100.2")            # id 2
    add_relay(db, "mx3.example.net", 2525)                              # id 3
    add_relay(db, "203.0.113.50")                                       # id 4, Relay per IP
    return Ingest(db)


def flow(qid=QID, sasl="alice@example.com", client="192.0.2.10", size=1234, sender="bob@example.com",
         relay="mx1.example.net[198.51.100.1]:25", status="sent", dsn="2.0.0", to="carol@gmail.com",
         ts="May  1 12:00:02", removed=True):
    csasl = f", sasl_method=PLAIN, sasl_username={sasl}" if sasl else ""
    lines = [sys_line("smtpd", f"{qid}: client=unknown[{client}]{csasl}", ts),
             sys_line("qmgr", f"{qid}: from=<{sender}>, size={size}, nrcpt=1 (queue active)", ts),
             to_line(qid, to, relay, dsn, status, "(250 ok)" if status == "sent" else "(try later)", ts=ts)]
    if removed:
        lines.append(sys_line("qmgr", f"{qid}: removed", ts))
    return lines


HOUR = utc_ts(2024, 5, 1, 12)


class TestIngest:
    def test_end_to_end_sent(self, ing, db):
        assert ing.process(flow(), NOW) == 1
        d = db.one("SELECT * FROM deliveries")
        assert (d["ts"], d["qid"], d["sender_domain"], d["rcpt_domain"], d["relay_id"], d["status"],
                d["dsn"], d["size"], d["client"], d["sasl_user"]) == \
            (utc_ts(2024, 5, 1, 12, 0, 2), QID, "example.com", "gmail.com", 1, "sent", "2.0.0", 1234,
             "192.0.2.10", "alice@example.com")
        a = db.one("SELECT * FROM agg_hour")
        assert (a["hour"], a["relay_id"], a["sender_domain"], a["rcpt_domain"], a["status"], a["count"],
                a["bytes"]) == (HOUR, 1, "example.com", "gmail.com", "sent", 1, 1234)
        c = db.one("SELECT * FROM agg_client")
        assert (c["hour"], c["client"], c["sasl_user"], c["status"], c["count"]) == \
            (HOUR, "192.0.2.10", "alice@example.com", "sent", 1)
        assert db.q("SELECT * FROM queue_meta") == []   # removed

    def test_aggregates_increment(self, ing, db):
        for i in range(3):
            ing.process(flow(qid=f"QID00000{i}"), NOW)
        a = db.one("SELECT * FROM agg_hour")
        assert (a["count"], a["bytes"]) == (3, 3 * 1234)
        assert db.one("SELECT count FROM agg_client")["count"] == 3
        assert db.one("SELECT COUNT(*) c FROM deliveries")["c"] == 3

    def test_aggregates_increment_across_process_calls_and_hours(self, ing, db):
        ing.process(flow(qid="AAAAAA01"), NOW)
        ing.process(flow(qid="AAAAAA02"), NOW)
        ing.process(flow(qid="AAAAAA03", ts="May  1 13:00:00"), NOW)
        rows = db.q("SELECT hour, count FROM agg_hour ORDER BY hour")
        assert [(r["hour"], r["count"]) for r in rows] == [(HOUR, 2), (HOUR + 3600, 1)]

    def test_bytes_only_for_sent(self, ing, db):
        ing.process(flow(qid="AAAAAA01", status="deferred", dsn="4.2.0"), NOW)
        ing.process(flow(qid="AAAAAA02", status="bounced", dsn="5.1.1"), NOW)
        ing.process(flow(qid="AAAAAA03", status="sent"), NOW)
        rows = {r["status"]: (r["count"], r["bytes"]) for r in db.q("SELECT * FROM agg_hour")}
        assert rows == {"deferred": (1, 0), "bounced": (1, 0), "sent": (1, 1234)}
        assert {r["status"]: r["size"] for r in db.q("SELECT status, size FROM deliveries")} == \
            {"deferred": 0, "bounced": 0, "sent": 1234}

    def test_deferred_then_sent_same_queue_id_keeps_metadata_until_removed(self, ing, db):
        lines = flow(status="deferred", dsn="4.2.0", removed=False)
        lines += [to_line(QID, "carol@gmail.com", ts="May  1 12:05:00"), sys_line("qmgr", f"{QID}: removed")]
        ing.process(lines, NOW)
        rows = db.q("SELECT status, size, sender_domain FROM deliveries ORDER BY id")
        assert [(r["status"], r["size"], r["sender_domain"]) for r in rows] == \
            [("deferred", 0, "example.com"), ("sent", 1234, "example.com")]

    def test_metadata_joined_across_batches(self, ing, db):
        lines = flow(removed=False)
        ing.process(lines[:2], NOW)
        assert db.one("SELECT * FROM queue_meta")["client"] == "192.0.2.10"
        ing.process(lines[2:], NOW)
        assert db.one("SELECT sender_domain, client FROM deliveries")["sender_domain"] == "example.com"

    def test_metadata_joined_when_from_arrives_before_client(self, ing, db):
        l = flow(removed=False)
        ing.process([l[1], l[0], l[2]], NOW)
        d = db.one("SELECT * FROM deliveries")
        assert (d["sender_domain"], d["client"], d["sasl_user"], d["size"]) == \
            ("example.com", "192.0.2.10", "alice@example.com", 1234)

    def test_delivery_after_removed_has_no_metadata(self, ing, db):
        lines = flow()
        ing.process(lines[:2] + [lines[3]], NOW)
        ing.process([lines[2]], NOW)
        d = db.one("SELECT * FROM deliveries")
        assert d["sender_domain"] == "(unbekannt)" and d["client"] == "" and d["size"] == 0

    def test_missing_metadata_unbekannt(self, ing, db):
        ing.process([to_line("ZZZZZZ99")], NOW)
        d = db.one("SELECT * FROM deliveries")
        assert (d["sender_domain"], d["client"], d["sasl_user"], d["size"]) == ("(unbekannt)", "", "", 0)
        assert db.one("SELECT sender_domain FROM agg_hour")["sender_domain"] == "(unbekannt)"
        assert db.one("SELECT client FROM agg_client")["client"] == ""

    def test_client_without_from_gives_unbekannt_sender(self, ing, db):
        ing.process([sys_line("smtpd", f"{QID}: client=unknown[192.0.2.10]"), to_line()], NOW)
        d = db.one("SELECT * FROM deliveries")
        assert d["sender_domain"] == "(unbekannt)" and d["client"] == "192.0.2.10"

    def test_empty_sender_is_bounce(self, ing, db):
        ing.process(flow(sender=""), NOW)
        assert db.one("SELECT sender_domain FROM deliveries")["sender_domain"] == "(bounce)"

    def test_no_sasl_stored_as_empty_string(self, ing, db):
        ing.process(flow(sasl=""), NOW)
        assert db.one("SELECT sasl_user FROM deliveries")["sasl_user"] == ""

    def test_multi_recipient_counts_each(self, ing, db):
        lines = flow(removed=False)
        lines.append(to_line(QID, "dave@example.org"))
        ing.process(lines, NOW)
        assert db.one("SELECT COUNT(*) c FROM deliveries")["c"] == 2
        assert sum(r["count"] for r in db.q("SELECT count FROM agg_hour")) == 2

    # --- Relay-Zuordnung ---
    def test_relay_by_host_and_port(self, ing, db):
        ing.process([to_line(relay="mx2.example.net[198.51.100.2]:25")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 2

    def test_relay_exact_host_port_wins_over_port_agnostic_match(self, ing, db):
        ing.process([to_line(qid="AAAAAA01", relay="mx3.example.net[198.51.100.3]:2525")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 3

    def test_relay_port_ignored_when_host_is_unique(self, ing, db):
        # Postfix loggt bei wiederverwendeter Fallback-Verbindung Host/IP des Fallbacks, aber den Port des
        # ursprünglichen Ziels (Backend-Änderung): eindeutiger Host -> zugeordnet
        ing.process([to_line(relay="mx3.example.net[198.51.100.3]:25")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 3

    def test_relay_same_host_two_ports_exact_and_ambiguous(self, ing, db):
        add_relay(db, "mx1.example.net", 587)                              # id 5, gleicher Host wie id 1
        ing.process([to_line(qid="AAAAAA01", relay="mx1.example.net[198.51.100.1]:25"),
                     to_line(qid="AAAAAA02", relay="mx1.example.net[198.51.100.1]:587"),
                     to_line(qid="AAAAAA03", relay="mx1.example.net[198.51.100.1]:2525")], NOW)
        ids = [r["relay_id"] for r in db.q("SELECT relay_id FROM deliveries ORDER BY id")]
        assert ids == [1, 5, 0]          # unbekannter Port + mehrdeutiger Host -> 0

    def test_relay_by_last_ip_fallback(self, ing, db):
        ing.process([to_line(relay="alias.example.com[198.51.100.2]:25")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 2

    def test_relay_ip_fallback_ignores_port_when_ip_unique(self, ing, db):
        ing.process([to_line(relay="alias.example.com[198.51.100.2]:587")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 2

    def test_relay_ip_fallback_ambiguous_ip_gives_zero(self, ing, db):
        db.x("UPDATE relays SET last_ip='198.51.100.2' WHERE id=1")        # zwei Relays hinter einer IP
        ing.process([to_line(relay="alias.example.com[198.51.100.2]:587")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 0

    def test_relay_configured_by_ip(self, ing, db):
        ing.process([to_line(relay="203.0.113.50[203.0.113.50]:25")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 4

    def test_relay_configured_by_ip_matched_via_ip_field(self, ing, db):
        ing.process([to_line(relay="whatever[203.0.113.50]:25")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 4

    def test_unknown_relay_is_zero(self, ing, db):
        ing.process([to_line(relay="other.example.org[192.0.2.77]:25")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 0
        assert db.one("SELECT relay_id FROM agg_hour")["relay_id"] == 0

    def test_relay_none_is_zero(self, ing, db):
        ing.process([to_line(relay="none")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 0

    def test_empty_last_ip_never_matches_empty_event_ip(self, ing, db):
        # mx1 hat last_ip ''; ein Event ohne IP darf per Fallback nicht dort landen
        ing.process([to_line(relay="none")], NOW)
        assert db.one("SELECT relay_id FROM deliveries")["relay_id"] == 0

    # --- Rejects ---
    def test_reject_ingested(self, ing, db):
        n = ing.process([sys_line("smtpd", "NOQUEUE: reject: RCPT from unknown[192.0.2.99]: 554 5.7.1 "
                                            "<foo@bar.com>: Relay access denied; from=<spam@evil.org> "
                                            "to=<foo@bar.com> proto=ESMTP")], NOW)
        assert n == 1
        d = db.one("SELECT * FROM deliveries")
        assert (d["status"], d["relay_id"], d["client"], d["sender_domain"], d["rcpt_domain"], d["dsn"],
                d["qid"]) == ("rejected", 0, "192.0.2.99", "evil.org", "bar.com", "5.7.1", "")
        assert db.one("SELECT status, count FROM agg_hour")["status"] == "rejected"
        assert db.one("SELECT client, status FROM agg_client")["client"] == "192.0.2.99"
        assert d["detail"] == "554 …@bar.com: Relay access denied"

    @staticmethod
    def reject(client, i, ts="May  1 12:00:02"):
        return sys_line("smtpd", f"NOQUEUE: reject: RCPT from unknown[{client}]: 554 5.7.1 <x{i}@d{i}.test>: "
                                 f"Relay access denied; from=<s@spam{i}.test> to=<x{i}@d{i}.test> proto=ESMTP", ts)

    def test_rejects_aggregated_under_fixed_keys(self, ing, db):
        ing.process([self.reject("192.0.2.99", i) for i in range(5)], NOW)
        rows = db.q("SELECT * FROM agg_hour")
        # vom Client erfundene Domains landen nicht in der Statistik (nur in den Detailzeilen)
        assert [(r["sender_domain"], r["rcpt_domain"], r["status"], r["count"]) for r in rows] == \
            [("(abgelehnt)", "(abgelehnt)", "rejected", 5)]
        assert {r["rcpt_domain"] for r in db.q("SELECT rcpt_domain FROM deliveries")} == \
            {f"d{i}.test" for i in range(5)}

    def test_reject_detail_rows_capped_per_client_and_hour(self, ing, db):
        n = ing.process([self.reject("192.0.2.99", i) for i in range(30)]
                        + [self.reject("192.0.2.98", i) for i in range(3)], NOW)
        assert n == 33                                       # gezählt wird alles
        per = {r["client"]: r["c"] for r in db.q("SELECT client, COUNT(*) c FROM deliveries GROUP BY client")}
        assert per == {"192.0.2.99": 20, "192.0.2.98": 3}
        assert db.one("SELECT SUM(count) c FROM agg_hour")["c"] == 33
        assert {r["client"]: r["count"] for r in db.q("SELECT * FROM agg_client")} == \
            {"192.0.2.99": 30, "192.0.2.98": 3}
        ing.process([self.reject("192.0.2.99", 99, "May  1 13:00:02")], NOW)   # neue Stunde
        assert db.one("SELECT COUNT(*) c FROM deliveries WHERE client='192.0.2.99'")["c"] == 21

    def test_expired_counts_once_as_bounced(self, ing, db):
        lines = flow(status="deferred", dsn="4.4.1", removed=False)
        lines.append(sys_line("qmgr", f"{QID}: from=<bob@example.com>, status=expired, returned to sender"))
        lines.append(sys_line("qmgr", f"{QID}: removed"))
        assert ing.process(lines, NOW) == 2
        rows = {r["status"]: r for r in db.q("SELECT * FROM deliveries")}
        assert set(rows) == {"deferred", "bounced"}
        b = rows["bounced"]
        assert (b["sender_domain"], b["client"], b["sasl_user"], b["relay_id"], b["size"]) == \
            ("example.com", "192.0.2.10", "alice@example.com", 0, 0)
        assert "Zustellfrist" in b["detail"]
        agg = {r["status"]: (r["count"], r["bytes"]) for r in db.q("SELECT * FROM agg_hour")}
        assert agg["bounced"] == (1, 0)

    def test_bytes_counted_once_per_message_not_per_recipient(self, ing, db):
        lines = flow(removed=False)
        lines += [to_line(QID, "dave@example.org"), to_line(QID, "erin@example.org"), sys_line("qmgr", f"{QID}: removed")]
        assert ing.process(lines, NOW) == 3
        assert db.one("SELECT SUM(bytes) b, SUM(count) c FROM agg_hour")["b"] == 1234
        assert db.one("SELECT SUM(count) c FROM agg_hour")["c"] == 3

    def test_bytes_once_across_retries_and_batches(self, ing, db):
        lines = flow(removed=False)
        lines.append(to_line(QID, "dave@example.org", status="deferred", dsn="4.2.0", detail="(later)"))
        ing.process(lines, NOW)
        ing.process([to_line(QID, "dave@example.org")], NOW)
        assert db.one("SELECT SUM(bytes) b FROM agg_hour")["b"] == 1234

    def test_returns_zero_without_events(self, ing, db):
        assert ing.process(["garbage", "", sys_line("smtpd", "connect from x[1.2.3.4]")], NOW) == 0
        assert ing.process([], NOW) == 0
        assert db.one("SELECT COUNT(*) c FROM deliveries")["c"] == 0

    def test_return_counts_deliveries_and_rejects_not_metadata(self, ing):
        assert ing.process(flow(), NOW) == 1

    def test_same_hour_different_relays_are_separate_rows(self, ing, db):
        ing.process([to_line(qid="AAAAAA01", relay="mx1.example.net[1.1.1.1]:25"),
                     to_line(qid="AAAAAA02", relay="mx2.example.net[2.2.2.2]:25")], NOW)
        assert db.one("SELECT COUNT(*) c FROM agg_hour")["c"] == 2
        assert db.one("SELECT COUNT(*) c FROM agg_client")["c"] == 1   # gleicher Client ''
        assert db.one("SELECT count FROM agg_client")["count"] == 2

    def test_queue_meta_upsert_keeps_other_columns(self, ing, db):
        ing.process([sys_line("qmgr", f"{QID}: from=<a@b.org>, size=99, nrcpt=1 (queue active)")], NOW)
        ing.process([sys_line("smtpd", f"{QID}: client=u[1.2.3.4]")], NOW)
        m = db.one("SELECT * FROM queue_meta")
        assert (m["sender_domain"], m["size"], m["client"]) == ("b.org", 99, "1.2.3.4")


# ---------- Tailer ----------
class TestTailer:
    def run(self, tmp_path, db):
        log = tmp_path / "mail.log"
        stop = threading.Event()
        t = Tailer(str(log), db, stop)
        th = threading.Thread(target=t.run, daemon=True)
        return log, stop, th

    @staticmethod
    def wait_for(cond, timeout=6.0):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    @staticmethod
    def deliveries(db):
        return db.one("SELECT COUNT(*) c FROM deliveries")["c"]

    def test_follows_file_and_waits_for_complete_lines(self, tmp_path, db):
        log, stop, th = self.run(tmp_path, db)
        iso = "2024-05-01T12:00:02.000000+00:00"
        full = to_line(qid="AAAAAA01", ts=iso) + "\n"
        part = to_line(qid="AAAAAA02", ts=iso)
        log.write_bytes((full + part[:30]).encode())
        th.start()
        try:
            assert self.wait_for(lambda: self.deliveries(db) == 1)
            time.sleep(1.3)
            assert self.deliveries(db) == 1                 # halbe Zeile wird nicht ausgewertet
            with open(log, "ab") as f:
                f.write((part[30:] + "\n").encode())
            assert self.wait_for(lambda: self.deliveries(db) == 2)
        finally:
            stop.set(); th.join(5)
        assert not th.is_alive()
        assert db.get("log_pos").endswith(f":{log.stat().st_size}")

    def test_resumes_from_saved_position(self, tmp_path, db):
        iso = "2024-05-01T12:00:02.000000+00:00"
        log, stop, th = self.run(tmp_path, db)
        log.write_text(to_line(qid="AAAAAA01", ts=iso) + "\n")
        th.start()
        try:
            assert self.wait_for(lambda: self.deliveries(db) == 1)
        finally:
            stop.set(); th.join(5)
        # "Neustart": neue Tailer-Instanz, Datei hat eine weitere Zeile
        with open(log, "a") as f:
            f.write(to_line(qid="AAAAAA02", ts=iso) + "\n")
        log2, stop2, th2 = self.run(tmp_path, db)
        th2.start()
        try:
            assert self.wait_for(lambda: self.deliveries(db) == 2)
            time.sleep(1.2)
            assert self.deliveries(db) == 2                 # keine Doppelzählung
        finally:
            stop2.set(); th2.join(5)

    def test_detects_rotation(self, tmp_path, db):
        iso = "2024-05-01T12:00:02.000000+00:00"
        log, stop, th = self.run(tmp_path, db)
        log.write_text(to_line(qid="AAAAAA01", ts=iso) + "\n")
        th.start()
        try:
            assert self.wait_for(lambda: self.deliveries(db) == 1)
            log.rename(tmp_path / "mail.log.1")
            log.write_text(to_line(qid="AAAAAA02", ts=iso) + "\n")
            assert self.wait_for(lambda: self.deliveries(db) == 2)
        finally:
            stop.set(); th.join(5)

    def test_missing_file_does_not_crash(self, tmp_path, db):
        log, stop, th = self.run(tmp_path, db)
        th.start()
        time.sleep(0.3)
        assert th.is_alive()
        stop.set(); th.join(5)
        assert not th.is_alive()


# ---------- Adressen in SMTP-Antworten maskieren ----------
@pytest.mark.parametrize("text,want", [
    ("550 5.1.1 <max.muster@example.com>: Recipient address rejected",
     "550 5.1.1 …@example.com: Recipient address rejected"),
    ("550 5.1.1 max.muster@example.com: unknown user", "550 5.1.1 …@example.com: unknown user"),
    ('550 <"john doe"@example.com> no', "550 …@example.com no"),
    ('550 "john doe"@example.com no', "550 …@example.com no"),
    ("452 too many: a@x.org, b+tag@y.org", "452 too many: …@x.org, …@y.org"),
    ("550 user@[192.0.2.1] unknown", "550 …@[192.0.2.1] unknown"),
    ("250 2.0.0 OK 1714561202 abc - gsmtp", "250 2.0.0 OK 1714561202 abc - gsmtp"),
    ("", ""),
])
def test_mask_addresses(text, want):
    from smtplb.logparse import mask_addresses
    assert mask_addresses(text) == want


def test_delivery_detail_masked_on_parse():
    ev = parse_line(to_line(status="bounced", dsn="5.1.1",
                            detail="(host mx[1.2.3.4] said: 550 5.1.1 <carol@gmail.com>: no such user)"), NOW)
    assert ev["detail"] == "host mx[1.2.3.4] said: 550 5.1.1 …@gmail.com: no such user"
    assert "carol" not in ev["detail"]


# ---------- Tailer: Position in derselben Transaktion, Wiederholung, Rotation ----------
class TestTailerRobustness:
    ISO = "2024-05-01T12:00:02.000000+00:00"

    def start(self, tmp_path, db, **kw):
        log = tmp_path / "mail.log"
        stop = threading.Event()
        t = Tailer(str(log), db, stop, **kw)
        th = threading.Thread(target=t.run, daemon=True)
        return log, stop, th, t

    def test_position_saved_with_batch(self, tmp_path, db, monkeypatch):
        """Schlägt der Commit des Blocks fehl, bleibt auch die Position stehen."""
        log, stop, th, t = self.start(tmp_path, db)
        log.write_text(to_line(qid="AAAAAA01", ts=self.ISO) + "\n")
        real = t.ingest.process
        calls = []

        def flaky(lines, now=None, pos=None):
            calls.append(pos)
            if len(calls) == 1:
                with db.tx():
                    real(lines, now, pos)
                    raise RuntimeError("Platte voll")    # Rollback: Zeile UND Position verworfen
            return real(lines, now, pos)
        monkeypatch.setattr(t.ingest, "process", flaky)
        th.start()
        try:
            assert TestTailer.wait_for(lambda: TestTailer.deliveries(db) == 1)
            time.sleep(0.5)
        finally:
            stop.set(); th.join(5)
        assert TestTailer.deliveries(db) == 1 and len(calls) == 2 and calls[0] == calls[1]
        assert db.get("log_pos").endswith(f":{log.stat().st_size}")

    def test_poison_batch_skipped_after_one_retry(self, tmp_path, db, monkeypatch):
        log, stop, th, t = self.start(tmp_path, db)
        good, bad = to_line(qid="AAAAAA01", ts=self.ISO), to_line(qid="POISON01", ts=self.ISO)
        log.write_text(good + "\n" + bad + "\n")
        real = t.ingest.process
        calls = []

        def poison(lines, now=None, pos=None):
            calls.append(len(lines))
            if any("POISON" in l for l in lines):
                raise ValueError("kaputt")
            return real(lines, now, pos)
        monkeypatch.setattr(t.ingest, "process", poison)
        th.start()
        try:
            assert TestTailer.wait_for(lambda: TestTailer.deliveries(db) == 1, timeout=10)
            assert TestTailer.wait_for(lambda: db.get("log_pos").endswith(f":{log.stat().st_size}"))
            with open(log, "a") as f:                    # danach geht es normal weiter
                f.write(to_line(qid="AAAAAA02", ts=self.ISO) + "\n")
            assert TestTailer.wait_for(lambda: TestTailer.deliveries(db) == 2)
        finally:
            stop.set(); th.join(5)
        # Block, Wiederholung, dann zeilenweise (gut + kaputt), dann die neue Zeile
        assert calls[:4] == [2, 2, 1, 1]

    def test_rotation_reads_rest_of_old_file(self, tmp_path, db):
        log, stop, th, t = self.start(tmp_path, db, rotate_grace=0.5)
        log.write_text(to_line(qid="AAAAAA01", ts=self.ISO) + "\n")
        th.start()
        try:
            assert TestTailer.wait_for(lambda: TestTailer.deliveries(db) == 1)
            old = open(log, "a")                         # postlogd hält die alte Datei noch offen
            log.rename(tmp_path / "mail.log.1")
            log.write_text(to_line(qid="AAAAAA03", ts=self.ISO) + "\n")
            old.write(to_line(qid="AAAAAA02", ts=self.ISO) + "\n")   # nach der Umbenennung geschrieben
            old.close()
            assert TestTailer.wait_for(lambda: TestTailer.deliveries(db) == 3)
        finally:
            stop.set(); th.join(5)
        assert sorted(r["qid"] for r in db.q("SELECT qid FROM deliveries")) == \
            ["AAAAAA01", "AAAAAA02", "AAAAAA03"]


# ---------- Ablehnungen: echte Zeilen aus Postfix 3.7.11 (im Container provoziert) ----------
P25, P587 = "postfix/smtpd[301]", "postfix/submission/smtpd[341]"


def real(svc, msg, ts="May  1 12:00:02"):
    return f"{ts} lb {svc}: {msg}"


HELO = "proto=ESMTP helo=<client.example>"
NOT_WHITELISTED = real(P25, "NOQUEUE: reject: RCPT from unknown[10.7.1.134]: 554 5.7.1 <unknown[10.7.1.134]>: Client host "
                            "rejected: Access denied; from=<max.muster@sender.example> to=<erika@rcpt.example> " + HELO)
AUTH_FAILED = real(P587, "warning: unknown[10.7.1.134]: SASL LOGIN authentication failed: (reason unavailable), "
                         "sasl_username=max.muster@example.com")
AUTH_REQUIRED = real(P587, "NOQUEUE: reject: RCPT from localhost[127.0.0.1]: 554 5.7.1 <erika@rcpt.example>: Recipient "
                           "address rejected: Access denied; from=<max.muster@sender.example> to=<erika@rcpt.example> "
                           + HELO)
TLS_REQUIRED = real(P587, "disconnect from localhost[127.0.0.1] ehlo=1 mail=0/2 rcpt=0/2 data=0/1 quit=1 commands=2/7")
TOO_LARGE = "NOQUEUE: reject: MAIL from localhost[127.0.0.1]: 552 5.3.4 Message size exceeds fixed limit; " \
            "from=<max.muster@sender.example> " + HELO
INVALID = real(P25, "NOQUEUE: reject: RCPT from localhost[127.0.0.1]: 554 5.7.1 <a>b@rcpt.example>: Recipient address "
                    "rejected: invalid address; from=<max.muster@sender.example> to=<\"a>b\"@rcpt.example> " + HELO)
RATE = real(P25, "warning: Connection rate limit exceeded: 31 from unknown[10.7.1.134] for service 2510")


@pytest.mark.parametrize("line,want", [
    (NOT_WHITELISTED, ("not_whitelisted", "smtp", "10.7.1.134", "", "5.7.1", "sender.example", "rcpt.example",
                       "554 <unknown[10.7.1.134]>: Client host rejected: Access denied")),
    (AUTH_FAILED, ("auth_failed", "submission", "10.7.1.134", "max.muster@example.com", "5.7.8", "", "",
                   "535 5.7.8 SASL LOGIN authentication failed: (reason unavailable)")),
    (AUTH_REQUIRED, ("auth_required", "submission", "127.0.0.1", "", "5.7.1", "sender.example", "rcpt.example",
                     "554 …@rcpt.example: Recipient address rejected: Access denied")),
    (TLS_REQUIRED, ("tls_required", "submission", "127.0.0.1", "", "5.7.0", "", "",
                    "530 5.7.0 Must issue a STARTTLS command first (Verbindung: ehlo=1 mail=0/2 rcpt=0/2 data=0/1 "
                    "quit=1 commands=2/7)")),
    (real(P25, TOO_LARGE), ("too_large", "smtp", "127.0.0.1", "", "5.3.4", "sender.example", "(unbekannt)",
                            "552 Message size exceeds fixed limit")),
    (real(P587, TOO_LARGE), ("too_large", "submission", "127.0.0.1", "", "5.3.4", "sender.example", "(unbekannt)",
                             "552 Message size exceeds fixed limit")),
    # Adresse mit < >: Felder nicht trennbar -> nichts daraus übernehmen
    (INVALID, ("invalid_address", "smtp", "127.0.0.1", "", "5.7.1", "(unbekannt)", "(unbekannt)",
               "554 Recipient address rejected: invalid address")),
    (real(P25, "warning: Illegal address syntax from localhost[127.0.0.1] in RCPT command: <erika@rcpt..example>"),
     ("invalid_address", "smtp", "127.0.0.1", "", "5.1.3", "", "", "501 5.1.3 Bad recipient address syntax")),
    (real(P25, "warning: Illegal address syntax from localhost[127.0.0.1] in MAIL command: <a b@sender.example>"),
     ("invalid_address", "smtp", "127.0.0.1", "", "5.1.7", "", "", "501 5.1.7 Bad sender address syntax")),
    (RATE, ("rate_limited", "smtp", "10.7.1.134", "", "4.7.0", "", "", "421 4.7.0 Connection rate limit exceeded: 31")),
    (real(P587, "warning: Connection concurrency limit exceeded: 51 from unknown[10.7.1.134] for service 2511"),
     ("rate_limited", "submission", "10.7.1.134", "", "4.7.0", "", "",
      "421 4.7.0 Connection concurrency limit exceeded: 51")),
    (real(P25, "NOQUEUE: reject: RCPT from localhost[127.0.0.1]: 452 4.3.1 Insufficient system storage; "
               "from=<a@sender.example> to=<b@rcpt.example> " + HELO),
     ("other", "smtp", "127.0.0.1", "", "4.3.1", "sender.example", "rcpt.example", "452 Insufficient system storage")),
])
def test_real_rejections(line, want):
    ev = parse_line(line, NOW)
    assert ev["type"] == "reject"
    assert tuple(ev[k] for k in ("reason", "service", "client", "sasl_user", "dsn", "sender_domain", "rcpt_domain",
                                 "detail")) == want


@pytest.mark.parametrize("line", [
    # Begleitzeilen derselben Ablehnung dürfen nicht noch einmal zählen
    real(P25, "disconnect from unknown[10.7.1.134] ehlo=1 mail=1 rcpt=0/1 data=0/1 quit=1 commands=3/5"),
    real(P587, "disconnect from localhost[127.0.0.1] ehlo=2 starttls=1 auth=0/1 mail=1 rcpt=0/1 quit=1 commands=5/7"),
    real(P587, "disconnect from localhost[127.0.0.1] ehlo=2 starttls=1 auth=1 mail=0/1 quit=1 commands=5/6"),
    real(P587, "disconnect from unknown[10.7.1.134] commands=0/0"),
    real(P587, "disconnect from localhost[127.0.0.1] ehlo=1 quit=1 commands=2"),
    real(P587, "lost connection after EHLO from localhost[127.0.0.1]"),
    real(P25, "warning: hostname T3 does not resolve to address 10.7.1.134"),
    real("postfix/cleanup[629]", "warning: mail_stream_cleanup: close error"),
])
def test_companion_lines_are_no_rejection(line):
    assert parse_line(line, NOW) is None


@pytest.mark.parametrize("msg,secrets", [
    ("554 5.7.1 <max.muster>b@rcpt.example>: Recipient address rejected: invalid address; "
     "from=<max.muster@sender.example> to=<\"max.muster>b\"@rcpt.example> " + HELO, ["muster"]),
    ("554 5.7.1 <max muster<@sender.example>: Sender address rejected: invalid address; "
     "from=<\"max muster<\"@sender.example> to=<erika@rcpt.example> " + HELO, ["muster", "erika"]),
    ("554 5.7.1 <max muster@rcpt.example>: Recipient address rejected: Access denied; "
     "from=<a@sender.example> to=<\"max muster\"@rcpt.example> " + HELO, ["max", "muster"]),
    ("554 5.7.1 <postfach>: Recipient address rejected: Access denied; from=<> to=<postfach> " + HELO, ["postfach"]),
    # vom Client gefälschte Felder
    ("554 5.7.1 <x>, to=<y@sender.example>: Sender address rejected: invalid address; "
     "from=<\"x>, to=<y\"@sender.example> to=<erika@rcpt.example> " + HELO, ["erika", "y"]),
    ("554 5.7.1 <x; from=<z@evil@rcpt.example>: Recipient address rejected: invalid address; "
     "from=<max.muster@sender.example> to=<\"x; from=<z@evil\"@rcpt.example> " + HELO, ["muster", "evil"]),
])
def test_local_parts_never_stored(msg, secrets):
    ev = parse_line(real(P587, "NOQUEUE: reject: RCPT from localhost[127.0.0.1]: " + msg), NOW)
    assert ev["reason"] == ("auth_required" if "Access denied" in msg else "invalid_address")
    stored = f"{ev['sender_domain']}|{ev['rcpt_domain']}|{ev['detail'].replace('invalid address', '')}"
    for s in secrets:
        if len(s) > 1:
            assert s not in stored, stored


def test_reason_not_forgeable_by_plain_address():
    """Fester Antworttext in der Adresse ändert den Grund nicht."""
    ev = parse_line(real(P587, "NOQUEUE: reject: RCPT from u[1.2.3.4]: 554 5.7.1 <authentication failed size limit "
                               "exceeded; from=@x.example>: Recipient address rejected: Access denied; from=<a@b.example> "
                               "to=<\"authentication failed size limit exceeded; from=\"@x.example> " + HELO), NOW)
    assert (ev["reason"], ev["sender_domain"], ev["rcpt_domain"]) == ("auth_required", "b.example", "x.example")


def test_login_name_cleaned():
    pre = "warning: u[1.2.3.4]: SASL PLAIN authentication failed: "
    login = lambda rest: parse_line(real(P587, pre + rest), NOW)["sasl_user"]
    assert login("Invalid base64 data in initial response, sasl_username=(unavailable)") == ""
    assert login("(reason unavailable)") == ""                             # ältere Postfix-Versionen: ohne Namen
    assert login("(reason unavailable), sasl_username=" + "x" * 300) == "x" * 64


class TestRejectCounting:
    @pytest.fixture
    def ing(self, db):
        return Ingest(db)

    @staticmethod
    def agg(db):
        return {(r["reason"], r["service"], r["client"]): r["count"] for r in db.q("SELECT * FROM agg_reject")}

    def test_auth_failure_with_disconnect_counts_once(self, ing, db):
        ing.process([real(P587, "connect from unknown[10.7.1.134]"), AUTH_FAILED,
                     real(P587, "disconnect from unknown[10.7.1.134] ehlo=2 starttls=1 auth=0/1 quit=1 commands=4/5")], NOW)
        assert self.agg(db) == {("auth_failed", "submission", "10.7.1.134"): 1}
        d = db.one("SELECT * FROM deliveries")
        assert (d["status"], d["reason"], d["service"], d["sasl_user"]) == \
            ("rejected", "auth_failed", "submission", "…@example.com")
        assert db.one("SELECT sasl_user FROM agg_client")["sasl_user"] == ""     # frei gewählter Name nie im Schlüssel

    @pytest.mark.parametrize("name,want", [
        ("Max.Muster@Example.com", "Max.Muster@Example.com"),            # angelegter SMTP-Benutzer
        ("erika@example.com", "…@example.com"), ('"a"@b"@example.com', "…@example.com"), ("x@", "…"), ("@", "…"),
        ("max@muster@firma.de", "…@firma.de"), ("scanner", "scanner")])
    def test_unknown_login_address_is_masked(self, ing, db, name, want):
        db.x("INSERT INTO smtp_users(username,hash,created) VALUES('max.muster@example.com','x',0)")
        ing.process([real(P587, "warning: unknown[10.7.1.134]: SASL PLAIN authentication failed: (reason unavailable), "
                                "sasl_username=" + name)], NOW)
        assert db.one("SELECT sasl_user FROM deliveries")["sasl_user"] == want

    def test_unknown_client_goes_to_bucket(self, ing, db):
        ing.process([TLS_REQUIRED.replace("localhost[127.0.0.1]", "unknown[unknown]")], NOW)
        assert self.agg(db) == {("tls_required", "submission", "(unbekannt)"): 1}

    @pytest.mark.parametrize("svc,service,sasl,user", [
        (P25, "smtp", "", ""), (P587, "submission", ", sasl_method=PLAIN, sasl_username=scanner", "scanner")])
    @pytest.mark.parametrize("text", ["queue file size limit exceeded",
                                      "BDAT request from localhost[127.0.0.1] exceeds message size limit"])
    def test_too_large_after_data(self, ing, db, svc, service, sasl, user, text):
        ing.process([real(svc, "D049527563: client=localhost[127.0.0.1]" + sasl)], NOW)      # eigener Block
        ing.process([real("postfix/cleanup[629]", "D049527563: message-id=<x@lb.test.example>"),
                     real(svc, "warning: D049527563: " + text),
                     real("postfix/cleanup[629]", "warning: mail_stream_cleanup: close error"),
                     real(svc, "disconnect from localhost[127.0.0.1] ehlo=2 starttls=1 mail=1 rcpt=2 data=0/1 quit=1 "
                               "commands=5/6")], NOW)
        assert self.agg(db) == {("too_large", service, "127.0.0.1"): 1}
        d = db.one("SELECT * FROM deliveries")
        assert (d["sasl_user"], d["dsn"], d["detail"]) == (user, "5.3.4", "552 5.3.4 Error: message file too big")
        assert db.one("SELECT COUNT(*) c FROM queue_meta")["c"] == 0

    def test_too_large_without_client_line(self, ing, db):
        ing.process([real(P25, "warning: D049527563: queue file size limit exceeded")], NOW)
        assert self.agg(db) == {("too_large", "smtp", "(unbekannt)"): 1}

    def test_rows_capped_across_reasons_counts_exact(self, ing, db):
        ing.process([NOT_WHITELISTED] * 15 + [RATE] * 10, NOW)
        assert self.agg(db) == {("not_whitelisted", "smtp", "10.7.1.134"): 15, ("rate_limited", "smtp", "10.7.1.134"): 10}
        assert db.one("SELECT COUNT(*) c FROM deliveries")["c"] == logparse.REJECT_ROWS_PER_HOUR == 20

    def test_distinct_clients_per_hour_bounded(self, ing, db, monkeypatch):
        """Wechselnde Quelladressen (IPv6-/64) lassen die Tabellen nicht unbegrenzt wachsen."""
        monkeypatch.setattr(logparse, "REJECT_CLIENTS_PER_HOUR", 3)
        line = lambda i, ts="May  1 12:00:02": real(
            P25, f"warning: Connection rate limit exceeded: 31 from unknown[2001:db8::{i:x}] for service 25", ts)
        ing.process([line(i) for i in range(1, 60)] + [line(1)], NOW)
        got = {r["client"]: r["count"] for r in db.q("SELECT client, count FROM agg_reject")}
        assert got == {"2001:db8::1": 2, "2001:db8::2": 1, "2001:db8::3": 1, "(weitere)": 56}
        assert {r["client"]: r["count"] for r in db.q("SELECT * FROM agg_client")} == got
        assert db.one("SELECT COUNT(*) c FROM deliveries")["c"] == 4 + 20
        ing.process([line(77, "May  1 13:00:02")], NOW)                    # neue Stunde
        assert db.one("SELECT 1 FROM agg_reject WHERE client='2001:db8::4d'")


# ---------- Adressen je Domain (agg_addr) ----------
def addrs(db):
    return {(r["kind"], r["domain"], r["address"], r["relay_id"], r["status"]): r["count"]
            for r in db.q("SELECT * FROM agg_addr")}


class TestAddresses:
    def test_counted_per_address(self, ing, db):
        ing.process(flow(to="Carol@Gmail.com") + flow(qid="4Vq9XK3lZ7z1Bn2Q", to="carol@gmail.com") +
                    flow(qid="4Vq9XK3lZ7z1Bn2R", to="dave@gmail.com", status="deferred", dsn="4.0.0"), NOW)
        got = addrs(db)
        assert got[("rcpt", "gmail.com", "carol@gmail.com", 1, "sent")] == 2
        assert got[("rcpt", "gmail.com", "dave@gmail.com", 1, "deferred")] == 1
        assert sum(n for k, n in got.items() if k[0] == "sender" and k[1] == "example.com") == 3

    def test_bounce_sender_has_no_address(self, ing, db):
        ing.process(flow(sender=""), NOW)
        assert {k[0] for k in addrs(db)} == {"rcpt"}

    def test_expired_counts_sender(self, ing, db):
        ing.process([sys_line("qmgr", f"{QID}: from=<bob@example.com>, status=expired, returned to sender")], NOW)
        assert addrs(db) == {("sender", "example.com", "bob@example.com", 0, "bounced"): 1}

    def test_rejected_address_never_stored(self, ing, db):
        ing.process([sys_line("smtpd", "NOQUEUE: reject: RCPT from unknown[192.0.2.99]: 554 5.7.1 "
                              "<x@victim.org>: Relay access denied; from=<spam@evil.org> to=<x@victim.org> "
                              "proto=ESMTP helo=<h>")], NOW)
        assert db.one("SELECT COUNT(*) c FROM deliveries")["c"] == 1
        assert addrs(db) == {}


class TestAddressBackfill:
    Q2, Q3 = "4Vq9XK3lZ7z1Bn2Q", "4Vq9XK3lZ7z1Bn2R"

    def setup_logs(self, ing, db, tmp_path, monkeypatch):
        """Alte Version hat rotiertes und aktuelles Log ausgewertet, dann kam eine Zeile dazu."""
        import gzip
        import os
        import types
        monkeypatch.setattr(logparse, "time", types.SimpleNamespace(
            time=lambda: NOW, localtime=time.localtime, mktime=time.mktime))
        old, cur, new = flow(), flow(qid=self.Q2, to="dave@gmail.com"), flow(qid=self.Q3, to="eve@gmail.com")
        path, gz = tmp_path / "mail.log", tmp_path / "mail.log.20240501-120000.gz"
        with gzip.open(gz, "wt") as f:
            f.write("\n".join(old) + "\n")
        done = "\n".join(cur) + "\n"
        path.write_text(done + "\n".join(new) + "\n")
        for p in (path, gz):
            os.utime(p, (NOW, NOW))
        ing.process(old + cur, NOW, pos=f"{path.stat().st_ino}:{len(done)}")
        want = addrs(db)
        db.x("DELETE FROM agg_addr")
        return path, want

    def test_matches_live_counting_and_runs_once(self, ing, db, tmp_path, monkeypatch):
        path, want = self.setup_logs(ing, db, tmp_path, monkeypatch)
        assert len(want) == 3
        for _ in range(2):
            logparse.backfill_addresses(db, str(path))
            assert addrs(db) == want        # eve steht hinter log_pos: zählt erst der Tailer

    def test_new_installation_leaves_counting_to_tailer(self, db, tmp_path):
        path = tmp_path / "mail.log"
        path.write_text("\n".join(flow()) + "\n")
        logparse.backfill_addresses(db, str(path))
        assert addrs(db) == {} and db.get("addr_backfill") == "1"

    def test_broken_archive_and_stop(self, ing, db, tmp_path, monkeypatch):
        path, want = self.setup_logs(ing, db, tmp_path, monkeypatch)
        (tmp_path / "mail.log.0.gz").write_bytes(b"kaputt")
        stop = threading.Event()
        stop.set()
        logparse.backfill_addresses(db, str(path), stop)
        assert addrs(db) == {} and not db.get("addr_backfill")
        logparse.backfill_addresses(db, str(path))
        assert addrs(db) == want
