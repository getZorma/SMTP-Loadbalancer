#!/bin/bash
# Installiert oder aktualisiert smtplb-agent auf einem Relay (Postfix, systemd, Python 3).
#   Einrichten:     curl -fsSL https://<dashboard>/agent/install.sh | sudo bash -s -- https://<dashboard> <code>
#   Aktualisieren:  curl -fsSL https://<dashboard>/agent/install.sh | sudo bash -s -- https://<dashboard>
#   Entfernen:      curl -fsSL https://<dashboard>/agent/install.sh | sudo bash -s -- --uninstall
set -euo pipefail

main() {
  local url=${1:-} code=${2:-} user=smtplb-agent dir=/var/lib/smtplb-agent bin=/usr/local/lib/smtplb-agent.py
  local unit=/etc/systemd/system/smtplb-agent.service tmp groups="" g f
  die() { echo "Fehler: $*" >&2; exit 1; }
  [[ $EUID == 0 ]] || die "bitte als root ausführen (sudo)"
  command -v systemctl >/dev/null || die "systemd nicht gefunden"

  if [[ $url == --uninstall ]]; then
    systemctl disable --now smtplb-agent 2>/dev/null || true
    rm -f "$unit" "$bin"
    rm -rf "$dir"
    systemctl daemon-reload
    if id "$user" >/dev/null 2>&1; then userdel "$user"; fi
    echo "smtplb-agent entfernt."
    return
  fi

  [[ $url == http://* || $url == https://* ]] || die "Adresse des Dashboards fehlt"
  url=${url%/}
  command -v python3 >/dev/null || die "python3 fehlt (Debian/Ubuntu: apt install python3)"
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 7))' || die "Python 3.7 oder neuer nötig"
  command -v postqueue >/dev/null || die "Postfix (postqueue) nicht gefunden"
  [[ -n $code || -f $dir/config.json ]] || die "Einrichtungscode fehlt (im Dashboard unter Einstellungen, Relays)"

  tmp=$(mktemp)
  # shellcheck disable=SC2064
  trap "rm -f '$tmp'" EXIT
  curl -fsSL "$url/agent/agent.py" -o "$tmp" || die "Agent nicht ladbar von $url"
  python3 -c 'import ast, sys; ast.parse(open(sys.argv[1], encoding="utf-8").read())' "$tmp" || die "Download unvollständig"

  id "$user" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --home-dir "$dir" --shell /usr/sbin/nologin "$user"
  install -o root -g root -m 755 "$tmp" "$bin"
  install -d -o "$user" -g "$user" -m 700 "$dir"
  if [[ -n $code ]]; then
    STATE_DIR=$dir python3 "$bin" pair "$url" "$code"
    chown -R "$user:$user" "$dir"
  fi

  # Leserechte: Mail-Log (adm), Journal (systemd-journal), Warteschlange (postdrop)
  for g in adm systemd-journal postdrop; do
    if getent group "$g" >/dev/null; then groups+="$g "; fi
  done
  for f in /var/log/mail.log /var/log/maillog; do
    # shellcheck disable=SC2086  # eine Gruppe je Wort
    if [[ -f $f ]] && ! runuser -u "$user" -g "$user" ${groups:+$(printf -- '-G %s ' $groups)} -- test -r "$f"; then
      echo "Hinweis: $f ist nur für root lesbar, der Agent läuft deshalb als root (ohne Schreibrechte)."
      user=root
    fi
  done

  cat >"$unit" <<EOF
[Unit]
Description=smtplb-agent (Meldungen an den SMTP-Loadbalancer)
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=$(command -v python3) $bin run
User=$user
SupplementaryGroups=$groups
Environment=STATE_DIR=$dir
Restart=always
RestartSec=30
MemoryMax=256M
Nice=10
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ReadWritePaths=$dir
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable -q smtplb-agent
  systemctl restart smtplb-agent
  sleep 2
  systemctl is-active -q smtplb-agent || { journalctl -u smtplb-agent -n 20 --no-pager >&2; die "Dienst startet nicht"; }
  echo "smtplb-agent $(python3 "$bin" version) läuft. Log: journalctl -u smtplb-agent"
}

main "$@"   # erst hier: ein abgebrochener Download führt nichts aus
