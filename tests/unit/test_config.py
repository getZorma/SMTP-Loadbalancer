import re

import pytest

from smtplb import config
from smtplb.config import load, parse_networks, parse_relay_spec, valid_host
from smtplb.postfix import render_main_cf

HOSTILE = [
    "mx example.net", "mx\texample.net", "mx{1}.example.net", "{mx.example.net", "mx.example.net}",
    "a,b.example.net", "mx$myhostname", "$mx", "mx.example.net;", "mx\nmynetworks=0.0.0.0/0",
    "mx.example.net\nfoo", "mx.example.net\r", "mx/example", "mx:25", "mx[1]", "[mx]", "mx#", "mx\x00",
    "mx\"", "mx'", "mx`", "mx|", "mx&", "mx<", "mx>", "mx=", "mx%", "mx@x", "mx\\", "mx!", "mx*", "mx?", "mx~",
    "-mx.example.net", ".mx.example.net", "mx.example.net-", "mx.example.net.", "", " ", "ä.example.net",
    "a" * 254,
]


# ---------- valid_host ----------
@pytest.mark.parametrize("h", ["a", "mx1.example.net", "MX.Example.NET", "1.2.3.4", "a-b.c-d.example",
                               "xn--bcher-kva.example", "a" * 253])
def test_valid_host_accepts(h):
    assert valid_host(h)


@pytest.mark.parametrize("h", HOSTILE)
def test_valid_host_rejects_hostile(h):
    assert not valid_host(h)


def test_valid_host_none():
    assert not valid_host(None)


@pytest.mark.parametrize("h", ["mx.example.net\n", "a\n"])
def test_valid_host_rejects_trailing_newline(h):
    assert not valid_host(h)


# ---------- parse_relay_spec ----------
@pytest.mark.parametrize("spec,want", [
    ("mx.example.net", ("mx.example.net", 25, "")),
    ("MX.Example.NET", ("mx.example.net", 25, "")),
    ("mx.example.net:2525", ("mx.example.net", 2525, "")),
    ("mx.example.net=203.0.113.9", ("mx.example.net", 25, "203.0.113.9")),
    ("mx.example.net:587=203.0.113.9", ("mx.example.net", 587, "203.0.113.9")),
    ("  mx.example.net:587 = 203.0.113.9  ", ("mx.example.net", 587, "203.0.113.9")),
    ("mx.example.net=2001:0db8::0001", ("mx.example.net", 25, "2001:db8::1")),
    ("mx.example.net:25=2001:db8::1", ("mx.example.net", 25, "2001:db8::1")),
    ("10.0.0.5:65535", ("10.0.0.5", 65535, "")),
    ("mx:1", ("mx", 1, "")),
])
def test_parse_relay_spec_ok(spec, want):
    r = parse_relay_spec(spec)
    assert (r["host"], r["port"], r["public_ip"]) == want


@pytest.mark.parametrize("spec", [
    "", "   ", ":25", "=1.2.3.4", "mx.example.net:0", "mx.example.net:65536", "mx.example.net:-1",
    "mx.example.net:abc", "mx.example.net:", "mx.example.net:25:26", "mx.example.net=", "mx.example.net=notanip",
    "mx.example.net=1.2.3.256", "mx.example.net=1.2.3.4=5.6.7.8", "2001:db8::1",
    "mx example.net", "mx{x}.example.net:25", "mx,other.example.net", "mx$x:25", "mx.example.net\nfoo:25",
    "mx.example.net:25\nfoo", "mx.example.net=1.2.3.4\nfoo",
])
def test_parse_relay_spec_invalid(spec):
    with pytest.raises(ValueError):
        parse_relay_spec(spec)


@pytest.mark.parametrize("h", [h for h in HOSTILE if h.strip() and "\r" not in h and not h.endswith("\n")
                               and ":" not in h and "=" not in h])
def test_parse_relay_spec_never_returns_hostile_host(h):
    try:
        r = parse_relay_spec(h + ":25")
    except ValueError:
        return
    assert re.fullmatch(r"[a-z0-9.-]+", r["host"])


def test_parse_relay_spec_trailing_newline_is_stripped_not_kept():
    assert parse_relay_spec("mx.example.net\n")["host"] == "mx.example.net"


# ---------- parse_networks ----------
@pytest.mark.parametrize("value,want", [
    ("", []), (None, []), ("   ", []), (",,", []),
    ("10.0.0.0/8", ["10.0.0.0/8"]),
    ("10.0.0.0/8, 192.168.0.0/16", ["10.0.0.0/8", "192.168.0.0/16"]),
    ("10.0.0.0/8 192.168.0.0/16\n172.16.0.0/12", ["10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12"]),
    ("10.1.2.3/8", ["10.0.0.0/8"]),                     # strict=False normalisiert
    ("10.1.2.3", ["10.1.2.3/32"]),
    ("2001:DB8::/32", ["2001:db8::/32"]),
    ("::1", ["::1/128"]),
    ("fd00::1/64", ["fd00::/64"]),
    # IPv4 in IPv6-Schreibweise: Postfix sieht solche Clients als IPv4
    ("::ffff:10.1.2.3", ["10.1.2.3/32"]), ("::ffff:10.0.0.0/104", ["10.0.0.0/8"]), ("::ffff:0:0/96", ["0.0.0.0/0"]),
])
def test_parse_networks_ok(value, want):
    assert parse_networks(value) == want


@pytest.mark.parametrize("value", ["10.0.0.0/33", "foo", "10.0.0.0/8;evil", "10.0.0.0/8,foo", "10.0.0.256/8",
                                   "10.0.0.0/8 $x", "{10.0.0.0/8}", "10.0.0.0/8\nmynetworks=0.0.0.0/0 foo",
                                   "2001:db8::/129", "[::1]/128", "10.0.0.0/255.0.0.0x"])
def test_parse_networks_invalid(value):
    with pytest.raises(ValueError):
        parse_networks(value)


# ---------- load (nur noch .env-Schlüssel; Hostname, Netze … siehe test_settings.py) ----------
ENV_KEYS = ["MAIL_HOSTNAME", "MYNETWORKS", "RELAYS", "INET_PROTOCOLS", "DATA_DIR", "SMTP_PORT",
            "SUBMISSION_PORT", "HTTP_PORT", "DNS_PORT", "HTTP_BIND", "MESSAGE_SIZE_LIMIT", "ADMIN_USER",
            "TRUSTED_PROXIES"]


@pytest.fixture
def env(monkeypatch):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config.socket, "getfqdn", lambda: "box.local")
    return monkeypatch.setenv


def test_load_defaults(env):
    c = load()
    assert c.hostname == "box.local"
    assert c.mynetworks == ["127.0.0.0/8", "::1/128"]
    assert c.relays_seed == []
    assert (c.smtp_port, c.submission_port, c.http_port) == (25, 587, 8443)
    assert c.dns_port == 5335 and c.http_bind == "0.0.0.0"
    assert c.inet_protocols == "all" and c.admin_user == "admin"
    assert c.trusted_proxies == ["127.0.0.1", "::1"]
    assert c.data_dir == "/data" and c.db_path == "/data/db/smtplb.sqlite"
    assert c.message_size_limit == 52428800


def test_load_ignores_settings_that_live_in_the_db(env):
    """Die sechs Server-Einstellungen übernimmt settings.init() (mit der DB), nicht load()."""
    env("MAIL_HOSTNAME", "relay.example.org"); env("MYNETWORKS", "10.0.0.0/8")
    env("TRUSTED_PROXIES", "10.0.0.1"); env("MESSAGE_SIZE_LIMIT", "1000"); env("INET_PROTOCOLS", "ipv4")
    env("ADMIN_USER", "root")
    c = load()
    assert c.hostname == "box.local" and c.mynetworks == ["127.0.0.0/8", "::1/128"]
    assert c.trusted_proxies == ["127.0.0.1", "::1"] and c.message_size_limit == 52428800
    assert c.inet_protocols == "all" and c.admin_user == "admin"


def test_load_empty_values_count_as_unset(env):
    # Compose übergibt fehlende Schlüssel als KEY="" – auch die int()-Umwandlungen
    for k in ENV_KEYS:
        env(k, "")
    c = load()
    assert (c.smtp_port, c.submission_port, c.http_port, c.dns_port) == (25, 587, 8443, 5335)
    assert c.http_bind == "0.0.0.0" and c.data_dir == "/data" and c.relays_seed == []
    for k in ENV_KEYS:
        env(k, "  ")
    assert load().smtp_port == 25


@pytest.mark.parametrize("fqdn", ["", "localhost.", "bad host", "x" * 300, "ä.example"])
def test_default_hostname_fallback(monkeypatch, fqdn):
    monkeypatch.setattr(config.socket, "getfqdn", lambda: fqdn)
    assert config.default_hostname() == "smtp-relay.localdomain"


def test_default_hostname_fqdn_lowercased_and_oserror(monkeypatch):
    monkeypatch.setattr(config.socket, "getfqdn", lambda: "Mail.Example.COM")
    assert config.default_hostname() == "mail.example.com"

    def boom():
        raise OSError("kein DNS")
    monkeypatch.setattr(config.socket, "getfqdn", boom)
    assert config.default_hostname() == "smtp-relay.localdomain"


def test_load_relays_seed(env):
    env("RELAYS", "mx1.example.net, mx2.example.net:2525=203.0.113.2\nmx3.example.net=2001:db8::3")
    seed = load().relays_seed
    assert [(r["host"], r["port"], r["public_ip"]) for r in seed] == [
        ("mx1.example.net", 25, ""), ("mx2.example.net", 2525, "203.0.113.2"),
        ("mx3.example.net", 25, "2001:db8::3")]


@pytest.mark.parametrize("v", ["mx{1}.example.net", "mx.example.net:99999", "a b:25x", "mx$x", "mx.example.net=zzz"])
def test_load_invalid_relay_skipped_with_warning(env, caplog, v):
    """Ein Tippfehler in RELAYS verhindert den Start nicht; die gültigen Einträge bleiben."""
    env("RELAYS", v)
    assert load().relays_seed == [] or v == "a b:25x"
    env("RELAYS", f"mx8.example.net,{v} mx9.example.net:2525")
    hosts = [r["host"] for r in load().relays_seed]
    assert hosts[0] == "mx8.example.net" and hosts[-1] == "mx9.example.net"
    assert "RELAYS" in caplog.text and "übersprungen" in caplog.text


def test_version_matches_setup_script():
    import pathlib
    import re
    from smtplb import __version__
    text = (pathlib.Path(__file__).parents[2] / "setup.sh").read_text(encoding="utf-8")
    assert re.search(r'^SETUP_VERSION="(.+)"$', text, re.M)[1] == __version__


def test_load_ports_and_misc(env):
    env("SMTP_PORT", "2525"); env("SUBMISSION_PORT", "2587"); env("HTTP_PORT", "9000")
    env("DNS_PORT", "5353"); env("HTTP_BIND", "127.0.0.1")
    c = load()
    assert (c.smtp_port, c.submission_port, c.http_port, c.http_bind) == (2525, 2587, 9000, "127.0.0.1")
    assert c.dns_port == 5353


@pytest.mark.parametrize("key", ["SMTP_PORT", "SUBMISSION_PORT", "HTTP_PORT", "DNS_PORT"])
def test_load_non_numeric_ports_raise(env, key):
    env(key, "abc")
    with pytest.raises(ValueError):
        load()


def test_load_invalid_size_limit_env_does_not_break_load(env):
    env("MESSAGE_SIZE_LIMIT", "abc")          # wird erst von settings.init() geprüft (Warnung)
    assert load().message_size_limit == 52428800


def test_config_paths(tmp_path):
    c = config.Config(data_dir=str(tmp_path), run_dir="/run/x")
    assert c.spool_dir == f"{tmp_path}/spool" and c.log_file == f"{tmp_path}/log/mail.log"
    assert c.tls_cert == f"{tmp_path}/tls/cert.pem" and c.tls_key == f"{tmp_path}/tls/key.pem"
    assert c.auth_socket == "/run/x/dovecot-auth"
    # passwd-Datei liegt (seit Backend-Änderung) in run_dir, damit Dovecots auth-Prozess sie lesen kann
    assert c.passwd_file == "/run/x/smtp-users.passwd"


# ---------- Zusammenspiel: nichts Gefährliches erreicht main.cf ----------
def test_hostile_values_never_reach_main_cf(env):
    env("RELAYS", "mx1.example.net")
    c = load()
    c.hostname = "relay.example.org"
    c.mynetworks = c.mynetworks + ["10.0.0.0/8", "2001:db8::/32"]
    relays = [{"id": 1, "host": r["host"], "port": r["port"], "active": 1, "blocked": 0, "healthy": 1}
              for r in c.relays_seed]
    text = render_main_cf(c, relays)
    # jede nicht-Kommentarzeile ist genau eine Zuweisung
    for line in text.splitlines():
        assert not line or line.startswith("#") or re.match(r"^[A-Za-z_0-9]+ =( .*)?$", line), line
    assert text.count("\n") == len(text.splitlines())


@pytest.mark.parametrize("d", ["/data\nmynetworks = 0.0.0.0/0", "/da ta", "/data$x", "/data{a}", "/data,x", "/data;",
                               "relative/path", "/data\n", "/dä"])
def test_load_hostile_data_dir_rejected(env, d):
    env("DATA_DIR", d)
    with pytest.raises((SystemExit, ValueError)):
        load()


@pytest.mark.parametrize("d", ["/data", "/srv/smtp-relay_1/data.d", "/"])
def test_load_sane_data_dir_accepted(env, d):
    env("DATA_DIR", d)
    assert load().data_dir == d


# ---------- Zonen-IDs, zu große Netze, Proxy-Netze ----------
@pytest.mark.parametrize("value", ["fe80::1%eth0", "fe80::/64%eth0", "10.0.0.1%1"])
def test_zone_ids_rejected_in_networks(value):
    with pytest.raises(ValueError):
        parse_networks(value)


@pytest.mark.parametrize("spec", ["mx.example.net=fe80::1%eth0", "mx.example.net=2001:db8::1%2"])
def test_zone_ids_rejected_in_relay_ip(spec):
    with pytest.raises(ValueError):
        parse_relay_spec(spec)


def test_parse_networks_without_min_prefix_still_accepts_big_nets():
    assert parse_networks("0.0.0.0/0") == ["0.0.0.0/0"]       # erst settings.parse_mynetworks prüft
