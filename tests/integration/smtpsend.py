#!/usr/bin/env python3
"""Testmails einliefern (stdlib).

    smtpsend.py --port 2525 --count 20 --sender a@example.org --rcpt-domain example.net
    smtpsend.py --port 2587 --starttls --user u --password p --count 1 ...
Exit 0 = alle angenommen; sonst Fehlermeldung auf stderr, Exit 1.
Mit --expect-fail ist es umgekehrt (Exit 0, wenn die Annahme scheitert).
"""
import argparse
import smtplib
import ssl
import sys
import uuid


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--source", help="Absenderadresse der Verbindung, z. B. 127.0.0.21")
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--sender", default="sender@absender.example")
    ap.add_argument("--rcpt-domain", default="empfaenger.example")
    ap.add_argument("--tag", default="m")
    ap.add_argument("--starttls", action="store_true")
    ap.add_argument("--user")
    ap.add_argument("--password")
    ap.add_argument("--mech", default="PLAIN", choices=["PLAIN", "LOGIN"])
    ap.add_argument("--expect-fail", action="store_true")
    a = ap.parse_args()
    try:
        with smtplib.SMTP(a.host, a.port, local_hostname="client.test", timeout=30,
                          source_address=(a.source, 0) if a.source else None) as s:
            s.ehlo()
            if a.starttls:
                ctx = ssl.create_default_context()
                ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
                s.starttls(context=ctx)
                s.ehlo()
            if a.user:
                s.user, s.password = a.user, a.password
                s.auth(a.mech, getattr(s, "auth_" + a.mech.lower()), initial_response_ok=True)
            for i in range(a.count):
                rcpt = f"{a.tag}{i}-{uuid.uuid4().hex[:6]}@{a.rcpt_domain}"
                msg = (f"From: <{a.sender}>\r\nTo: <{rcpt}>\r\nSubject: test {a.tag} {i}\r\n"
                       f"Message-ID: <{uuid.uuid4().hex}@client.test>\r\n\r\nHallo {i}\r\n")
                s.sendmail(a.sender, [rcpt], msg)
    except (smtplib.SMTPException, OSError) as e:
        if a.expect_fail:
            print(f"erwartet abgelehnt: {e}")
            return 0
        print(f"FEHLER: {e!r}", file=sys.stderr)
        return 1
    if a.expect_fail:
        print("FEHLER: wurde angenommen, sollte abgelehnt werden", file=sys.stderr)
        return 1
    print(f"{a.count} Mail(s) angenommen")
    return 0


if __name__ == "__main__":
    sys.exit(main())
