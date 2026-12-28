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
])
def test_parse_networks_ok(value, want):
    assert parse_networks(value) == want


@pytest.mark.parametrize("value", ["10.0.0.0/33", "foo", "10.0.0.0/8;evil", "10.0.0.0/8,foo", "10.0.0.256/8",
                                   "10.0.0.0/8 $x", "{10.0.0.0/8}", "10.0.0.0/8\nmynetworks=0.0.0.0/0 foo",
                                   "2001:db8::/129", "[::1]/128", "10.0.0.0/255.0.0.0x"])
def test_parse_networks_invalid(value):
    with pytest.raises(ValueError):
        parse_networks(value)


# ---------- load ----------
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
    assert c.mynetworks == ["::1/128", "127.0.0.0/8"] or c.mynetworks == ["127.0.0.0/8", "::1/128"]
    assert c.relays_seed == []
    assert (c.smtp_port, c.submission_port, c.http_port) == (25, 587, 8443)
    assert c.dns_port == 5335
    assert c.inet_protocols == "all" and c.admin_user == "admin"
    assert c.trusted_proxies == ["127.0.0.1", "::1"]
    assert c.data_dir == "/data" and c.db_path == "/data/db/smtplb.sqlite"
    assert c.message_size_limit == 52428800


def test_load_hostname_lowercased(env):
    env("MAIL_HOSTNAME", "Relay.Example.ORG")
    assert load().hostname == "relay.example.org"


@pytest.mark.parametrize("h", [h for h in HOSTILE if h and not h.endswith("\n") and "\x00" not in h])
def test_load_rejects_hostile_hostname(env, h):
    env("MAIL_HOSTNAME", h)
    if not h:
        assert load().hostname == "box.local"      # leer -> Fallback
        return
    with pytest.raises(SystemExit):
        load()


def test_load_rejects_hostname_with_trailing_newline(env):
    env("MAIL_HOSTNAME", "relay.example.org\n")
    with pytest.raises(SystemExit):
        load()


def test_load_mynetworks_always_has_loopback_first(env):
    env("MYNETWORKS", "10.0.0.0/8 192.168.0.0/16")
    nets = load().mynetworks
    assert nets[:2] == ["::1/128", "127.0.0.0/8"] or nets[:2] == ["127.0.0.0/8", "::1/128"]
    assert nets[2:] == ["10.0.0.0/8", "192.168.0.0/16"]


def test_load_mynetworks_loopback_not_duplicated(env):
    env("MYNETWORKS", "127.0.0.0/8,10.0.0.0/8")
    nets = load().mynetworks
    assert nets.count("127.0.0.0/8") == 1 and nets.count("::1/128") == 1


@pytest.mark.parametrize("v", ["10.0.0.0/8;reject", "x", "10.0.0.0/8 $myhostname", "{a}"])
def test_load_invalid_mynetworks_raises(env, v):
    env("MYNETWORKS", v)
    with pytest.raises(SystemExit, match="MYNETWORKS"):
        load()


def test_load_relays_seed(env):
    env("RELAYS", "mx1.example.net, mx2.example.net:2525=203.0.113.2\nmx3.example.net=2001:db8::3")
    seed = load().relays_seed
    assert [(r["host"], r["port"], r["public_ip"]) for r in seed] == [
        ("mx1.example.net", 25, ""), ("mx2.example.net", 2525, "203.0.113.2"),
        ("mx3.example.net", 25, "2001:db8::3")]


@pytest.mark.parametrize("v", ["mx{1}.example.net", "mx.example.net:99999", "a b:25x", "mx$x", "mx.example.net=zzz"])
def test_load_invalid_relay_raises(env, v):
    env("RELAYS", v)
    with pytest.raises(ValueError):
        load()


@pytest.mark.parametrize("v,want", [("ipv4", "ipv4"), ("ipv6", "ipv6"), ("all", "all"), ("both", "all"),
                                    ("ipv4\nmynetworks = 0.0.0.0/0", "all"), ("", "all"), ("IPV4", "all")])
def test_load_inet_protocols_whitelist(env, v, want):
    env("INET_PROTOCOLS", v)
    assert load().inet_protocols == want


def test_load_ports_and_misc(env):
    env("SMTP_PORT", "2525"); env("SUBMISSION_PORT", "2587"); env("HTTP_PORT", "9000")
    env("DNS_PORT", "5353"); env("HTTP_BIND", "127.0.0.1"); env("MESSAGE_SIZE_LIMIT", "1000"); env("ADMIN_USER", "root")
    env("TRUSTED_PROXIES", "10.0.0.1, 10.0.0.2")
    c = load()
    assert (c.smtp_port, c.submission_port, c.http_port, c.http_bind) == (2525, 2587, 9000, "127.0.0.1")
    assert c.dns_port == 5353
    assert c.message_size_limit == 1000 and c.admin_user == "root"
    assert c.trusted_proxies == ["10.0.0.1", "10.0.0.2"]


@pytest.mark.parametrize("key", ["SMTP_PORT", "SUBMISSION_PORT", "HTTP_PORT", "DNS_PORT", "MESSAGE_SIZE_LIMIT"])
def test_load_non_numeric_ints_raise(env, key):
    env(key, "abc")
    with pytest.raises(ValueError):
        load()


def test_config_paths(tmp_path):
    c = config.Config(data_dir=str(tmp_path), run_dir="/run/x")
    assert c.spool_dir == f"{tmp_path}/spool" and c.log_file == f"{tmp_path}/log/mail.log"
    assert c.tls_cert == f"{tmp_path}/tls/cert.pem" and c.tls_key == f"{tmp_path}/tls/key.pem"
    assert c.auth_socket == "/run/x/dovecot-auth"
    # passwd-Datei liegt (seit Backend-Änderung) in run_dir, damit Dovecots auth-Prozess sie lesen kann
    assert c.passwd_file == "/run/x/smtp-users.passwd"


# ---------- Zusammenspiel: nichts Gefährliches erreicht main.cf ----------
def test_hostile_values_never_reach_main_cf(env):
    env("MAIL_HOSTNAME", "relay.example.org")
    env("MYNETWORKS", "10.0.0.0/8")
    env("RELAYS", "mx1.example.net")
    c = load()
    c.hostname = "relay.example.org"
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


@pytest.mark.parametrize("value,ok", [
    ("10.0.0.0/8", True), ("0.0.0.0/7", False), ("0.0.0.0/0", False), ("128.0.0.0/1", False),
    ("2001:db8::/32", True), ("2000::/3", False), ("::/0", False), ("2001:db8::/31", False),
    ("10.0.0.0/8, 0.0.0.0/1", False),
])
def test_mynetworks_minimum_prefix(env, value, ok):
    env("MYNETWORKS", value)
    if ok:
        assert value.split(",")[0] in load().mynetworks
    else:
        with pytest.raises(SystemExit, match="zu groß"):
            load()


def test_parse_networks_without_min_prefix_still_accepts_big_nets():
    assert parse_networks("0.0.0.0/0") == ["0.0.0.0/0"]                 # nur load() prüft MYNETWORKS


def test_trusted_proxies_cidr(env):
    env("TRUSTED_PROXIES", "172.18.0.0/16, 10.0.0.1 fd00::/8 ::1")
    assert load().trusted_proxies == ["172.18.0.0/16", "10.0.0.1", "fd00::/8", "::1"]


@pytest.mark.parametrize("value", ["caddy", "10.0.0.1%eth0", "10.0.0.0/33"])
def test_trusted_proxies_invalid(env, value):
    env("TRUSTED_PROXIES", value)
    with pytest.raises(SystemExit, match="TRUSTED_PROXIES"):
        load()
