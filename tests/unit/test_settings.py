"""Server-Einstellungen in der Datenbank: Übernahme beim Start (DB > Umgebung > Standard), Prüfung."""
import logging

import pytest

from conftest import audit_actions
from smtplb import config, settings
from smtplb.config import Config
from smtplb.db import DB

ENVS = {s.env for s in settings.SETTINGS.values()}


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """Leere DB, Config wie nach config.load(), keine Startwerte in der Umgebung."""
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config.socket, "getfqdn", lambda: "box.example.net")
    return Config(data_dir=str(tmp_path)), DB(":memory:")


ENV_SEED = {"MAIL_HOSTNAME": "Relay.Example.ORG", "MYNETWORKS": "10.0.0.0/8, 192.168.1.0/24",
            "TRUSTED_PROXIES": "172.18.0.0/16 192.0.2.20", "MESSAGE_SIZE_LIMIT": "20971520",
            "INET_PROTOCOLS": "ipv4", "ADMIN_USER": "chef"}


# ---------- Übernahme beim Start ----------
def test_defaults_when_nothing_set(fresh):
    cfg, db = fresh
    settings.init(cfg, db, environ={})
    assert cfg.hostname == "box.example.net"
    assert cfg.mynetworks == ["127.0.0.0/8", "::1/128"]       # Loopback immer, aber nicht gespeichert
    assert cfg.trusted_proxies == ["127.0.0.1", "::1"]
    assert (cfg.message_size_limit, cfg.inet_protocols, cfg.admin_user) == (52428800, "all", "admin")
    assert {k: db.get(k, None) for k in settings.SETTINGS} == {
        "mail_hostname": "box.example.net", "mynetworks": "", "trusted_proxies": "127.0.0.1 ::1",
        "message_size_limit": "52428800", "inet_protocols": "all", "admin_user": "admin"}
    assert not [a for a in audit_actions(db) if a[1] == "Einstellungen übernommen"]


def test_default_hostname_falls_back_when_fqdn_invalid(fresh, monkeypatch):
    cfg, db = fresh
    monkeypatch.setattr(config.socket, "getfqdn", lambda: "nicht gültig")
    settings.init(cfg, db, environ={})
    assert cfg.hostname == db.get("mail_hostname") == "smtp-relay.localdomain"


def test_env_seeds_and_is_stored(fresh):
    cfg, db = fresh
    settings.init(cfg, db, environ=ENV_SEED)
    assert cfg.hostname == "relay.example.org"
    assert cfg.mynetworks == ["127.0.0.0/8", "::1/128", "10.0.0.0/8", "192.168.1.0/24"]
    assert cfg.trusted_proxies == ["172.18.0.0/16", "192.0.2.20"]
    assert (cfg.message_size_limit, cfg.inet_protocols, cfg.admin_user) == (20971520, "ipv4", "chef")
    assert db.get("mynetworks") == "10.0.0.0/8 192.168.1.0/24"
    rows = [a for a in audit_actions(db) if a[1] == "Einstellungen übernommen"]
    assert len(rows) == 1 and rows[0][0] == "system"
    assert "mail_hostname=relay.example.org" in rows[0][2] and "admin_user=chef" in rows[0][2]


def test_db_value_wins_over_env(fresh):
    """Nach der ersten Übernahme wird die Umgebung ignoriert (ältere .env, alter Startwert)."""
    cfg, db = fresh
    settings.init(cfg, db, environ=ENV_SEED)
    cfg2 = Config()
    settings.init(cfg2, db, environ={"MAIL_HOSTNAME": "other.example.com", "MYNETWORKS": "10.9.0.0/16",
                                     "ADMIN_USER": "x", "INET_PROTOCOLS": "ipv6",
                                     "TRUSTED_PROXIES": "10.0.0.1", "MESSAGE_SIZE_LIMIT": "2097152"})
    assert cfg2.hostname == "relay.example.org" and cfg2.admin_user == "chef"
    assert cfg2.mynetworks[2:] == ["10.0.0.0/8", "192.168.1.0/24"]
    assert cfg2.inet_protocols == "ipv4" and cfg2.message_size_limit == 20971520
    assert len([a for a in audit_actions(db) if a[1] == "Einstellungen übernommen"]) == 1


def test_stored_empty_mynetworks_is_a_value(fresh):
    cfg, db = fresh
    db.set("mynetworks", "")                       # bewusst geleert -> nicht neu aus der Umgebung
    settings.init(cfg, db, environ={"MYNETWORKS": "10.0.0.0/8"})
    assert cfg.mynetworks == ["127.0.0.0/8", "::1/128"]


def test_only_missing_keys_are_seeded(fresh):
    cfg, db = fresh
    db.set("admin_user", "alt")
    settings.init(cfg, db, environ={"ADMIN_USER": "neu", "MAIL_HOSTNAME": "a.example.com"})
    assert cfg.admin_user == "alt" and cfg.hostname == "a.example.com"


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_empty_env_counts_as_unset(fresh, blank):
    cfg, db = fresh
    settings.init(cfg, db, environ={k: blank for k in ENVS})
    assert cfg.hostname == "box.example.net" and cfg.trusted_proxies == ["127.0.0.1", "::1"]
    assert cfg.message_size_limit == 52428800 and cfg.admin_user == "admin"
    assert not [a for a in audit_actions(db) if a[1] == "Einstellungen übernommen"]


@pytest.mark.parametrize("env,value,attr,want", [
    ("MAIL_HOSTNAME", "bad host", "hostname", "box.example.net"),
    ("MAIL_HOSTNAME", "relay.example.org\nmynetworks = 0.0.0.0/0", "hostname", "box.example.net"),
    ("MYNETWORKS", "0.0.0.0/0", "mynetworks", ["127.0.0.0/8", "::1/128"]),
    ("MYNETWORKS", "10.0.0.0/8;reject", "mynetworks", ["127.0.0.0/8", "::1/128"]),
    ("TRUSTED_PROXIES", "caddy", "trusted_proxies", ["127.0.0.1", "::1"]),
    ("MESSAGE_SIZE_LIMIT", "abc", "message_size_limit", 52428800),
    ("MESSAGE_SIZE_LIMIT", "-1", "message_size_limit", 52428800),
    ("INET_PROTOCOLS", "both", "inet_protocols", "all"),
    ("ADMIN_USER", "a b", "admin_user", "admin"),
])
def test_invalid_env_falls_back_to_default_with_warning(fresh, caplog, env, value, attr, want):
    cfg, db = fresh
    with caplog.at_level(logging.WARNING, logger="smtplb.settings"):
        settings.init(cfg, db, environ={env: value})          # kein Abbruch
    assert getattr(cfg, attr) == want
    msgs = [r.getMessage() for r in caplog.records]
    assert any(env in m and "Standard" in m and "Dashboard" in m for m in msgs), msgs


@pytest.mark.parametrize("env,value,attr,want", [
    # bis setup.sh 1.2 erlaubt: Nach dem Umstieg darf nicht plötzlich weniger angenommen werden
    ("MESSAGE_SIZE_LIMIT", "0", "message_size_limit", 1073741824),              # unbegrenzt
    ("MESSAGE_SIZE_LIMIT", "2147483648", "message_size_limit", 1073741824),
    ("MESSAGE_SIZE_LIMIT", "1000", "message_size_limit", 1048576),
    ("MYNETWORKS", "10.0.0.0/8,::/32 192.0.2.0/24", "mynetworks", ["127.0.0.0/8", "::1/128", "10.0.0.0/8", "192.0.2.0/24"]),
    ("TRUSTED_PROXIES", "caddy,192.0.2.20", "trusted_proxies", ["192.0.2.20"]),
])
def test_partly_usable_env_is_kept(fresh, caplog, env, value, attr, want):
    cfg, db = fresh
    with caplog.at_level(logging.WARNING, logger="smtplb.settings"):
        settings.init(cfg, db, environ={env: value})
    assert getattr(cfg, attr) == want and env in caplog.text
    cfg2 = Config()
    settings.init(cfg2, db, environ={})                    # gespeichert ist der bereinigte Wert
    assert getattr(cfg2, attr) == want


def test_stored_list_with_bad_entry_keeps_the_rest(fresh, caplog):
    cfg, db = fresh
    db.set("mynetworks", "10.0.0.0/8 kaputt")
    settings.init(cfg, db, environ={})
    assert cfg.mynetworks[2:] == ["10.0.0.0/8"]


def test_invalid_stored_value_uses_default_without_crash(fresh, caplog):
    cfg, db = fresh
    db.set("inet_protocols", "kaputt")
    with caplog.at_level(logging.WARNING, logger="smtplb.settings"):
        settings.init(cfg, db, environ={"INET_PROTOCOLS": "ipv6"})
    assert cfg.inet_protocols == "all" and "inet_protocols" in caplog.text


def test_lookup_for_cli(fresh):
    cfg, db = fresh
    assert settings.lookup(db, "admin_user", {"ADMIN_USER": "chef"}) == "chef"   # noch nicht übernommen
    assert db.get("admin_user", None) is None                                    # nichts geschrieben
    db.set("admin_user", "boss")
    assert settings.lookup(db, "admin_user", {"ADMIN_USER": "chef"}) == "boss"


def test_cli_get(fresh, tmp_path, monkeypatch, capsys):
    from smtplb import __main__ as main
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    db = DB(str(tmp_path / "db" / "smtplb.sqlite"))
    settings.init(Config(), db, environ={"ADMIN_USER": "chef", "MYNETWORKS": "10.0.0.0/8 192.0.2.0/24"})
    db.x("INSERT INTO relays(host,port) VALUES('mx1.example.net',25),('mx2.example.net',2525)")
    for key, want in (("admin_user", "chef"), ("mynetworks", "10.0.0.0/8, 192.0.2.0/24"),
                      ("relays", "mx1.example.net, mx2.example.net:2525")):
        main.get(key)
        assert capsys.readouterr().out.strip() == want
    with pytest.raises(SystemExit):
        main.get("admin_hash")                    # nur die erlaubten Namen, nie Hashes
    with pytest.raises(SystemExit):
        main.get(None)


# ---------- Prüfung ----------
@pytest.mark.parametrize("v,want", [
    ("Relay.Example.ORG", "relay.example.org"), ("  mx1.example.net ", "mx1.example.net"), ("a", "a")])
def test_parse_hostname_ok(v, want):
    assert settings.parse_hostname(v) == want


@pytest.mark.parametrize("v", ["", " ", "a b", "a{b}", "a,b", "a\nb", "a$b", "-a", "ä.de", "a" * 300, None, 5, [],
                               # damit beendet sich Postfix (valid_hostname)
                               "1.2.3.4", "123", "a..b", "a.-b.example", "a-.example", "x" * 64 + ".example"])
def test_parse_hostname_rejects(v):
    with pytest.raises(ValueError, match="Hostname"):
        settings.parse_hostname(v)


@pytest.mark.parametrize("v,want", [
    ("", []), ([], []), ("10.0.0.0/8", ["10.0.0.0/8"]),
    ("10.0.0.0/8, 192.168.0.0/16\n172.16.0.0/12  10.1.2.3", ["10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12",
                                                         "10.1.2.3/32"]),
    (["10.0.0.0/8", "2001:DB8::/32"], ["10.0.0.0/8", "2001:db8::/32"]),
    ("10.0.0.0/8 10.0.0.0/8", ["10.0.0.0/8"]),                   # doppelt
    ("127.0.0.0/8 ::1 10.0.0.0/8", ["10.0.0.0/8"]),              # Loopback ist implizit
    ("::ffff:10.1.2.3 ::ffff:192.0.2.0/120", ["10.1.2.3/32", "192.0.2.0/24"]),
])
def test_parse_mynetworks_ok(v, want):
    assert settings.parse_mynetworks(v) == want


@pytest.mark.parametrize("v,bad", [
    ("10.0.0.0/8, foo", "foo"), ("0.0.0.0/7", "zu groß"), ("2001:db8::/31", "zu groß"), ("::/0", "zu groß"),
    ("::ffff:0:0/96", "zu groß"), ("::ffff:0.0.0.0/103", "zu groß"), ("::/32", "zu groß"), ("::/64", "zu groß"),
    ("10.0.0.0/0.0.0.0", "zu groß"),
    ("fe80::1%eth0", "fe80::1%eth0"), ("10.0.0.0/33", "10.0.0.0/33"), ("10.0.0.0/8;evil", "10.0.0.0/8;evil"),
    (["10.0.0.0/8", 5], "Liste"), (5, "Text oder Liste"),
])
def test_parse_mynetworks_rejects_and_names_entry(v, bad):
    with pytest.raises(ValueError) as e:
        settings.parse_mynetworks(v)
    assert bad in str(e.value) and "Erlaubte Netze" in str(e.value)


def test_parse_mynetworks_limits_entries():
    with pytest.raises(ValueError, match="höchstens"):
        settings.parse_mynetworks(" ".join(f"10.0.{i // 250}.{i % 250}" for i in range(300)))


@pytest.mark.parametrize("v,want", [
    ("", []), ("172.18.0.0/16, 10.0.0.1 fd00::/8 ::1", ["172.18.0.0/16", "10.0.0.1", "fd00::/8", "::1"]),
    (["192.0.2.20/32"], ["192.0.2.20"]), ("10.0.0.1 10.0.0.1", ["10.0.0.1"]), ("0.0.0.0/0", ["0.0.0.0/0"]),
])
def test_parse_proxies_ok(v, want):
    assert settings.parse_proxies(v) == want


@pytest.mark.parametrize("v", ["caddy", "10.0.0.1%eth0", "10.0.0.0/33", "10.0.0.1,x"])
def test_parse_proxies_rejects(v):
    with pytest.raises(ValueError, match="Vertraute Proxys"):
        settings.parse_proxies(v)


@pytest.mark.parametrize("v,want", [(1048576, 1048576), ("52428800", 52428800), (1073741824, 1073741824),
                                    (20971520.0, 20971520), (" 2097152 ", 2097152)])
def test_parse_size_ok(v, want):
    assert settings.parse_size(v) == want


@pytest.mark.parametrize("v", [1048575, 1073741825, 0, -1, "abc", "", None, True, 1.5e6 + 0.5, [], "1e7",
                               float("inf"), float("nan")])
def test_parse_size_rejects(v):
    with pytest.raises(ValueError, match="Mailgröße"):
        settings.parse_size(v)


@pytest.mark.parametrize("v", ["all", "ipv4", "ipv6"])
def test_parse_protocols_ok(v):
    assert settings.parse_protocols(v) == v


@pytest.mark.parametrize("v", ["both", "IPV4", "", None, 4, "ipv4\nmynetworks = 0.0.0.0/0"])
def test_parse_protocols_rejects(v):
    with pytest.raises(ValueError, match="IP-Protokolle"):
        settings.parse_protocols(v)


@pytest.mark.parametrize("v", ["admin", "Chef.Admin", "a@b.de", "x-y_z", "a" * 64])
def test_parse_admin_user_ok(v):
    assert settings.parse_admin_user(v) == v


@pytest.mark.parametrize("v", ["", "a b", "a" * 65, "ä", "a:b", "a\nb", None, 1, "a+b"])
def test_parse_admin_user_rejects(v):
    with pytest.raises(ValueError, match="Admin-Benutzername"):
        settings.parse_admin_user(v)


# ---------- Änderung ----------
def test_parse_changes_only_given_keys_and_atomic(fresh):
    assert settings.parse_changes({"active_percent": 5, "admin_user": "x"}) == {"admin_user": "x"}
    with pytest.raises(ValueError):
        settings.parse_changes({"admin_user": "ok", "mail_hostname": "bad host"})


def test_update_writes_db_and_cfg_and_reports_diffs(fresh):
    cfg, db = fresh
    settings.init(cfg, db, environ={})
    diffs = settings.update(cfg, db, settings.parse_changes(
        {"mynetworks": "10.0.0.0/8", "admin_user": "admin", "inet_protocols": "ipv4"}))
    assert diffs == [("mynetworks", [], ["10.0.0.0/8"]), ("inet_protocols", "all", "ipv4")]
    assert cfg.mynetworks == ["127.0.0.0/8", "::1/128", "10.0.0.0/8"] and db.get("mynetworks") == "10.0.0.0/8"
    assert cfg.inet_protocols == db.get("inet_protocols") == "ipv4"
    assert settings.update(cfg, db, {"inet_protocols": "ipv4"}) == []


def test_show():
    assert settings.show("mynetworks", []) == "(leer)"
    assert settings.show("trusted_proxies", ["a", "b"]) == "a, b"
    assert settings.show("message_size_limit", 20971520) == "20971520 (20 MiB)"


def test_stored_hostname_postfix_would_die_from_is_replaced(fresh):
    cfg, db = fresh
    db.set("mail_hostname", "1.2.3.4")
    settings.init(cfg, db, environ={})
    assert cfg.hostname == "box.example.net"


# ---------- Start: Postfix kommt mit inet_protocols nicht hoch ----------
class BootPostfix:
    def __init__(self, cfg, ok):
        self.cfg, self.ok, self.applied = cfg, ok, []

    def apply(self, relays, relay_tls="may", routes=None, blocks=None):
        self.applied.append(self.cfg.inet_protocols)

    def start(self):
        if self.cfg.inet_protocols not in self.ok:
            raise RuntimeError("postfix start: ")


@pytest.mark.parametrize("ok,raises,stored", [(("all",), False, "all"), (("ipv6",), False, "ipv6"), ((), True, "ipv6")])
def test_boot_falls_back_to_all_protocols(fresh, ok, raises, stored):
    from smtplb.__main__ import start_postfix
    from smtplb.core import Core
    cfg, db = fresh
    settings.init(cfg, db, environ={"INET_PROTOCOLS": "ipv6"})
    core = Core(cfg, db, BootPostfix(cfg, ok))
    core.reconcile()
    if raises:                                       # liegt nicht am Protokoll: Einstellung bleibt
        with pytest.raises(RuntimeError):
            start_postfix(cfg, db, core)
    else:
        start_postfix(cfg, db, core)
        assert core.postfix.applied[-1] == cfg.inet_protocols == stored
    assert db.get("inet_protocols") == stored
    assert any("ipv6 → all" in a[2] for a in audit_actions(db)) is (stored == "all")
