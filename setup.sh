#!/usr/bin/env bash
# smtp-relay-setup
#
# SMTP-Loadbalancer (smtp-relay) – Installation, Update und Verwaltung.
#
# Diese eine Datei auf den Server kopieren und ausführen:
#   ./setup.sh install     Erstinstallation in das Verzeichnis dieser Datei
#   ./setup.sh update      setup.sh + Image aktualisieren
#   ./setup.sh help        alle Befehle
#
# Alles liegt im Verzeichnis dieser Datei: docker-compose.yml, .env, data/, backups/.
# Das ganze Skript besteht aus Funktionen; ausgeführt wird erst ganz unten
# (`main "$@"; exit`), damit ein Austausch der Datei während der Laufzeit
# (self-update) sicher ist.

set -euo pipefail

SETUP_VERSION="1.10.0"

GITHUB_REPO="getZorma/SMTP-Loadbalancer"
DEFAULT_IMAGE="ghcr.io/getzorma/smtp-loadbalancer:latest"
DEFAULT_CONTAINER="smtp-relay"
SERVICE="smtp-relay"
MARKER="# smtp-relay-setup"
HEALTH_TIMEOUT=90
BACKUP_KEEP=14

# Schlüssel der .env: "NAME|Standardwert|Kommentar". Seit 1.3 steht in .env nur noch, was vor dem
# Start des Dienstes feststehen muss; alles andere wird im Dashboard unter Einstellungen gepflegt.
ENV_KEYS=(
  "SMTP_PORT|25|SMTP-Port ohne Anmeldung (nur für die im Dashboard erlaubten Netze)"
  "SUBMISSION_PORT|587|Submission-Port (STARTTLS + Anmeldung)"
  "HTTP_PORT|8443|Dashboard-Port – unverschlüsseltes HTTP, per Firewall nur für den Reverse-Proxy freigeben"
  "HTTP_BIND|0.0.0.0|Adresse, an die das Dashboard bindet (127.0.0.1 = nur lokal)"
  "DNS_PORT|5335|Port des internen DNS-Resolvers (lauscht nur auf 127.0.0.1)"
  "TZ|Europe/Berlin|Zeitzone"
)
# Optionale Schlüssel für setup.sh selbst ("NAME|Kommentar"): nur in .env, wenn bei der Installation
# gesetzt (sonst gilt der Standard); werden bei Updates nicht ergänzt.
OPTIONAL_KEYS=(
  "SMTPLB_IMAGE|Optional: anderes Image/Tag (Standard: ${DEFAULT_IMAGE})"
  "SMTPLB_CONTAINER|Optional: Containername (Standard: ${DEFAULT_CONTAINER})"
  "SMTPLB_BRANCH|Optional: Branch, aus dem sich setup.sh aktualisiert (Standard: main)"
  "GITHUB_TOKEN|Optional: GitHub-Token (read:packages, contents:read) – nur nötig, wenn Repo/Image privat sind"
)
# Startwerte ("NAME|Kommentar"): liegen seit 1.3 in der Datenbank. Sie stehen nur bis zum ersten
# erfolgreichen Start in .env (Installation bzw. .env einer älteren Version); sobald der Dienst sie
# übernommen hat, entfernt setup.sh sie wieder (strip_seed_keys). Images vor 1.3 lesen sie bei
# jedem Start aus .env (siehe check_image_env).
SEED_KEYS=(
  "MAIL_HOSTNAME|Hostname (FQDN), mit dem sich der Loadbalancer per SMTP meldet"
  "MYNETWORKS|Netze (CIDR), die über SMTP_PORT ohne Anmeldung senden dürfen"
  "RELAYS|Relays (host[:port][=öffentliche_IP], kommagetrennt)"
  "TRUSTED_PROXIES|IPs oder Netze des Reverse-Proxys, dessen X-Forwarded-For vertraut wird"
  "MESSAGE_SIZE_LIMIT|Maximale Mailgröße in Bytes"
  "INET_PROTOCOLS|IP-Protokolle für Postfix: all, ipv4 oder ipv6"
  "ADMIN_USER|Benutzername für das Dashboard"
)
SEED_NAMES=(MAIL_HOSTNAME MYNETWORKS RELAYS TRUSTED_PROXIES MESSAGE_SIZE_LIMIT INET_PROTOCOLS ADMIN_USER)
# Wird bei der Installation abgefragt und bei Updates nicht ergänzt.
PROMPTED_KEYS=" HTTP_BIND "
# Nur diese Schlüssel gelangen in den Container (explizite environment-Liste in der
# docker-compose.yml, siehe config.py). GITHUB_TOKEN, SMTPLB_* bleiben auf dem Host.
RUNTIME_KEYS=(SMTP_PORT SUBMISSION_PORT HTTP_PORT HTTP_BIND DNS_PORT TZ "${SEED_NAMES[@]}")

# Laufzeitzustand
SELF=""
DIR=""
IMAGE=""
CONTAINER=""
ORIG_ARGS=()
CLEANUP=()
declare -A CFG=()
declare -A VALUES=()
NORMALIZED=""
ERRMSG=""
IMAGE_OLD=0     # 1 = Image liest Hostname, Netze … noch aus .env (vor 1.3)
ENV_BACKUP=""   # Name der in diesem Lauf angelegten .env-Sicherung
PW=""
PW_ENV=""

# ---------------------------------------------------------------- Ausgabe

if [[ -t 1 ]]; then
  C_RED=$'\e[31m' C_GRN=$'\e[32m' C_YEL=$'\e[33m' C_BLD=$'\e[1m' C_OFF=$'\e[0m'
else
  C_RED="" C_GRN="" C_YEL="" C_BLD="" C_OFF=""
fi

info() { printf '%s\n' "$*"; }
ok()   { printf '%s✓%s %s\n' "$C_GRN" "$C_OFF" "$*"; }
warn() { printf '%sWarnung:%s %s\n' "$C_YEL" "$C_OFF" "$*" >&2; }
err()  { printf '%sFehler:%s %s\n' "$C_RED" "$C_OFF" "$*" >&2; }
die()  { err "$*"; exit 1; }
head1() { printf '\n%s%s%s\n' "$C_BLD" "$*" "$C_OFF"; }

# shellcheck disable=SC2317  # wird über trap aufgerufen
cleanup() {
  local p
  for p in "${CLEANUP[@]+"${CLEANUP[@]}"}"; do
    [[ -n $p && -e $p ]] && rm -rf -- "$p"
  done
  return 0
}

usage() {
  cat <<EOF
smtp-relay setup.sh ${SETUP_VERSION}

Verwendung: ./setup.sh <Befehl> [Optionen]

Befehle:
  install                Erstinstallation (fragt Hostname, Relays, Netze, Dashboard-Adresse, Passwort)
  update                 setup.sh und Image aktualisieren, Container neu starten
    --no-self-update       setup.sh dabei nicht aktualisieren
  self-update            nur setup.sh aktualisieren
  status                 Zustand, Versionen, Mail-Warteschlange
  logs [-f]              Container-Logs (-f: fortlaufend)
  start | stop           Container starten / anhalten
  restart                Container neu erstellen (übernimmt Änderungen an .env)
  reconfigure            Dashboard-Adresse, Ports und Zeitzone erneut abfragen (vorbelegt mit den
                         aktuellen Werten), .env anpassen und Container neu starten
  passwd                 neues Admin-Passwort für das Dashboard setzen (zeigt auch den Benutzernamen)
  backup                 Sicherung nach backups/ (Datenbank, TLS, .env; ohne Warteschlange; die neuesten ${BACKUP_KEEP} bleiben)
  uninstall [--purge]    Container und Image entfernen (--purge: auch alle Daten)
  version                Versionen anzeigen
  help                   diese Hilfe

Nicht-interaktive Installation (alle Werte als Umgebungsvariablen):
  read -rs ADMIN_PASSWORD; export ADMIN_PASSWORD
  MAIL_HOSTNAME=relay.example.com RELAYS=mx1.example.com,mx2.example.com:2525 \\
  MYNETWORKS=10.0.0.0/8 ./setup.sh install
  (optional außerdem: HTTP_BIND, SMTP_PORT, SUBMISSION_PORT, HTTP_PORT, DNS_PORT, TZ,
   TRUSTED_PROXIES, MESSAGE_SIZE_LIMIT, INET_PROTOCOLS, ADMIN_USER, SMTPLB_IMAGE, SMTPLB_CONTAINER)

Mit sudo bleiben Umgebungsvariablen nur erhalten mit: sudo --preserve-env=ADMIN_PASSWORD,MAIL_HOSTNAME,RELAYS,MYNETWORKS ./setup.sh install
(das Passwort nie in der Kommandozeile übergeben, dort sehen es andere Benutzer in "ps").

Konfiguration: .env nur für Ports, Dashboard-Adresse und Zeitzone (danach ./setup.sh restart).
Hostname, erlaubte Netze, Relays, vertraute Proxys, Mailgröße und Admin-Benutzer: im Dashboard
unter Einstellungen (wirkt sofort). Daten: data/ (inkl. Mail-Warteschlange).
EOF
}

# ---------------------------------------------------------------- Hilfsfunktionen

# Für die Compose-Interpolation gilt ausschließlich die .env, nicht die Shell des Aufrufers
# (sonst überstimmt z. B. ein exportiertes TZ oder HTTP_PORT die .env).
dc() {
  local -a unset_args=(-u COMPOSE_FILE -u COMPOSE_PROJECT_NAME -u COMPOSE_ENV_FILES -u COMPOSE_PROFILES -u COMPOSE_PATH_SEPARATOR)
  local k
  for k in "${RUNTIME_KEYS[@]}"; do unset_args+=(-u "$k"); done
  env "${unset_args[@]}" docker compose "$@"
}

is_tty() { [[ -t 0 ]]; }

is_installed() { [[ -f "$DIR/.env" ]]; }

require_installed() {
  is_installed || die "Keine Installation in $DIR gefunden. Zuerst: ./setup.sh install"
  [[ -r "$DIR/.env" ]] || die "Keine Leserechte für .env – bitte mit sudo ausführen."
}

require_writable() {
  [[ -w "$DIR" ]] || die "Keine Schreibrechte in $DIR – bitte mit sudo ausführen."
}

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "Benötigtes Programm fehlt: $1${2:+ ($2)}"
}

check_docker() {
  need_cmd curl "Debian/Ubuntu: apt install curl, RHEL: dnf install curl"
  need_cmd tar
  command -v docker >/dev/null 2>&1 \
    || die "Docker ist nicht installiert. Anleitung: https://docs.docker.com/engine/install/"
  docker compose version >/dev/null 2>&1 \
    || die "Das Docker-Compose-Plugin fehlt ('docker compose'). Debian/Ubuntu: apt install docker-compose-plugin, RHEL: dnf install docker-compose-plugin"
  local out
  if ! out=$(docker version --format '{{.Server.Version}}' 2>&1); then
    if [[ $out == *"ermission denied"* ]]; then
      die "Keine Berechtigung für Docker. Bitte mit sudo ausführen oder den Benutzer in die Gruppe 'docker' aufnehmen."
    fi
    die "Docker-Daemon nicht erreichbar. Starten mit: sudo systemctl enable --now docker"
  fi
}

# .env einlesen (ohne sie als Shell-Code auszuführen)
load_env() {
  CFG=()
  if [[ -f "$DIR/.env" ]]; then
    [[ -r "$DIR/.env" ]] || die "Keine Leserechte für .env – bitte mit sudo ausführen."
    # Regeln wie bei Compose: optionales "export ", Anführungszeichen um den Wert,
    # " #" beginnt einen Kommentar, bei doppelten Schlüsseln gewinnt der letzte.
    local line key val
    local re_line='^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=(.*)$'
    local re_dq='^"([^"]*)"([[:space:]]+#.*)?$' re_sq="^'([^']*)'([[:space:]]+#.*)?\$"
    while IFS= read -r line || [[ -n $line ]]; do
      line=${line%$'\r'}
      line=${line#$'\xef\xbb\xbf'}
      [[ $line =~ $re_line ]] || continue
      key=${BASH_REMATCH[2]}
      val=${BASH_REMATCH[3]}
      val="${val#"${val%%[![:space:]]*}"}"
      if [[ $val =~ $re_dq || $val =~ $re_sq ]]; then
        val=${BASH_REMATCH[1]}
      else
        [[ $val =~ ^(.*[^[:space:]])?[[:space:]]+#.*$ ]] && val=${BASH_REMATCH[1]}
        [[ $val == "#"* ]] && val=""
        val="${val%"${val##*[![:space:]]}"}"
      fi
      CFG[$key]=$val
    done <"$DIR/.env"
  fi
  # Für Compose-Interpolation (Image/Containername) gilt die .env, nicht die Shell
  if is_installed; then
    IMAGE=$(cfg SMTPLB_IMAGE "$DEFAULT_IMAGE")
    CONTAINER=$(cfg SMTPLB_CONTAINER "$DEFAULT_CONTAINER")
  else
    IMAGE=${SMTPLB_IMAGE:-$DEFAULT_IMAGE}
    CONTAINER=${SMTPLB_CONTAINER:-$DEFAULT_CONTAINER}
  fi
  [[ $CONTAINER =~ ^[a-z0-9][a-z0-9_-]*$ ]] \
    || die "SMTPLB_CONTAINER ungültig: '$CONTAINER' (erlaubt: a-z, 0-9, - und _)"
  [[ $IMAGE =~ ^[^[:space:]]+$ ]] || die "SMTPLB_IMAGE ungültig: '$IMAGE'"
  export SMTPLB_IMAGE="$IMAGE" SMTPLB_CONTAINER="$CONTAINER"
}

# Wert aus .env (oder Standard)
cfg() {
  local v=${CFG[$1]:-}
  printf '%s' "${v:-${2:-}}"
}

# Wert aus Umgebung, sonst .env, sonst Standard
setting() {
  local v=${!1:-}
  [[ -n $v ]] || v=${CFG[$1]:-}
  printf '%s' "${v:-${2:-}}"
}

env_default() {
  local e k d c
  for e in "${ENV_KEYS[@]}"; do
    IFS='|' read -r k d c <<<"$e"
    if [[ $k == "$1" ]]; then printf '%s' "$d"; return 0; fi
  done
}

container_exists() { docker inspect "$CONTAINER" >/dev/null 2>&1; }

container_running() {
  [[ $(docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null || true) == true ]]
}

require_running() {
  container_running || die "Container '$CONTAINER' läuft nicht. Starten mit: ./setup.sh start"
}

health_base() {
  local bind port
  bind=$(cfg HTTP_BIND 0.0.0.0)
  port=$(cfg HTTP_PORT 8443)
  case $bind in
    "" | 0.0.0.0 | "::" | "[::]") bind=127.0.0.1 ;;
    \[*) ;;
    *:*) bind="[$bind]" ;;
  esac
  printf 'http://%s:%s' "$bind" "$port"
}

health_json() { curl -fsS --max-time 4 "$(health_base)/api/health" 2>/dev/null; }

json_field() { # json_field <name> <json>  (nur einfache String-/Bool-Felder)
  local re="\"$1\"[[:space:]]*:[[:space:]]*\"?([^\",}]*)"
  [[ $2 =~ $re ]] && printf '%s' "${BASH_REMATCH[1]}"
}

app_version() {
  local v=""
  if container_running; then
    v=$(dc exec -T "$SERVICE" smtplb version 2>/dev/null | tr -d '\r' | tail -n 1) || v=""
  fi
  printf '%s' "${v:-–}"
}

# Einstellung aus der Datenbank des laufenden Dienstes (smtplb get); leer, wenn nicht verfügbar
# (Container läuft nicht oder Image älter als 1.3)
container_get() {
  local v=""
  if container_running; then
    v=$(dc exec -T "$SERVICE" smtplb get "$1" 2>/dev/null | tr -d '\r' | tail -n 1) || v=""
  fi
  printf '%s' "$v"
}

# Geltender Wert: aus der Datenbank; ein Image vor 1.3 kennt "smtplb get" nicht, dann gilt .env
service_value() { # service_value <Name in der DB> <Schlüssel in .env> [Standard]
  if [[ -n $(container_get mail_hostname) ]]; then
    container_get "$1"
  else
    cfg "$2" "${3:-}"
  fi
}

server_ip() {
  local ip=""
  # Quell-IP der Standardroute (hostname -I würde oft eine Docker-Bridge-Adresse zuerst nennen)
  ip=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1) || ip=""
  [[ -n $ip ]] || ip=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -v -e '^127\.' -e '^::1$' -e '^172\.17\.' -e '^$' | head -n 1) || ip=""
  printf '%s' "${ip:-<IP dieses Servers>}"
}

# ---------------------------------------------------------------- Validierung

valid_port() { [[ $1 =~ ^[0-9]{1,5}$ ]] && (( 10#$1 >= 1 && 10#$1 <= 65535 )); }

valid_ipv4() {
  local IFS=. o
  [[ $1 =~ ^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$ ]] || return 1
  for o in $1; do (( 10#$o <= 255 )) || return 1; done
}

valid_ipv6() { [[ $1 =~ ^[0-9A-Fa-f:.]+$ && $1 == *:*:* ]]; }

# Validatoren werden indirekt über ask() aufgerufen
# shellcheck disable=SC2317
v_hostname() {
  local h=${1,,}
  if [[ ! $h =~ ^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$ || $h == *..* ]]; then
    ERRMSG="'$1' ist kein gültiger Hostname"; return 1
  fi
  if [[ $h != *.* ]]; then
    ERRMSG="bitte vollqualifizierten Namen (FQDN) angeben, z. B. relay.example.com"; return 1
  fi
  NORMALIZED=$h
}

# shellcheck disable=SC2317
v_relays() {
  local spec out=() seen=" " host port ip
  local re='^([A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?)(:([0-9]+))?(=([0-9A-Fa-f:.]+))?$'
  for spec in ${1//,/ }; do
    if [[ ! $spec =~ $re ]]; then
      ERRMSG="'$spec' hat nicht das Format host[:port][=öffentliche_IP]"; return 1
    fi
    host=${BASH_REMATCH[1],,}; port=${BASH_REMATCH[4]}; ip=${BASH_REMATCH[6]}
    if [[ -n $port ]] && ! valid_port "$port"; then ERRMSG="ungültiger Port in '$spec'"; return 1; fi
    if [[ -n $ip ]] && ! valid_ipv4 "$ip" && ! valid_ipv6 "$ip"; then
      ERRMSG="ungültige IP in '$spec'"; return 1
    fi
    if [[ $seen == *" $host:${port:-25} "* ]]; then ERRMSG="'$spec' ist doppelt"; return 1; fi
    seen+="$host:${port:-25} "
    out+=("$host${port:+:$port}${ip:+=$ip}")
  done
  if (( ${#out[@]} == 0 )); then ERRMSG="mindestens ein Relay angeben"; return 1; fi
  NORMALIZED=$(IFS=,; printf '%s' "${out[*]}")
}

# _v_netlist <Mindestgröße prüfen 0|1> <Wert>: IPs/Netze, komma- oder leerzeichengetrennt
_v_netlist() {
  local strict=$1 n out=() addr pfx
  for n in ${2//,/ }; do
    addr=${n%%/*}; pfx=""
    [[ $n == */* ]] && pfx=${n#*/}
    if valid_ipv4 "$addr"; then
      if [[ -n $pfx ]] && ! { [[ $pfx =~ ^[0-9]{1,2}$ ]] && (( 10#$pfx >= 0 && 10#$pfx <= 32 )); }; then
        ERRMSG="ungültiges Präfix in '$n' (0–32)"; return 1
      fi
      if (( strict )) && [[ -n $pfx ]] && (( 10#$pfx < 8 )); then
        ERRMSG="'$n' ist zu groß (mindestens /8) – das wäre praktisch ein offenes Relay"; return 1
      fi
    elif valid_ipv6 "$addr"; then
      if [[ -n $pfx ]] && ! { [[ $pfx =~ ^[0-9]{1,3}$ ]] && (( 10#$pfx >= 0 && 10#$pfx <= 128 )); }; then
        ERRMSG="ungültiges Präfix in '$n' (0–128)"; return 1
      fi
      if (( strict )) && [[ -n $pfx ]] && (( 10#$pfx < 32 )); then
        ERRMSG="'$n' ist zu groß (mindestens /32) – das wäre praktisch ein offenes Relay"; return 1
      fi
    else
      ERRMSG="'$n' ist kein gültiges Netz (z. B. 10.0.0.0/8, 192.0.2.10 oder 2001:db8::/32)"; return 1
    fi
    out+=("$n")
  done
  NORMALIZED=$(IFS=,; printf '%s' "${out[*]+"${out[*]}"}")
}

# shellcheck disable=SC2317
v_networks() { _v_netlist 1 "$1"; }

# shellcheck disable=SC2317
v_proxies() { _v_netlist 0 "$1"; }

# Validierung der übrigen .env-Werte (aus Umgebungsvariablen bei der Installation)
# shellcheck disable=SC2317
v_bind() { v_key HTTP_BIND "$1"; }

v_key() {
  local k=$1 v=$2
  NORMALIZED=$v
  case $k in
    SMTP_PORT | SUBMISSION_PORT | HTTP_PORT | DNS_PORT)
      valid_port "$v" || { ERRMSG="$k muss eine Portnummer sein (1–65535)"; return 1; } ;;
    HTTP_BIND)
      valid_ipv4 "$v" || valid_ipv6 "$v" || [[ $v == "::" ]] || { ERRMSG="HTTP_BIND muss eine IP-Adresse sein"; return 1; } ;;
    MESSAGE_SIZE_LIMIT)
      { [[ $v =~ ^[0-9]{1,10}$ ]] && (( 10#$v >= 1048576 && 10#$v <= 1073741824 )); } \
        || { ERRMSG="MESSAGE_SIZE_LIMIT muss eine Zahl (Bytes) zwischen 1048576 (1 MiB) und 1073741824 (1 GiB) sein"; return 1; } ;;
    ADMIN_USER)
      [[ $v =~ ^[A-Za-z0-9._@-]{1,64}$ ]] || { ERRMSG="ADMIN_USER: 1 bis 64 Zeichen, erlaubt sind A-Z a-z 0-9 . _ @ -"; return 1; } ;;
    MAIL_HOSTNAME)
      v_hostname "$v" || { ERRMSG="MAIL_HOSTNAME: $ERRMSG"; return 1; } ;;
    MYNETWORKS)
      v_networks "$v" || { ERRMSG="MYNETWORKS ungültig: $ERRMSG"; return 1; } ;;
    RELAYS)
      v_relays "$v" || { ERRMSG="RELAYS ungültig: $ERRMSG"; return 1; } ;;
    TRUSTED_PROXIES)
      v_proxies "$v" || { ERRMSG="TRUSTED_PROXIES ungültig: $ERRMSG"; return 1; } ;;
    INET_PROTOCOLS)
      [[ $v =~ ^(all|ipv4|ipv6)$ ]] || { ERRMSG="INET_PROTOCOLS muss all, ipv4 oder ipv6 sein"; return 1; } ;;
    TZ)
      [[ $v =~ ^[A-Za-z0-9_+/-]+$ ]] || { ERRMSG="TZ ungültig (z. B. Europe/Berlin)"; return 1; } ;;
    SMTPLB_BRANCH)
      [[ $v =~ ^[A-Za-z0-9._/-]+$ ]] || { ERRMSG="SMTPLB_BRANCH ungültig"; return 1; } ;;
    SMTPLB_CONTAINER)
      [[ -z $v || $v =~ ^[a-z0-9][a-z0-9_-]*$ ]] || { ERRMSG="SMTPLB_CONTAINER ungültig (a-z, 0-9, -, _)"; return 1; } ;;
    SMTPLB_IMAGE | GITHUB_TOKEN)
      [[ $v =~ ^[^[:space:]\#\$\"\'\\]*$ ]] || { ERRMSG="$k darf keine Leerzeichen und keines der Zeichen # \$ \" ' \\ enthalten"; return 1; } ;;
  esac
  return 0
}

# Prüft die vorhandene .env, bevor ein laufender Container ersetzt wird (Tippfehler, $ in Werten).
# Compose würde $VAR in .env-Werten stillschweigend ersetzen und den Wert verfälschen.
check_env() {
  local e k d c v
  for e in "${ENV_KEYS[@]}" "${OPTIONAL_KEYS[@]}" "${SEED_KEYS[@]}"; do
    IFS='|' read -r k d c <<<"$e"
    v=${CFG[$k]:-}
    [[ -n $v ]] || continue
    if [[ $v == *'$'* ]]; then
      die ".env: $k enthält ein \$-Zeichen. Compose würde es als Variable auswerten und den Wert verfälschen. Bitte entfernen."
    fi
    v_key "$k" "$v" && continue
    # Ein Image ab 1.3 startet auch mit ungültigen Startwerten: Es übernimmt, was brauchbar ist, sonst
    # den Standard (strip_seed_keys meldet die Abweichung). Ältere Images starten damit meist nicht.
    if is_seed_key "$k"; then
      if (( ! IMAGE_OLD )); then
        [[ $k != RELAYS ]] || warn "$ERRMSG. Ungültige Einträge werden übersprungen – Relays im Dashboard unter Einstellungen prüfen."
        continue
      fi
      [[ $k == MAIL_HOSTNAME || $k == ADMIN_USER ]] && continue
      [[ $k == MESSAGE_SIZE_LIMIT && $v =~ ^[0-9]+$ ]] && continue
    fi
    die ".env: $ERRMSG"
  done
}

is_seed_key() { [[ " ${SEED_NAMES[*]} " == *" $1 "* ]]; }

# ---------------------------------------------------------------- Eingaben

# ask <VAR> <Frage> <Standard> <Validator> <leer erlaubt 0|1>
ask() {
  local var=$1 question=$2 def=$3 validator=$4 allow_empty=$5 val
  if [[ -n ${!var+x} ]] && [[ -n ${!var} || $allow_empty == 1 ]]; then
    val=${!var}
    if [[ -z $val ]]; then VALUES[$var]=""; return 0; fi
    "$validator" "$val" || die "$var ungültig: $ERRMSG"
    VALUES[$var]=$NORMALIZED
    info "$var=$NORMALIZED (aus Umgebung)"
    return 0
  fi
  if ! is_tty; then
    if [[ -n $def ]] && "$validator" "$def"; then
      VALUES[$var]=$NORMALIZED
      info "$var=$NORMALIZED (Standard)"
      return 0
    fi
    if [[ $allow_empty == 1 ]]; then
      VALUES[$var]=""
      info "$var nicht gesetzt – bleibt leer."
      return 0
    fi
    die "$var fehlt. Ohne Terminal alle Werte als Umgebungsvariablen übergeben (siehe ./setup.sh help)."
  fi
  while true; do
    read -r -p "$question${def:+ [$def]}: " val || die "Eingabe abgebrochen."
    val=${val:-$def}
    if [[ -z $val ]]; then
      if [[ $allow_empty == 1 ]]; then VALUES[$var]=""; return 0; fi
      echo "  Bitte einen Wert eingeben."
      continue
    fi
    if "$validator" "$val"; then VALUES[$var]=$NORMALIZED; return 0; fi
    echo "  Ungültig: $ERRMSG"
  done
}

# Nimmt ADMIN_PASSWORD aus der Umgebung, bevor irgendein Kindprozess (docker, curl ...)
# gestartet wird, damit der Wert nicht in deren Umgebung (/proc/<pid>/environ) landet.
take_password_env() {
  if [[ -n ${ADMIN_PASSWORD:-} ]]; then
    PW_ENV=$ADMIN_PASSWORD
  fi
  unset ADMIN_PASSWORD
}

# Setzt PW (aus ADMIN_PASSWORD oder zweimal verdeckt abgefragt)
read_password() {
  local p1 p2
  if [[ -n $PW_ENV ]]; then
    PW=$PW_ENV
    PW_ENV=""
    (( ${#PW} >= 10 )) || die "ADMIN_PASSWORD muss mindestens 10 Zeichen haben."
    return 0
  fi
  is_tty || die "Kein Terminal: Admin-Passwort über die Umgebungsvariable ADMIN_PASSWORD übergeben."
  while true; do
    read -r -s -p "Admin-Passwort für das Dashboard (min. 10 Zeichen): " p1 || die "Eingabe abgebrochen."
    echo
    if (( ${#p1} < 10 )); then echo "  Zu kurz (mindestens 10 Zeichen)."; continue; fi
    read -r -s -p "Passwort wiederholen: " p2 || die "Eingabe abgebrochen."
    echo
    if [[ $p1 != "$p2" ]]; then echo "  Die Passwörter stimmen nicht überein."; continue; fi
    PW=$p1
    return 0
  done
}

set_admin_password() {
  local out
  if ! out=$(printf '%s\n' "$PW" | dc exec -T "$SERVICE" smtplb set-admin-password 2>&1); then
    PW=""
    printf '%s\n' "$out" >&2
    die "Admin-Passwort konnte nicht gesetzt werden."
  fi
  PW=""
  ok "Admin-Passwort gesetzt."
}

confirm() { # confirm <Frage>  -> 0 bei j/ja
  local a
  read -r -p "$1 [j/N] " a || return 1
  [[ ${a,,} =~ ^(j|ja|y|yes)$ ]]
}

# ---------------------------------------------------------------- Dateien

write_compose() {
  local tmp k d
  tmp=$(mktemp "$DIR/.docker-compose.yml.XXXXXX")
  CLEANUP+=("$tmp")
  {
    cat <<'EOF'
# Von setup.sh erzeugt und bei jedem install/update/start/restart überschrieben.
# Nicht von Hand ändern – Ports, Dashboard-Adresse und Zeitzone gehören in .env, alles andere
# wird im Dashboard unter Einstellungen gepflegt.
# Bewusst kein "env_file": Nur die unten aufgeführten Laufzeit-Einstellungen gelangen in den
# Container (docker inspect, /proc/1/environ). GITHUB_TOKEN und SMTPLB_* bleiben auf dem Host.
# MAIL_HOSTNAME, MYNETWORKS usw. erscheinen hier nur, solange sie als Startwerte in .env stehen.
name: ${SMTPLB_CONTAINER:-smtp-relay}
services:
  smtp-relay:
    image: ${SMTPLB_IMAGE:-ghcr.io/getzorma/smtp-loadbalancer:latest}
    container_name: ${SMTPLB_CONTAINER:-smtp-relay}
    # Host-Netz: Postfix sieht echte Client-IPs (Whitelist) und sendet von der Host-IP
    network_mode: host
    restart: unless-stopped
    init: true
    environment:
EOF
    for k in "${RUNTIME_KEYS[@]}"; do
      # Startwerte nur, wenn gesetzt: an MESSAGE_SIZE_LIMIT="" scheitert der Start eines alten Images
      if is_seed_key "$k" && [[ -z ${CFG[$k]:-} ]]; then continue; fi
      d=$(env_default "$k")
      # shellcheck disable=SC2016  # ${...} ist hier Compose-Syntax, keine Shell-Expansion
      printf '      %s: "${%s:-%s}"\n' "$k" "$k" "$d"
    done
    cat <<'EOF'
    volumes:
      - ./data:/data
    # /run frisch bei jedem Start: keine veralteten PID-Dateien nach docker kill oder Absturz
    tmpfs:
      - /run
    # Härtung (geprüft: Postfix inkl. postqueue/postdrop, Dovecot-Anmeldung und Unbound laufen so)
    cap_drop:
      - NET_RAW
    security_opt:
      - no-new-privileges:true
    stop_grace_period: 30s
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "5"
EOF
  } >"$tmp"
  chmod 644 "$tmp"
  mv -f "$tmp" "$DIR/docker-compose.yml"
}

write_env() {
  local tmp e k d c v
  tmp=$(mktemp "$DIR/.env.XXXXXX")
  CLEANUP+=("$tmp")
  chmod 600 "$tmp"
  {
    printf '# smtp-relay – Konfiguration (erzeugt von setup.sh %s am %s)\n' "$SETUP_VERSION" "$(date '+%Y-%m-%d %H:%M')"
    printf '# Nur Ports, Dashboard-Adresse und Zeitzone. Hostname, erlaubte Netze, Relays, vertraute Proxys,\n'
    printf '# Mailgröße und Admin-Benutzer werden im Dashboard unter Einstellungen geändert.\n'
    printf '# Nach Änderungen: ./setup.sh restart (oder geführt: ./setup.sh reconfigure)\n'
    printf '# Werte ohne Anführungszeichen schreiben; ein $-Zeichen ist nicht erlaubt (Compose würde es auswerten).\n'
    for e in "${ENV_KEYS[@]}"; do
      IFS='|' read -r k d c <<<"$e"
      v=${VALUES[$k]-$d}
      printf '\n# %s\n%s=%s\n' "$c" "$k" "$v"
    done
    # optionale Schlüssel nur, wenn sie bei der Installation gesetzt wurden
    for e in "${OPTIONAL_KEYS[@]}"; do
      IFS='|' read -r k c <<<"$e"
      v=${VALUES[$k]:-}
      [[ -z $v ]] || printf '\n# %s\n%s=%s\n' "$c" "$k" "$v"
    done
    # Startwerte: nach dem ersten erfolgreichen Start entfernt setup.sh diese Zeilen samt Kommentar
    for e in "${SEED_KEYS[@]}"; do
      IFS='|' read -r k c <<<"$e"
      v=${VALUES[$k]:-}
      [[ -z $v ]] || printf '\n# Startwert (wird beim ersten Start übernommen und dann hier entfernt): %s\n%s=%s\n' "$c" "$k" "$v"
    done
  } >"$tmp"
  mv -f "$tmp" "$DIR/.env"
}

# Fehlende Schlüssel (neue Versionen) an .env anhängen, nichts überschreiben.
# Nur die Schlüssel aus ENV_KEYS; optionale Schlüssel und Startwerte werden nie ergänzt.
append_missing_env_keys() {
  local e k d c v added=()
  for e in "${ENV_KEYS[@]}"; do
    IFS='|' read -r k d c <<<"$e"
    [[ $PROMPTED_KEYS == *" $k "* ]] && continue
    [[ -z ${CFG[$k]+x} ]] || continue
    added+=("$e")
  done
  (( ${#added[@]} )) || return 0
  [[ -w "$DIR/.env" ]] || die "Keine Schreibrechte für .env – bitte mit sudo ausführen."
  [[ -z $(tail -c 1 "$DIR/.env") ]] || printf '\n' >>"$DIR/.env"
  printf '\n# Ergänzt von setup.sh %s am %s\n' "$SETUP_VERSION" "$(date '+%Y-%m-%d %H:%M')" >>"$DIR/.env"
  for e in "${added[@]}"; do
    IFS='|' read -r k d c <<<"$e"
    v=${!k:-$d}
    v_key "$k" "$v" || { warn "$ERRMSG – verwende Standard '$d'"; v=$d; }
    printf '# %s\n%s=%s\n' "$c" "$k" "$v" >>"$DIR/.env"
    info "Neue Einstellung in .env: $k=$v"
  done
}

# Ersetzt .env durch <tmp>; mit sudo bleibt der bisherige Besitzer erhalten
replace_env() {
  if [[ $(id -u) == 0 ]]; then chown --reference="$DIR/.env" "$1" 2>/dev/null || true; fi
  mv -f "$1" "$DIR/.env"
}

env_has_key() { # env_has_key <Datei> <KEY>
  grep -qE "^[[:space:]]*(export[[:space:]]+)?$2[[:space:]]*=" "$1" 2>/dev/null
}

# Sichert .env vor einer Änderung nach .env.bak, einmal je Lauf. Enthält .env.bak noch Startwerte,
# die in .env schon fehlen, wird sie für den Rückweg auf ein altes Image gebraucht und nicht
# überschrieben; die Sicherung heißt dann .env.bak.1.
backup_env() {
  local k
  [[ -z $ENV_BACKUP ]] || return 0
  ENV_BACKUP=.env.bak
  for k in "${SEED_NAMES[@]}"; do
    if env_has_key "$DIR/.env.bak" "$k" && ! env_has_key "$DIR/.env" "$k"; then ENV_BACKUP=.env.bak.1; fi
  done
  cp -p "$DIR/.env" "$DIR/$ENV_BACKUP" || die "$ENV_BACKUP konnte nicht angelegt werden – .env bleibt unverändert."
  chmod 600 "$DIR/$ENV_BACKUP"
}

# Entfernt die genannten Schlüssel aus .env, jeweils mit der Kommentarzeile direkt darüber
# (falls es eine gibt). Alle anderen Zeilen bleiben; mehrere Leerzeilen in Folge werden zu einer.
remove_env_keys() { # remove_env_keys <KEY>...
  local keys=" $* " tmp line prev="" have_prev=0 last_blank=0
  local re_key='^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*='
  tmp=$(mktemp "$DIR/.env.XXXXXX")
  CLEANUP+=("$tmp")
  chmod 600 "$tmp"
  _emit() {
    if [[ -z ${1//[[:space:]]/} ]]; then
      if (( last_blank )); then return 0; fi
      last_blank=1
    else
      last_blank=0
    fi
    printf '%s\n' "$1"
  }
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    if [[ $line =~ $re_key && $keys == *" ${BASH_REMATCH[2]} "* ]]; then
      if (( have_prev )) && [[ ! $prev =~ ^[[:space:]]*# ]]; then _emit "$prev"; fi
      have_prev=0
      continue
    fi
    # Hinweise aus der .env von setup.sh bis 1.2, die nicht mehr stimmen
    case $line in
      "# Wird von setup.sh nie überschrieben; neue Einstellungen werden bei Updates unten angehängt.")
        line="# Hostname, erlaubte Netze, Relays, vertraute Proxys, Mailgröße und Admin-Benutzer: im Dashboard unter Einstellungen." ;;
      "# SMTP-Port ohne Anmeldung (nur für MYNETWORKS)") line="# SMTP-Port ohne Anmeldung (nur für die im Dashboard erlaubten Netze)" ;;
    esac
    if (( have_prev )); then _emit "$prev"; fi
    prev=$line
    have_prev=1
  done <"$DIR/.env" >"$tmp"
  if (( have_prev )); then _emit "$prev" >>"$tmp"; fi
  replace_env "$tmp"
}

# Startwerte (Hostname, Netze, Relays …) aus .env entfernen, sobald der Dienst sie in seiner
# Datenbank hat. Läuft nur nach erfolgreichem Start (compose_up -> wait_healthy) und nur, wenn das
# laufende Image das kann (Feld settings_in_db in /api/health) – sonst bleiben sie in .env.
strip_seed_keys() {
  local k present=() unset_opts=() h list
  for k in "${SEED_NAMES[@]}"; do
    [[ -z ${CFG[$k]+x} ]] || present+=("$k")
  done
  (( ${#present[@]} )) || return 0
  list=$(IFS=,; printf '%s' "${present[*]}")
  list=${list//,/, }
  h=$(health_json) || h=""
  if [[ -z $h ]]; then
    warn "Der Dienst antwortet gerade nicht – $list bleiben in .env (erneut: ./setup.sh restart)."
    return 0
  fi
  if [[ $(json_field settings_in_db "$h") != true || -z $(container_get mail_hostname) ]]; then
    warn "Das laufende Image ist älter als 1.3 und liest $list aus .env – die Werte bleiben dort."
    return 0
  fi
  if [[ ! -w "$DIR/.env" || ! -w "$DIR" ]]; then
    warn "Keine Schreibrechte für .env – $list bleiben dort stehen (bitte mit sudo ausführen)."
    return 0
  fi
  report_seed_differences
  backup_env
  # setup.sh bis 1.2 schrieb auch nicht gesetzte optionale Schlüssel hinein (GITHUB_TOKEN=, SMTPLB_BRANCH=main)
  for k in SMTPLB_IMAGE SMTPLB_CONTAINER SMTPLB_BRANCH GITHUB_TOKEN; do
    [[ -n ${CFG[$k]+x} ]] || continue
    case "$k=${CFG[$k]}" in
      "$k=" | "SMTPLB_IMAGE=$DEFAULT_IMAGE" | "SMTPLB_CONTAINER=$DEFAULT_CONTAINER" | SMTPLB_BRANCH=main) unset_opts+=("$k") ;;
    esac
  done
  remove_env_keys "${present[@]}" "${unset_opts[@]+"${unset_opts[@]}"}"
  load_env
  write_compose
  ROLLBACK_NEEDS_ENV=1
  ok "Diese Einstellungen liegen jetzt in der Datenbank; ändern im Dashboard unter Einstellungen. Aus .env entfernt: $list (vorherige Fassung: $ENV_BACKUP)."
  (( ${#unset_opts[@]} == 0 )) || info "  Ebenfalls entfernt, weil leer oder gleich dem Standard: ${unset_opts[*]}"
}

# Vergleichsform einer Einstellung: Reihenfolge, Trennzeichen und Schreibweise einzelner IPs egal
_seed_norm() { # _seed_norm <KEY> <Wert>
  local x out=()
  for x in ${2//,/ }; do
    x=${x,,}
    if [[ $x == *:* ]]; then x=${x%/128}; else x=${x%/32}; fi
    # localhost ist bei den erlaubten Netzen immer dabei und wird nicht gespeichert
    if [[ $1 == MYNETWORKS && ( $x == 127.0.0.0/8 || $x == 127.0.0.1 || $x == ::1 ) ]]; then continue; fi
    out+=("$x")
  done
  (( ${#out[@]} == 0 )) || printf '%s\n' "${out[@]}" | sort -u
}

# Die Datenbank hat Vorrang vor .env: sagen, wenn ein Wert aus .env nicht gilt (nachträglich in
# .env geändert oder ungültig). RELAYS nicht: wirkte schon vor 1.3 nur beim ersten Start.
report_seed_differences() {
  local k cur
  for k in MAIL_HOSTNAME MYNETWORKS TRUSTED_PROXIES MESSAGE_SIZE_LIMIT INET_PROTOCOLS ADMIN_USER; do
    [[ -n ${CFG[$k]:-} ]] || continue
    cur=$(container_get "${k,,}")
    if [[ $k == ADMIN_USER ]]; then
      [[ $cur != "${CFG[$k]}" ]] || continue
    elif [[ $(_seed_norm "$k" "$cur") == "$(_seed_norm "$k" "${CFG[$k]}")" ]]; then
      continue
    fi
    warn "$k: in .env stand '${CFG[$k]}', es gilt aber '$cur' aus der Datenbank. Bei Bedarf im Dashboard unter Einstellungen ändern."
  done
}

prepare_dirs() {
  mkdir -p "$DIR/data" "$DIR/backups"
  chmod 700 "$DIR/backups"
}

# ---------------------------------------------------------------- Docker-Abläufe

registry_login() {
  local token out
  token=$(setting GITHUB_TOKEN "")
  [[ -n $token && $IMAGE == ghcr.io/* ]] || return 0
  if ! out=$(printf '%s\n' "$token" | docker login ghcr.io -u token --password-stdin 2>&1); then
    warn "Anmeldung an ghcr.io fehlgeschlagen (GITHUB_TOKEN prüfen, Scope read:packages):"
    printf '  %s\n' "$out" >&2
  fi
}

pull_image() { # pull_image [strict]  (strict: bei Fehlschlag abbrechen, auch wenn ein lokales Image existiert)
  if [[ $IMAGE != */* ]] && docker image inspect "$IMAGE" >/dev/null 2>&1; then
    info "Lokales Image $IMAGE (kein Registry-Pfad) – kein Pull."
    return 0
  fi
  registry_login
  info "Lade Image $IMAGE ..."
  if dc pull --quiet "$SERVICE"; then
    ok "Image aktuell."
    return 0
  fi
  if [[ ${1:-} != strict ]] && docker image inspect "$IMAGE" >/dev/null 2>&1; then
    warn "Image konnte nicht geladen werden – verwende das vorhandene lokale Image $IMAGE."
    return 0
  fi
  die "Image $IMAGE konnte nicht geladen werden${1:+ – der laufende Container bleibt unverändert}. Netzwerk prüfen; ist das Repository privat, GITHUB_TOKEN (read:packages) in .env setzen."
}

check_container_conflict() {
  local wd
  container_exists || return 0
  wd=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' "$CONTAINER" 2>/dev/null || true)
  if [[ $wd != "$DIR" ]]; then
    die "Es gibt bereits einen Container '$CONTAINER'${wd:+ (aus $wd)}. Entfernen (docker rm -f $CONTAINER; Daten in data/ bleiben) oder in .env SMTPLB_CONTAINER ändern."
  fi
}

# Wartet, bis /api/health antwortet UND der Container dabei stabil läuft
# (wegen Host-Netz könnte sonst ein fremder Prozess auf dem Port antworten).
wait_healthy() {
  local url deadline st rc0 rc status restarts ok_since="" crashed=0
  url="$(health_base)/api/health"
  deadline=$((SECONDS + HEALTH_TIMEOUT))
  rc0=$(docker inspect -f '{{.RestartCount}}' "$CONTAINER" 2>/dev/null || echo 0)
  info "Warte, bis der Dienst antwortet (max. ${HEALTH_TIMEOUT} s) ..."
  while (( SECONDS < deadline )); do
    st=$(docker inspect -f '{{.State.Status}} {{.RestartCount}}' "$CONTAINER" 2>/dev/null || echo "fehlt 0")
    status=${st% *}
    restarts=${st##* }
    rc=$((restarts - rc0))
    if [[ $status != running && $status != created && $status != restarting ]] || (( rc > 0 )); then
      err "Container ist abgestürzt (Status: $status, Neustarts: $rc)."
      crashed=1
      break
    fi
    if [[ $status == running ]] && curl -fsS --max-time 3 "$url" >/dev/null 2>&1; then
      [[ -n $ok_since ]] || ok_since=$SECONDS
      if (( SECONDS - ok_since >= 6 )); then
        ok "Dienst läuft ($url)."
        return 0
      fi
    else
      ok_since=""
    fi
    sleep 2
  done
  (( crashed )) || err "Dienst antwortet nach ${HEALTH_TIMEOUT} s nicht stabil unter $url."
  printf -- '--- letzte Logzeilen ---\n' >&2
  dc logs --no-color --tail 40 "$SERVICE" >&2 || true
  printf -- '------------------------\n' >&2
  return 1
}

# Wird von cmd_update gesetzt, sobald ein altes Image zum Zurückkehren existiert
ROLLBACK_INFO=()
ROLLBACK_TAG=""         # Tag des bisherigen Images
ROLLBACK_PULL=""        # Digest, falls es kein Tag gibt
ROLLBACK_NEEDS_ENV=0    # 1 = Startwerte in diesem Lauf aus .env entfernt (strip_seed_keys)

print_rollback() {
  local restore="" self
  (( ${#ROLLBACK_INFO[@]} )) || return 0
  self=$(printf '%q' "$SELF")
  (( ! ROLLBACK_NEEDS_ENV )) || restore="cp -p $(printf '%q' "$DIR/$ENV_BACKUP") $(printf '%q' "$DIR/.env") && "
  {
    printf '%s\n' "${ROLLBACK_INFO[@]}"
    if [[ -n $ROLLBACK_TAG ]]; then
      printf 'Zurück zur bisherigen Version:  docker tag %s %s && %s%s restart\n' "$ROLLBACK_TAG" "$IMAGE" "$restore" "$self"
      printf '(Der nächste ./setup.sh update lädt wieder das neueste Image.)\n'
    elif [[ -n $ROLLBACK_PULL ]]; then
      printf 'Zurück zur bisherigen Version:  %sdocker pull %s   (danach in .env SMTPLB_IMAGE auf diesen Digest setzen und ./setup.sh restart)\n' "$restore" "$ROLLBACK_PULL"
    fi
    if (( ROLLBACK_NEEDS_ENV )); then
      printf 'Ältere Images lesen Hostname, Netze usw. aus .env, deshalb gehört %s dazu. Seither im Dashboard geänderte Werte stehen nicht darin.\n' "$ENV_BACKUP"
    fi
  } >&2
}

# Setzt IMAGE_OLD. Ein Image vor 1.3 würde ohne die Startwerte in .env mit Standardwerten starten
# und Mails aller internen Systeme abweisen – dann lieber den laufenden Container behalten.
check_image_env() {
  local k p re
  IMAGE_OLD=0
  docker image inspect "$IMAGE" >/dev/null 2>&1 || return 0
  p=/opt/smtplb/smtplb
  docker run --rm --network none --entrypoint sh "$IMAGE" -c "[ -f $p/config.py ] && [ ! -f $p/settings.py ]" >/dev/null 2>&1 \
    || return 0
  IMAGE_OLD=1
  for k in "${SEED_NAMES[@]}"; do
    [[ -z ${CFG[$k]+x} ]] || return 0
  done
  err "Das Image $IMAGE ist älter als 1.3 und liest Hostname, erlaubte Netze usw. aus .env; dort stehen sie nicht mehr."
  if env_has_key "$DIR/.env.bak" MAIL_HOSTNAME; then
    re=$(IFS='|'; printf '%s' "${SEED_NAMES[*]}")
    info "  Aus der Sicherung zurückholen:  grep -E '^($re)=' $(printf '%q' "$DIR/.env.bak") >> $(printf '%q' "$DIR/.env")" >&2
    info "  Danach den Befehl wiederholen. Seither im Dashboard geänderte Werte vorher in .env anpassen." >&2
  else
    info "  MAIL_HOSTNAME, MYNETWORKS, TRUSTED_PROXIES und ADMIN_USER in .env eintragen, dann den Befehl wiederholen." >&2
  fi
  die "Nichts gestartet – ein laufender Container bleibt unverändert."
}

compose_up() { # compose_up [weitere Optionen]
  check_image_env
  check_env
  dc up -d --remove-orphans "$@" || { print_rollback; die "docker compose up ist fehlgeschlagen."; }
  wait_healthy || { print_rollback; die "Der Container ist nicht betriebsbereit. Logs: ./setup.sh logs"; }
  strip_seed_keys
}

repo_of() { # Image-Referenz ohne Tag/Digest
  local r=${1%%@*} last
  last=${r##*/}
  [[ $last == *:* ]] && r=${r%:*}
  printf '%s' "$r"
}

# Nur alte, unbenannte Images dieses Repos entfernen (kein globales prune)
prune_old_images() {
  local old_id=$1 repo id tags digests cands=() removed=0
  repo=$(repo_of "$IMAGE")
  [[ -n $old_id ]] && cands+=("$old_id")
  while IFS= read -r id; do
    [[ -n $id ]] && cands+=("$id")
  done < <(docker image ls --filter dangling=true --no-trunc --format '{{.ID}}' 2>/dev/null || true)
  for id in "${cands[@]+"${cands[@]}"}"; do
    tags=$(docker image inspect -f '{{len .RepoTags}}' "$id" 2>/dev/null) || continue
    [[ $tags == 0 ]] || continue
    if [[ $id != "$old_id" ]]; then
      digests=$(docker image inspect -f '{{range .RepoDigests}}{{.}} {{end}}' "$id" 2>/dev/null || true)
      [[ " $digests" == *" $repo@"* ]] || continue
    fi
    docker image rm "$id" >/dev/null 2>&1 && removed=$((removed + 1))
  done
  (( removed == 0 )) || ok "$removed altes Image entfernt."
}

# ---------------------------------------------------------------- self-update

curl_download() { # curl_download <url> <ziel> [token]
  local url=$1 out=$2 token=${3:-}
  local -a opts=(-fsSL --connect-timeout 10 --max-time 60 --retry 2 --proto-redir "=https" -o "$out")
  if [[ -n $token ]]; then
    # Token über stdin an curl, damit er nicht in der Prozessliste steht
    printf 'header = "Authorization: Bearer %s"\nheader = "Accept: application/vnd.github.raw"\nheader = "X-GitHub-Api-Version: 2022-11-28"\n' "$token" \
      | curl -K - "${opts[@]}" "$url"
  else
    curl "${opts[@]}" "$url"
  fi
}

validate_script() {
  local f=$1 first=""
  [[ -s $f ]] || { warn "Heruntergeladene setup.sh ist leer."; return 1; }
  IFS= read -r first <"$f" || true
  if [[ ! $first =~ ^\#\!.*[/[:space:]]bash([[:space:]].*)?$ ]]; then
    warn "Heruntergeladene Datei ist kein Bash-Skript (erste Zeile: '${first//[^[:print:]]/?}')."
    return 1
  fi
  grep -qxF "$MARKER" "$f" || { warn "Heruntergeladene Datei ist keine setup.sh dieses Projekts (Markierung fehlt)."; return 1; }
  bash -n "$f" 2>/dev/null || { warn "Heruntergeladene setup.sh enthält Syntaxfehler."; return 1; }
  grep -qxF 'main "$@"' "$f" || { warn "Heruntergeladene setup.sh ist unvollständig (Einstiegspunkt fehlt)."; return 1; }
  return 0
}

# self_update [reexec]  -> 0 = ersetzt, 1 = Fehler, 2 = bereits aktuell
self_update() {
  local mode=${1:-} branch token url tmp new_ver
  branch=$(setting SMTPLB_BRANCH main)
  [[ $branch =~ ^[A-Za-z0-9._/-]+$ ]] || { warn "SMTPLB_BRANCH ungültig: '$branch'"; return 1; }
  token=$(setting GITHUB_TOKEN "")
  url=$(setting SMTPLB_SETUP_URL "")
  if [[ -z $url ]]; then
    if [[ -n $token ]]; then
      url="https://api.github.com/repos/$GITHUB_REPO/contents/setup.sh?ref=$branch"
    else
      url="https://raw.githubusercontent.com/$GITHUB_REPO/$branch/setup.sh"
    fi
  else
    token="" # Token nie an fremde URLs senden
  fi
  [[ -w "$DIR" && -w "$SELF" ]] || { warn "Keine Schreibrechte für $SELF – self-update übersprungen (sudo?)."; return 1; }
  tmp=$(mktemp "$DIR/.setup.sh.new.XXXXXX") || { warn "Temporäre Datei konnte nicht angelegt werden."; return 1; }
  CLEANUP+=("$tmp")
  info "Prüfe auf neue setup.sh ($url) ..."
  if ! curl_download "$url" "$tmp" "$token"; then
    if [[ -n $token ]]; then
      warn "Download der setup.sh fehlgeschlagen (GITHUB_TOKEN und SMTPLB_BRANCH prüfen)."
    else
      warn "Download der setup.sh fehlgeschlagen (Netzwerk prüfen; bei privatem Repository GITHUB_TOKEN in .env setzen)."
    fi
    return 1
  fi
  validate_script "$tmp" || return 1
  if cmp -s "$tmp" "$SELF"; then
    rm -f "$tmp"
    ok "setup.sh ist bereits aktuell (Version $SETUP_VERSION)."
    return 2
  fi
  new_ver=$(grep -m1 -E '^SETUP_VERSION=' "$tmp" | cut -d= -f2- | tr -d '"'"'" || true)
  cp -p "$SELF" "$DIR/.setup.sh.bak" || { warn "Sicherung .setup.sh.bak konnte nicht angelegt werden."; return 1; }
  chmod --reference="$SELF" "$tmp" 2>/dev/null || chmod 755 "$tmp"
  if [[ $(id -u) == 0 ]]; then chown --reference="$SELF" "$tmp" 2>/dev/null || true; fi
  mv -f "$tmp" "$SELF" || { warn "setup.sh konnte nicht ersetzt werden."; return 1; }
  ok "setup.sh aktualisiert: $SETUP_VERSION → ${new_ver:-?} (vorherige Version: .setup.sh.bak)"
  if [[ $mode == reexec ]]; then
    info "Starte die neue setup.sh ..."
    export SMTPLB_SELF_UPDATED=1
    exec bash "$SELF" "${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"}"
  fi
  return 0
}

# ---------------------------------------------------------------- Befehle

port_in_use() { # port_in_use <port> [udp]
  local p=$1
  if command -v ss >/dev/null 2>&1; then
    [[ -n $(ss -Htln "sport = :$p" 2>/dev/null) ]] && return 0
    [[ ${2:-} == udp && -n $(ss -Huln "sport = :$p" 2>/dev/null) ]] && return 0
    return 1
  fi
  timeout 2 bash -c ": </dev/tcp/127.0.0.1/$p" 2>/dev/null
}

check_ports() {
  local busy=() k p
  container_running && return 0
  for k in SMTP_PORT SUBMISSION_PORT HTTP_PORT DNS_PORT; do
    p=${VALUES[$k]:-$(cfg "$k" "$(env_default "$k")")}
    if port_in_use "$p" "$([[ $k == DNS_PORT ]] && echo udp)"; then
      warn "Port $p ($k) ist auf diesem Server bereits belegt."
      busy+=("$p")
    fi
  done
  (( ${#busy[@]} )) || return 0
  info "  Läuft z. B. ein lokaler Mailserver? Prüfen mit: sudo ss -ltunp | grep -E ':($(IFS='|'; echo "${busy[*]}"))\\b'"
  info "  Postfix/Exim abschalten: sudo systemctl disable --now postfix   (bzw. exim4)"
  info "  Oder andere Ports als Umgebungsvariable bzw. später in .env setzen (SMTP_PORT, SUBMISSION_PORT, HTTP_PORT, DNS_PORT)."
  if is_tty; then
    confirm "Trotzdem fortfahren?" || die "Abgebrochen."
  else
    warn "Fahre trotzdem fort – der Container startet nur, wenn die Ports frei sind."
  fi
}

print_summary() {
  local ip port bind relays nets host user
  ip=$(server_ip)
  port=$(cfg HTTP_PORT 8443)
  bind=$(cfg HTTP_BIND 0.0.0.0)
  host=$(service_value mail_hostname MAIL_HOSTNAME)
  user=$(service_value admin_user ADMIN_USER admin)
  nets=$(service_value mynetworks MYNETWORKS)
  relays=$(service_value relays RELAYS)
  head1 "Installation abgeschlossen."
  case $bind in
    0.0.0.0 | "::" | "[::]" | "") info "  Dashboard:   http://${ip}:${port}/   (Benutzer: ${user:-?})" ;;
    *) info "  Dashboard:   http://${bind}:${port}/   (Benutzer: ${user:-?}, nur auf dieser Adresse erreichbar)" ;;
  esac
  info "  Hostname:    ${host:-?}"
  info "  SMTP:        Port $(cfg SMTP_PORT 25) – ohne Anmeldung für: 127.0.0.1, ::1${nets:+, $nets}"
  info "  Submission:  Port $(cfg SUBMISSION_PORT 587) – STARTTLS + Anmeldung (Benutzer im Dashboard anlegen)"
  if (( IMAGE_OLD )); then
    info "  Daten:       $DIR/data   Konfiguration: $DIR/.env (dieses ältere Image liest auch Hostname und Netze dort)"
  else
    info "  Daten:       $DIR/data   Konfiguration: $DIR/.env (nur Ports, Dashboard-Adresse, Zeitzone)"
    info "  Hostname, erlaubte Netze und Relays stehen in der Datenbank; ändern im Dashboard unter Einstellungen."
  fi
  head1 "Wichtig:"
  if [[ -n $relays ]]; then
    info "  1. Alle Relays (${relays}) müssen die IP dieses Servers ($ip) whitelisten."
  else
    info "  1. Noch keine Relays: im Dashboard unter Einstellungen anlegen. Bis dahin werden Mails"
    info "     angenommen und zurückgestellt. Die Relays müssen die IP dieses Servers ($ip) whitelisten."
  fi
  case $bind in
    0.0.0.0 | "::" | "[::]" | "")
      info "  2. Port $port ist unverschlüsseltes HTTP und gehört hinter den Reverse-Proxy (Caddy)."
      info "     Per Firewall nur für die Proxy-IP freigeben und die Proxy-IP im Dashboard unter"
      info "     Einstellungen > Server > Vertraute Proxys eintragen."
      info "     Nur lokal erreichbar machen: ./setup.sh reconfigure (Dashboard hört auf 127.0.0.1)" ;;
    *)
      info "  2. Das Dashboard (unverschlüsseltes HTTP) hört nur auf $bind. Für andere Adressen:"
      info "     ./setup.sh reconfigure (oder HTTP_BIND in .env ändern, dann ./setup.sh restart)" ;;
  esac
  info "  3. Updates: ./setup.sh update    Sicherung: ./setup.sh backup    Hilfe: ./setup.sh help"
}

cmd_install() {
  local fresh=1 e k d c v
  take_password_env
  check_docker
  require_writable
  # vor load_env: das exportiert SMTPLB_IMAGE/SMTPLB_CONTAINER auch, wenn nur der Standard gilt
  for k in SMTPLB_IMAGE SMTPLB_CONTAINER; do VALUES[$k]=${!k:-}; done
  load_env
  if is_installed; then
    fresh=0
    head1 "Bestehende Installation in $DIR gefunden – .env bleibt unverändert."
    for k in "${SEED_NAMES[@]}"; do
      if [[ -n ${!k:-} && ${!k} != "${CFG[$k]:-}" ]]; then
        warn "$k aus der Umgebung wird ignoriert – bei einer bestehenden Installation im Dashboard unter Einstellungen ändern."
      fi
    done
    append_missing_env_keys
    load_env
  else
    head1 "Installation von smtp-relay nach $DIR"
    check_container_conflict
    # Nicht abgefragte Werte: Umgebungsvariable oder Standard
    for e in "${ENV_KEYS[@]}"; do
      IFS='|' read -r k d c <<<"$e"
      [[ $PROMPTED_KEYS == *" $k "* ]] && continue
      v=${!k:-$d}
      v_key "$k" "$v" || die "$ERRMSG"
      VALUES[$k]=$NORMALIZED
    done
    # Optionale Schlüssel (Branch, Token) und nicht abgefragte Startwerte (vertraute
    # Proxys, Mailgröße …) nur, wenn sie in der Umgebung gesetzt sind; sonst gilt der Standard
    for k in SMTPLB_BRANCH GITHUB_TOKEN TRUSTED_PROXIES MESSAGE_SIZE_LIMIT INET_PROTOCOLS ADMIN_USER; do
      v=${!k:-}
      [[ -n $v ]] || continue
      v_key "$k" "$v" || die "$ERRMSG"
      VALUES[$k]=$NORMALIZED
    done
    check_ports
    local def_host
    def_host=$(hostname -f 2>/dev/null || uname -n)
    if is_tty; then
      info "Hostname, Relays und erlaubte Netze werden beim ersten Start in die Datenbank übernommen"
      info "und danach im Dashboard unter Einstellungen geändert."
    fi
    ask MAIL_HOSTNAME "Hostname (FQDN) dieses Loadbalancers" "${def_host,,}" v_hostname 0
    if is_tty && [[ -z ${RELAYS+x} ]]; then
      info "Relays (optional): kommagetrennt, Format host[:port][=öffentliche_IP], z. B. mx1.example.com,mx2.example.com:2525"
      info "Leer lassen, um die Relays später im Dashboard unter Einstellungen anzulegen."
    fi
    ask RELAYS "Relays" "" v_relays 1
    if is_tty && [[ -z ${MYNETWORKS+x} ]]; then
      info "Netze, die über Port ${VALUES[SMTP_PORT]} ohne Anmeldung senden dürfen (CIDR, kommagetrennt;"
      info "leer = nur localhost, alle anderen brauchen einen SMTP-Benutzer auf Port ${VALUES[SUBMISSION_PORT]})"
    fi
    ask MYNETWORKS "Erlaubte Netze" "" v_networks 1
    if is_tty && [[ -z ${HTTP_BIND+x} ]]; then
      info "Dashboard-Adresse: 0.0.0.0 = von außen erreichbar (Reverse-Proxy auf anderem Server),"
      info "127.0.0.1 = nur lokal (Reverse-Proxy auf diesem Server oder SSH-Tunnel)"
    fi
    ask HTTP_BIND "Dashboard hört auf" "0.0.0.0" v_bind 0
    read_password
    write_env
    ok ".env angelegt (nur für den Besitzer lesbar; Startwerte werden nach dem ersten Start daraus entfernt)."
    load_env
  fi

  prepare_dirs
  write_compose
  ok "docker-compose.yml geschrieben."
  check_container_conflict
  pull_image
  compose_up

  if (( fresh )); then
    set_admin_password
  elif [[ -n $PW_ENV ]]; then
    read_password
    set_admin_password
  else
    local me
    me=$(curl -fsS --max-time 4 "$(health_base)/api/me" 2>/dev/null || true)
    if [[ $(json_field password_set "$me") == false ]]; then
      if is_tty; then
        info "Es ist noch kein Admin-Passwort gesetzt."
        read_password
        set_admin_password
      else
        warn "Es ist noch kein Admin-Passwort gesetzt: ./setup.sh passwd"
      fi
    fi
  fi
  print_summary
}

cmd_update() {
  local no_self=0 a rc=0 old_ver old_id new_ver new_id
  for a in "$@"; do
    case $a in
      --no-self-update) no_self=1 ;;
      *) die "Unbekannte Option für update: $a" ;;
    esac
  done
  require_installed
  require_writable
  load_env
  if (( no_self == 0 )) && [[ ${SMTPLB_SELF_UPDATED:-} != 1 ]]; then
    need_cmd curl
    self_update reexec || rc=$?
    (( rc != 1 )) || warn "Fahre mit der aktuellen setup.sh ($SETUP_VERSION) fort."
  fi
  check_docker
  head1 "Update von smtp-relay (setup.sh $SETUP_VERSION)"
  append_missing_env_keys
  load_env
  write_compose
  check_container_conflict
  old_ver=$(app_version)
  old_id=$(docker inspect -f '{{.Image}}' "$CONTAINER" 2>/dev/null || true)
  hold_previous "$old_id"
  pull_image strict
  prepare_rollback "$old_id" "$old_ver"
  compose_up
  new_ver=$(app_version)
  new_id=$(docker inspect -f '{{.Image}}' "$CONTAINER" 2>/dev/null || true)
  if [[ -n $old_id && $old_id != "$new_id" ]]; then
    prune_old_images "$old_id"
  else
    prune_old_images ""
  fi
  if [[ $old_id == "$new_id" ]]; then
    ok "Version: $new_ver (Image unverändert)"
  else
    ok "Version: $old_ver → $new_ver"
    print_rollback
  fi
}

# Rückweg bei einem Update. Wichtig: Das bisherige Image muss VOR dem Pull ein zweites Tag
# bekommen, sonst kann Docker es entfernen, sobald das Tag auf das neue Image zeigt.
HOLD_REF=""
OLD_DIGEST=""
hold_previous() { # hold_previous <alte Image-ID>
  local ref
  HOLD_REF=""
  OLD_DIGEST=""
  [[ -n $1 && $IMAGE != *@* ]] || return 0
  OLD_DIGEST=$(docker image inspect -f '{{range .RepoDigests}}{{.}} {{end}}' "$1" 2>/dev/null || true)
  ref="$(repo_of "$IMAGE"):previous-pending"
  if docker tag "$1" "$ref" 2>/dev/null; then HOLD_REF=$ref; fi
}

# Nach dem Pull: bei geändertem Image als <repo>:previous behalten und Rückweg
# (ID, Digest, Befehl) merken. Ausgegeben wird er bei Fehlern und nach dem Update.
prepare_rollback() { # prepare_rollback <alte Image-ID> <alte Version>
  local old_id=$1 old_ver=$2 cur_id prev_ref
  ROLLBACK_INFO=()
  ROLLBACK_TAG=""
  ROLLBACK_PULL=""
  cur_id=$(docker image inspect -f '{{.Id}}' "$IMAGE" 2>/dev/null || true)
  if [[ -z $old_id || $old_id == "$cur_id" ]]; then
    [[ -z $HOLD_REF ]] || docker image rm "$HOLD_REF" >/dev/null 2>&1 || true
    return 0
  fi
  ROLLBACK_INFO=("Bisheriges Image: $old_id (Version $old_ver)${OLD_DIGEST:+, Digest: ${OLD_DIGEST% }}")
  prev_ref="$(repo_of "$IMAGE"):previous"
  if [[ -n $HOLD_REF && $prev_ref != "$IMAGE" ]] && docker tag "$HOLD_REF" "$prev_ref" 2>/dev/null; then
    docker image rm "$HOLD_REF" >/dev/null 2>&1 || true
    ROLLBACK_TAG=$prev_ref
    return 0
  fi
  [[ -z $HOLD_REF ]] || docker image rm "$HOLD_REF" >/dev/null 2>&1 || true
  ROLLBACK_PULL=${OLD_DIGEST%% *}
}

cmd_self_update() {
  (( $# == 0 )) || die "self-update kennt keine Optionen."
  need_cmd curl
  load_env
  local rc=0
  self_update || rc=$?
  case $rc in
    0 | 2) return 0 ;;
    *) die "self-update fehlgeschlagen – setup.sh bleibt unverändert." ;;
  esac
}

cmd_passwd() {
  take_password_env
  require_installed
  check_docker
  load_env
  require_running
  read_password
  set_admin_password
  info "Benutzername für das Dashboard: $(service_value admin_user ADMIN_USER admin)"
}

cmd_status() { # Rückgabe 1, wenn der Dienst nicht läuft oder nicht antwortet (für Monitoring)
  local h ver queue img user k left=() rc=0
  require_installed
  check_docker
  load_env
  head1 "smtp-relay – Status ($DIR)"
  info "setup.sh:   $SETUP_VERSION"
  img=$(docker image inspect -f '{{slice .Id 7 19}}, erstellt {{slice .Created 0 10}}' "$IMAGE" 2>/dev/null) \
    || img="lokal nicht vorhanden"
  info "Image:      $IMAGE ($img)"
  echo
  if ! container_exists; then
    warn "Container '$CONTAINER' existiert nicht. Starten mit: ./setup.sh start"
    return 1
  fi
  dc ps -a
  echo
  if h=$(health_json); then
    ver=$(json_field version "$h" || true)
    ok "Dashboard antwortet: $(health_base)/  (Version ${ver:-?})"
  else
    warn "Dashboard antwortet nicht unter $(health_base)/api/health"
    rc=1
  fi
  if container_running; then
    info "Hostname:   $(service_value mail_hostname MAIL_HOSTNAME '?')"
    info "Dashboard-Benutzer: $(service_value admin_user ADMIN_USER admin)  (Passwort vergessen: ./setup.sh passwd)"
    queue=$(dc exec -T "$SERVICE" sh -c 'postqueue -p 2>/dev/null | tail -n 1' 2>/dev/null | tr -d '\r' || true)
    case $queue in
      *"is empty"*) info "Warteschlange: leer" ;;
      "") info "Warteschlange: unbekannt (siehe Dashboard)" ;;
      *) info "Warteschlange: ${queue#-- }  (Details im Dashboard)" ;;
    esac
  fi
  for k in "${SEED_NAMES[@]}"; do
    [[ -z ${CFG[$k]+x} ]] || left+=("$k")
  done
  if (( ${#left[@]} )); then
    if [[ $(json_field settings_in_db "${h:-}") == true ]]; then
      info "Hinweis: .env enthält noch ${left[*]}. Es gelten die Werte im Dashboard;"
      info "  ./setup.sh restart räumt .env auf."
    else
      info "Hinweis: ${left[*]} stehen noch in .env. Der Dienst übernimmt sie beim ersten Start"
      info "  mit einem Image ab 1.3 in die Datenbank, danach entfernt setup.sh sie dort."
    fi
  fi
  return "$rc"
}

cmd_logs() {
  local follow=()
  case ${1:-} in
    "") ;;
    -f | --follow) follow=(-f) ;;
    *) die "Unbekannte Option für logs: $1" ;;
  esac
  require_installed
  check_docker
  load_env
  info "(Mail-Log zusätzlich in $DIR/data/log/mail.log)"
  trap - INT  # logs -f wird normal mit Strg-C beendet
  dc logs --tail 200 "${follow[@]+"${follow[@]}"}" "$SERVICE"
}

cmd_start() {
  require_installed
  require_writable
  check_docker
  load_env
  write_compose
  check_container_conflict
  check_ports
  docker image inspect "$IMAGE" >/dev/null 2>&1 || pull_image
  compose_up
}

cmd_stop() {
  require_installed
  check_docker
  load_env
  dc stop
  ok "Container angehalten (Daten und Warteschlange bleiben in data/)."
}

# Setzt KEY=VALUE in .env: vorhandene Zeilen werden ersetzt, sonst wird angehängt.
# Kommentare und alle anderen Zeilen bleiben unverändert.
set_env_key() {
  local key=$1 val=$2 tmp line found=0
  local re="^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*="
  tmp=$(mktemp "$DIR/.env.XXXXXX")
  CLEANUP+=("$tmp")
  chmod 600 "$tmp"
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    if [[ $line =~ $re ]]; then
      (( found )) || printf '%s=%s\n' "$key" "$val"
      found=1
    else
      printf '%s\n' "$line"
    fi
  done <"$DIR/.env" >"$tmp"
  (( found )) || printf '%s=%s\n' "$key" "$val" >>"$tmp"
  replace_env "$tmp"
}

# Fragt einen Wert neu ab, vorbelegt mit dem aktuellen Wert aus .env (im Terminal editierbar).
# Eine gleichnamige Umgebungsvariable gewinnt; ohne Terminal bleibt der Wert unverändert.
v_any() { v_key "$1" "$2"; } # Prüfung passend zum Schlüssel

reask() { # reask <KEY> <Frage> <leer erlaubt 0|1>
  local var=$1 question=$2 allow_empty=$3 cur val
  cur=$(cfg "$var" "$(env_default "$var")")
  # TZ ist oft allgemein exportiert: im Terminal trotzdem fragen
  if [[ -n ${!var+x} ]] && ! { [[ $var == TZ ]] && is_tty; }; then
    val=${!var}
    if [[ -z $val ]]; then
      [[ $allow_empty == 1 ]] || die "$var darf nicht leer sein."
      VALUES[$var]=""
    else
      v_any "$var" "$val" || die "$var ungültig: $ERRMSG"
      VALUES[$var]=$NORMALIZED
    fi
    info "$var=${VALUES[$var]} (aus Umgebung)"
    return 0
  fi
  if ! is_tty; then VALUES[$var]=$cur; return 0; fi
  while true; do
    read -r -e -i "$cur" -p "$question: " val || die "Eingabe abgebrochen."
    val=${val#"${val%%[![:space:]]*}"}; val=${val%"${val##*[![:space:]]}"}
    if [[ -z $val ]]; then
      if [[ $allow_empty == 1 ]]; then VALUES[$var]=""; return 0; fi
      echo "  Bitte einen Wert eingeben."
      continue
    fi
    if v_any "$var" "$val"; then VALUES[$var]=$NORMALIZED; return 0; fi
    echo "  Ungültig: $ERRMSG"
  done
}

cmd_reconfigure() {
  local k p changed=() busy=() own=" " want_pw=0
  local -a keys=(HTTP_BIND HTTP_PORT SMTP_PORT SUBMISSION_PORT DNS_PORT TZ)
  take_password_env
  require_installed
  require_writable
  check_docker
  load_env
  [[ -w "$DIR/.env" ]] || die "Keine Schreibrechte für .env – bitte mit sudo ausführen."
  head1 "Konfiguration von smtp-relay in $DIR ändern"
  info "Hier: Dashboard-Adresse, Ports und Zeitzone (.env). Hostname, erlaubte Netze, vertraute Proxys,"
  info "Mailgröße, IP-Protokolle, Admin-Benutzername und Relays stehen im Dashboard unter Einstellungen."
  if is_tty; then
    info "Die aktuellen Werte sind vorbelegt: Enter übernimmt, sonst die Zeile ändern."
  fi
  is_tty && info "Dashboard-Adresse: 0.0.0.0 = von außen erreichbar, 127.0.0.1 = nur lokal"
  reask HTTP_BIND "Dashboard hört auf" 0
  reask HTTP_PORT "Dashboard-Port (HTTP)" 0
  reask SMTP_PORT "SMTP-Port ohne Anmeldung (erlaubte Netze)" 0
  reask SUBMISSION_PORT "Submission-Port (STARTTLS + Anmeldung)" 0
  reask DNS_PORT "Port des internen DNS-Resolvers (nur 127.0.0.1)" 0
  reask TZ "Zeitzone (z. B. Europe/Berlin)" 0
  if [[ -n $PW_ENV ]]; then
    want_pw=1
  elif is_tty && confirm "Admin-Passwort für das Dashboard neu setzen?"; then
    want_pw=1
  fi

  for k in "${keys[@]}"; do
    [[ ${VALUES[$k]} == "$(cfg "$k" "$(env_default "$k")")" ]] || changed+=("$k")
  done
  if (( ${#changed[@]} == 0 && want_pw == 0 )); then
    ok "Keine Änderungen."
    return 0
  fi
  if (( ${#changed[@]} )); then
    # Die vier Ports müssen verschieden sein; neue Ports dürfen nicht schon belegt sein
    for k in HTTP_PORT SMTP_PORT SUBMISSION_PORT DNS_PORT; do
      for p in HTTP_PORT SMTP_PORT SUBMISSION_PORT DNS_PORT; do
        [[ $k == "$p" || $((10#${VALUES[$k]})) != $((10#${VALUES[$p]})) ]] \
          || die "$k und $p haben denselben Port (${VALUES[$k]})."
      done
    done
    # (Ports, die der eigene Container gerade benutzt, werden beim Neustart frei)
    if container_running; then
      for k in HTTP_PORT SMTP_PORT SUBMISSION_PORT DNS_PORT; do own+="$((10#$(cfg "$k" "$(env_default "$k")"))) "; done
    fi
    for k in "${changed[@]}"; do
      [[ $k == *_PORT ]] || continue
      [[ $own != *" $((10#${VALUES[$k]})) "* ]] || continue
      if port_in_use "${VALUES[$k]}" "$([[ $k == DNS_PORT ]] && echo udp)"; then
        warn "Port ${VALUES[$k]} ($k) ist auf diesem Server bereits belegt."
        busy+=("${VALUES[$k]}")
      fi
    done
    head1 "Änderungen:"
    for k in "${changed[@]}"; do
      info "  $k: '$(cfg "$k" "$(env_default "$k")")' -> '${VALUES[$k]}'"
    done
    if (( ${#busy[@]} )); then
      info "  Prüfen mit: sudo ss -ltunp | grep -E ':($(IFS='|'; echo "${busy[*]}"))\\b'"
      if is_tty; then
        confirm "Port belegt – trotzdem fortfahren? (der Container startet nur, wenn die Ports frei sind)" \
          || die "Abgebrochen – nichts geändert."
      else
        warn "Fahre trotzdem fort – der Container startet nur, wenn die Ports frei sind."
      fi
    fi
    if is_tty; then
      confirm "Übernehmen und Container neu starten?" || die "Abgebrochen – nichts geändert."
    fi
    check_image_env
    backup_env
    for k in "${changed[@]}"; do set_env_key "$k" "${VALUES[$k]}"; done
    ok ".env aktualisiert (vorherige Fassung: $ENV_BACKUP)."
    load_env
    check_env
    write_compose
    check_container_conflict
    compose_up --force-recreate
  fi
  if (( want_pw )); then
    require_running
    read_password
    set_admin_password
  fi
}

cmd_restart() {
  require_installed
  require_writable
  check_docker
  load_env
  write_compose
  check_container_conflict
  compose_up --force-recreate
}

# Läuft im Container: konsistente SQLite-Kopie + TLS als tar auf stdout
backup_script() {
  cat <<'EOF'
set -eu
t=/data/.setup-backup
rm -rf "$t"
trap 'rm -rf "$t"' EXIT
mkdir -p "$t/data/db"
if [ -f /data/db/smtplb.sqlite ]; then
  python3 - "$t/data/db/smtplb.sqlite" >&2 <<'PY'
import sqlite3, sys
src = sqlite3.connect("file:/data/db/smtplb.sqlite?mode=ro", uri=True, timeout=30)
dst = sqlite3.connect(sys.argv[1])
src.backup(dst)
res = dst.execute("PRAGMA integrity_check").fetchone()[0]
dst.close()
src.close()
if res != "ok":
    sys.exit("integrity_check: " + res)
PY
fi
for f in /data/db/* /data/db/.[!.]*; do
  [ -e "$f" ] || continue
  case "$f" in
    *.sqlite|*.sqlite-wal|*.sqlite-shm|*.sqlite-journal) continue ;;
  esac
  cp -a "$f" "$t/data/db/"
done
if [ -d /data/tls ]; then cp -a /data/tls "$t/data/tls"; fi
tar -C "$t" -cf - data
EOF
}

cmd_backup() {
  local ts name stage out files n
  require_installed
  require_writable
  check_docker
  load_env
  prepare_dirs
  ts=$(date +%Y%m%d-%H%M%S)
  name="smtp-relay-$ts"
  out="$DIR/backups/$name.tar.gz"
  CLEANUP+=("$out.part")
  stage=$(mktemp -d "$DIR/backups/.tmp-XXXXXX")
  CLEANUP+=("$stage")
  mkdir -p "$stage/$name"
  info "Erstelle Sicherung ..."
  if container_running; then
    dc exec -T "$SERVICE" sh -c "$(backup_script)" | tar -xf - -C "$stage/$name" \
      || die "Sicherung der Datenbank fehlgeschlagen."
  else
    info "(Container läuft nicht – nutze einen temporären Container)"
    docker image inspect "$IMAGE" >/dev/null 2>&1 || die "Image $IMAGE fehlt – zuerst ./setup.sh update"
    dc run --rm --no-deps -T --entrypoint sh "$SERVICE" -c "$(backup_script)" | tar -xf - -C "$stage/$name" \
      || die "Sicherung der Datenbank fehlgeschlagen."
  fi
  cp -p "$DIR/.env" "$DIR/docker-compose.yml" "$stage/$name/"
  (umask 077 && tar -czf "$out.part" -C "$stage" "$name") || die "Archiv konnte nicht geschrieben werden."
  chmod 600 "$out.part"
  mv -f "$out.part" "$out"
  rm -rf "$stage"
  ok "Sicherung: $out ($(du -h "$out" | cut -f1))"
  files=("$DIR"/backups/smtp-relay-*.tar.gz)
  n=${#files[@]}
  if (( n > BACKUP_KEEP )); then
    rm -f -- "${files[@]:0:n-BACKUP_KEEP}"
    info "$((n - BACKUP_KEEP)) alte Sicherung(en) gelöscht (es bleiben $BACKUP_KEEP)."
  fi
}

cmd_uninstall() {
  local purge=0 a name ans
  for a in "$@"; do
    case $a in
      --purge) purge=1 ;;
      *) die "Unbekannte Option für uninstall: $a" ;;
    esac
  done
  [[ -f "$DIR/docker-compose.yml" || -f "$DIR/.env" ]] || die "Keine Installation in $DIR gefunden."
  require_writable
  check_docker
  load_env
  name=${DIR##*/}
  head1 "Deinstallation von smtp-relay in $DIR"
  if (( purge )); then
    warn "--purge: Container, Image UND alle Daten (data/ inkl. Mail-Warteschlange, .env, backups/) werden gelöscht!"
  else
    info "Container und Image werden entfernt. data/, .env und backups/ bleiben erhalten."
  fi
  is_tty || info "(Kein Terminal: Die Bestätigungen werden von der Standardeingabe gelesen.)"
  read -r -p "Zur Bestätigung den Verzeichnisnamen '$name' eingeben: " ans || ans=""
  [[ $ans == "$name" ]] || die "Abgebrochen – nichts geändert."
  if (( purge )); then
    read -r -p "Wirklich ALLE Daten unwiderruflich löschen? 'LÖSCHEN' eingeben: " ans || ans=""
    [[ $ans == "LÖSCHEN" ]] || die "Abgebrochen – nichts geändert."
  fi
  if [[ -f "$DIR/docker-compose.yml" ]]; then
    dc down --remove-orphans || warn "docker compose down meldete einen Fehler."
  fi
  if (( purge )) && container_running; then
    die "Container '$CONTAINER' läuft noch – Daten werden nicht gelöscht. Erst stoppen: docker rm -f $CONTAINER"
  fi
  if (( purge )) && [[ -d "$DIR/data" ]]; then
    # data/ gehört root (Container) – über einen Container leeren, falls nötig
    if ! rm -rf "$DIR/data" 2>/dev/null && docker image inspect "$IMAGE" >/dev/null 2>&1; then
      docker run --rm --network none --entrypoint sh -v "$DIR/data:/data" "$IMAGE" \
        -c 'rm -rf /data/* /data/.[!.]* /data/..?*' || true
      rm -rf "$DIR/data" 2>/dev/null || true
    fi
  fi
  if docker image inspect "$IMAGE" >/dev/null 2>&1; then
    if docker image rm "$IMAGE" >/dev/null 2>&1; then
      ok "Image $IMAGE entfernt."
    else
      warn "Image $IMAGE konnte nicht entfernt werden (wird noch verwendet?)."
    fi
  fi
  # Rückweg-Tags, die "update" angelegt hat
  for a in previous previous-pending; do
    [[ "$(repo_of "$IMAGE"):$a" == "$IMAGE" ]] || docker image rm "$(repo_of "$IMAGE"):$a" >/dev/null 2>&1 || true
  done
  if (( purge )); then
    rm -rf "$DIR/backups" "$DIR/.env" "$DIR/.env.bak" "$DIR/.env.bak.1" "$DIR/docker-compose.yml" "$DIR/.setup.sh.bak"
    [[ ! -e "$DIR/data" ]] || warn "data/ konnte nicht vollständig gelöscht werden: sudo rm -rf '$DIR/data'"
    ok "smtp-relay vollständig entfernt (setup.sh bleibt für eine Neuinstallation)."
  else
    ok "Container entfernt. Neu starten mit: ./setup.sh install (die bestehende .env wird übernommen)."
  fi
}

cmd_version() {
  info "setup.sh: $SETUP_VERSION"
  if is_installed && [[ -r "$DIR/.env" ]] && command -v docker >/dev/null 2>&1; then
    load_env
    info "Image:    $IMAGE"
    info "Dienst:   $(app_version)"
  fi
}

# ---------------------------------------------------------------- Einstieg

main() {
  ORIG_ARGS=("$@")
  [[ -n ${BASH_SOURCE[0]:-} && -f ${BASH_SOURCE[0]} ]] \
    || die "Bitte setup.sh als Datei speichern und ausführen (nicht über eine Pipe)."
  SELF=$(readlink -f -- "${BASH_SOURCE[0]}")
  DIR=${SELF%/*}
  [[ -n $DIR && $DIR != / ]] || die "setup.sh gehört in ein eigenes Verzeichnis, nicht nach /."
  cd "$DIR"
  trap cleanup EXIT
  # Ohne eigenen Handler läuft das Skript nach Strg-C weiter, wenn gerade docker oder curl das Signal abfängt
  trap 'printf "\n" >&2; err "Abgebrochen."; exit 130' INT TERM
  umask 022

  local cmd=${1:-}
  (( $# == 0 )) || shift
  case $cmd in
    "")
      if is_installed; then cmd_status || true; echo; usage; else cmd_install; fi ;;
    install) (( $# == 0 )) || die "install kennt keine Optionen."; cmd_install ;;
    update) cmd_update "$@" ;;
    self-update) cmd_self_update "$@" ;;
    passwd | password) cmd_passwd ;;
    status) cmd_status ;;
    logs) cmd_logs "$@" ;;
    start) cmd_start ;;
    stop) cmd_stop ;;
    restart) cmd_restart ;;
    reconfigure | reconfig) cmd_reconfigure ;;
    backup) cmd_backup ;;
    uninstall) cmd_uninstall "$@" ;;
    version | --version | -V) cmd_version ;;
    help | --help | -h) usage ;;
    *) err "Unbekannter Befehl: $cmd"; echo; usage; exit 1 ;;
  esac
}

main "$@"
exit
