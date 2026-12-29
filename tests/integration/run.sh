#!/usr/bin/env bash
# Integrationstest: baut das Image, startet 4 Fake-Relays und den Container (Host-Netzwerk,
# Testports), prüft Verteilung, Sperren, Ausfall, Statistik, Login auf 587, Queue, TLS zu den
# Relays, SIZE, Server-Einstellungen im Dashboard (Netze, Hostname, inet_protocols, DB gewinnt
# nach Neustart), Gründe abgelehnter Einlieferungen, Neustart nach docker kill, Dovecot-Absturz, Watchdog.
#
#   tests/integration/run.sh            # baut smtplb:dev und testet
#   SKIP_BUILD=1 IMAGE=smtplb:dev tests/integration/run.sh
#   KEEP=1 ...                          # Container/Daten bei Fehler nicht löschen
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
IMAGE=${IMAGE:-smtplb:dev}
NAME=smtplb-it-$$
SMTP_PORT=${SMTP_PORT:-2525}
SUBMISSION_PORT=${SUBMISSION_PORT:-2587}
HTTP_PORT=${HTTP_PORT:-28443}
DNS_PORT=${DNS_PORT:-25335}
CTL_PORT=${CTL_PORT:-2699}
RELAY_PORTS=2601,2602,2603,2604
# eigene Loopback-IPs je Relay (wie echte, verschiedene Hosts)
RELAY_SPECS="127.0.0.11:2601 127.0.0.12:2602 127.0.0.13:2603 127.0.0.14:2604"
ADMIN_PASSWORD=integration-test-pw
PY=${PYTHON:-python3}

TMP=$(mktemp -d "${TMPDIR:-/tmp}/smtplb-it.XXXXXX")
mkdir -p "$TMP/data"
chmod 755 "$TMP" "$TMP/data"
FAKE_PID=
STARTED=
RC=1

cleanup() {
  set +e
  if [ "$RC" != 0 ] && [ -n "$STARTED" ]; then
    echo "----- Container-Log (Ende) -----"
    docker logs --tail 60 "$NAME" 2>&1
    echo "----- mail.log (Ende) -----"
    docker run --rm -v "$TMP/data:/data" --entrypoint tail "$IMAGE" -n 40 /data/log/mail.log 2>&1
  fi
  [ -n "$FAKE_PID" ] && kill "$FAKE_PID" 2>/dev/null
  if [ "$RC" != 0 ] && [ -n "${KEEP:-}" ]; then
    echo "KEEP gesetzt: Container $NAME und $TMP bleiben erhalten"
    return
  fi
  docker rm -f "$NAME" >/dev/null 2>&1
  # Daten gehören root (aus dem Container) -> im Container löschen
  docker run --rm -v "$TMP:/t" --entrypoint rm "$IMAGE" -rf /t/data >/dev/null 2>&1
  rm -rf "$TMP"
}
trap 'RC=$?; cleanup; exit $RC' EXIT
trap 'exit 130' INT TERM

port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
for p in "$SMTP_PORT" "$SUBMISSION_PORT" "$HTTP_PORT" "$CTL_PORT" 2601 2602 2603 2604; do
  if port_busy "$p"; then echo "Port $p ist schon belegt – Abbruch" >&2; exit 1; fi
done

if [ -z "${SKIP_BUILD:-}" ]; then
  echo "== Baue $IMAGE"
  docker build -q -t "$IMAGE" "$ROOT" >/dev/null
fi

echo "== Starte Fake-Relays ($RELAY_SPECS)"
# shellcheck disable=SC2086
"$PY" "$HERE/fakerelay.py" --control "$CTL_PORT" --size 2603=20971520 $RELAY_SPECS >"$TMP/fakerelay.log" 2>&1 &
FAKE_PID=$!
for _ in $(seq 50); do grep -q bereit "$TMP/fakerelay.log" 2>/dev/null && break; sleep 0.1; done
grep -q bereit "$TMP/fakerelay.log" || { cat "$TMP/fakerelay.log"; exit 1; }

echo "== Starte Container $NAME"
STARTED=1
docker run -d --name "$NAME" --init --network host \
  -e SMTP_PORT="$SMTP_PORT" -e SUBMISSION_PORT="$SUBMISSION_PORT" \
  -e HTTP_PORT="$HTTP_PORT" -e HTTP_BIND=127.0.0.1 -e DNS_PORT="$DNS_PORT" \
  -e MAIL_HOSTNAME=lb.test.example -e MYNETWORKS=198.51.100.0/24 \
  -e ADMIN_USER=admin -e MESSAGE_SIZE_LIMIT=52428800 -e TRUSTED_PROXIES=127.0.0.1 \
  -e RELAYS="kaputt:99999,$(echo "$RELAY_SPECS" | tr ' ' ',')" \
  -v "$TMP/data:/data" "$IMAGE" >/dev/null

for _ in $(seq 60); do
  curl -fsS "http://127.0.0.1:$HTTP_PORT/api/health" >/dev/null 2>&1 && break
  if [ "$(docker inspect -f '{{.State.Running}}' "$NAME")" != true ]; then
    echo "Container ist beendet" >&2; exit 1
  fi
  sleep 1
done
curl -fsS "http://127.0.0.1:$HTTP_PORT/api/health" >/dev/null

echo "== Admin-Passwort setzen"
echo "$ADMIN_PASSWORD" | docker exec -i "$NAME" smtplb set-admin-password

echo "== Prüfungen"
CONTAINER=$NAME HTTP_PORT=$HTTP_PORT SMTP_PORT=$SMTP_PORT SUBMISSION_PORT=$SUBMISSION_PORT \
  CTL_PORT=$CTL_PORT RELAY_PORTS=$RELAY_PORTS ADMIN_PASSWORD=$ADMIN_PASSWORD \
  "$PY" "$HERE/check.py"
if docker logs "$NAME" 2>&1 | grep -q -E "Traceback|Exception in thread"; then
  echo "FAIL Python-Fehler im Container-Log:" >&2
  docker logs "$NAME" 2>&1 | grep -A 15 -E "Traceback|Exception in thread" | head -60 >&2
  exit 1
fi
echo "== Integrationstest bestanden"
