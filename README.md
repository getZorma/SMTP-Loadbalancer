<img src="assets/icon.svg" width="64" height="64" alt="">

# SMTP Loadbalancer

Created in [T3 Code](https://t3.codes).

Ein SMTP-Loadbalancer für mehrere öffentliche Relays (z. B. `smtp-relay-01` bis `-04`), die abwechselnd auf Blacklists landen. Interne Systeme liefern beim Loadbalancer ab. Er verteilt die Mails auf die Hälfte der Relays, hält die übrigen in Reserve und sperrt Relays, die auf einer Blacklist stehen.

Alles steckt in einem Docker-Image: Postfix (Annahme und Weiterleitung), Dovecot (nur für die Anmeldung auf Port 587), Unbound (eigener DNS-Resolver für Blacklist-Abfragen) und ein Python-Dienst mit Web-Dashboard.

## Inhalt

- [Funktionsweise](#funktionsweise)
- [Voraussetzungen](#voraussetzungen)
- [Installation](#installation)
- [setup.sh – Befehle](#setupsh--befehle)
- [Konfiguration](#konfiguration)
- [Reverse-Proxy (Caddy) für das Dashboard](#reverse-proxy-caddy-für-das-dashboard)
- [Clients anbinden](#clients-anbinden)
- [Dashboard](#dashboard)
- [Daten und Datenschutz](#daten-und-datenschutz)
- [Backup und Wiederherstellung](#backup-und-wiederherstellung)
- [Updates](#updates) (mit [Umstieg von Versionen vor 1.3](#umstieg-von-versionen-vor-13))
- [Fehlersuche](#fehlersuche)
- [Grenzen](#grenzen)
- [Entwicklung](#entwicklung)

## Funktionsweise

```
interne Systeme ──25 (IP-Whitelist)──┐
                                     ├─> Loadbalancer ──> aktive Relays (50 %) ──> Empfänger
Mail-Clients ──587 (STARTTLS+Login)──┘        └ Standby-Relays (Reserve)
```

### Zustände eines Relays

| Zustand | Bedeutung |
|---|---|
| aktiv | Das Relay bekommt Mails. Die Mails werden zufällig auf die aktiven Relays verteilt. |
| standby | Das Relay ist erreichbar und nicht gesperrt, bekommt aber keine Mails. Es springt ein, wenn ein aktives Relay ausfällt. |
| gesperrt | Das Relay ist manuell oder automatisch (Blacklist) gesperrt und bekommt nichts. Eine manuelle Sperre kann ein Ablaufdatum haben. Ausnahme: "aktiv trotz Sperre" (siehe [Die 50-%-Regel](#die-50--regel)). |
| nicht erreichbar | Der SMTP-Test (Verbindung, Banner `220`, EHLO; 10 Sekunden je Schritt, höchstens 20 Sekunden und 50 Antwortzeilen insgesamt) ist zweimal hintereinander fehlgeschlagen. Nach zwei Erfolgen in Folge ist das Relay wieder erreichbar. Standard: Test alle 30 Sekunden (einstellbar 10 bis 3600 Sekunden). Der Knopf "Jetzt prüfen" in der Übersicht startet sofort einen Test und eine Blacklist-Abfrage und zählt wie ein regulärer Test. Ein neu angelegtes Relay und ein Relay, dessen Hostname oder Port geändert wurde, gilt bis zur ersten Prüfung als nicht erreichbar. Die Prüfung läuft sofort, und ihr erstes Ergebnis entscheidet. Ein Tippfehler im Hostnamen erscheint so nie als "ok". |

### Die 50-%-Regel

- Aktiv sind 50 % aller konfigurierten Relays, aufgerundet, mindestens eines. Bei vier Relays sind das zwei, bei fünf drei.
- Der Anteil ist im Dashboard einstellbar (1 bis 100 %). Gesperrte Relays zählen mit, es wird also nicht "50 % der freien" aktiviert.
- Es gibt keine Rotation. Ein aktives Relay bleibt aktiv, bis es gesperrt wird oder ausfällt. Es wird nicht nach Zeit durchgetauscht.
- Fällt ein aktives Relay aus oder wird gesperrt, rückt ein Standby-Relay nach (in der Reihenfolge der Relay-Liste). Kommt das ausgefallene Relay zurück, wird es Standby und nimmt den Platz nicht zurück.
- Mail soll nie ohne erreichbares Relay dastehen, solange es eines gibt. Das gilt ständig, nicht nur im Moment einer Sperre. Die Auswahl der aktiven Relays nimmt deshalb der Reihe nach:
  1. erreichbare, nicht gesperrte Relays,
  2. wenn es davon keines gibt: erreichbare, *automatisch* (wegen einer Blacklist) gesperrte Relays. Gelistet, aber erreichbar ist besser als gar nicht zustellbar. Die Übersicht zeigt solche Relays mit dem Hinweis "aktiv trotz Sperre – kein anderes Relay erreichbar". Sobald wieder ein nicht gesperrtes Relay erreichbar ist, werden sie abgelöst.
  3. wenn es auch davon keines gibt: nicht gesperrte Relays, auch wenn sie als "nicht erreichbar" gelten. Postfix versucht es dann weiter. Die Übersicht zeigt das mit "nicht erreichbar, wird aber weiter benutzt".
- Manuell gesperrte Relays werden nie benutzt. Sind alle Relays manuell gesperrt, nimmt der Loadbalancer weiter Mails an und hält sie in der Warteschlange, bis wieder ein Relay frei ist.
- Zusätzlich trägt der Loadbalancer in Postfix einen `smtp_fallback_relay` ein: zuerst die erreichbaren Standby-Relays, danach die aktiven. Verbindet sich Postfix nicht mit dem gewählten aktiven Relay, versucht es dieselbe Mail bei den nächsten in dieser Liste. Gesperrte Relays sind nur im Fall 2 dabei.
- Kommt ein Relay neu in die aktive Auswahl, stößt der Loadbalancer einen Zustellversuch für die Warteschlange an (höchstens einen auf einmal und frühestens 60 Sekunden nach dem letzten).

### Was passiert mit Mails in der Warteschlange, wenn ein Relay gesperrt wird

- Die Sperre schreibt die Postfix-Konfiguration sofort neu und lädt Postfix neu. Neue Zustellversuche gehen nur noch an aktive, nicht gesperrte Relays.
- Eine Übergabe, die gerade läuft, wird noch beendet.
- Mails in der Warteschlange, die für das gesperrte Relay vorgesehen waren, gehen beim nächsten Zustellversuch an ein anderes Relay. Die Wiederholungsabstände liegen zwischen 2 und 15 Minuten. Im Dashboard unter "Warteschlange" lässt sich ein Versuch sofort anstoßen.
- Es geht nichts verloren. Mails, die bis zum Ablauf der Postfix-Standardfrist (5 Tage) nicht zugestellt werden konnten, werden dem Absender als Bounce gemeldet.

### Automatische Sperre durch Blacklists

- Der Loadbalancer fragt regelmäßig (Standard: alle 15 Minuten, einstellbar von 5 Minuten bis 24 Stunden) die öffentliche IP jedes Relays bei DNS-Blacklists ab. Standardlisten: `zen.spamhaus.org` (Spamhaus ZEN), `b.barracudacentral.org`, `bl.spamcop.net`, `psbl.surriel.com`, `bl.mailspike.net`, `dnsbl-1.uceprotect.net` (UCEPROTECT Level 1), `dnsbl.dronebl.org`. Die Liste ist im Dashboard änderbar (Einstellungen, "Blacklist-Zonen").
- Die Abfragen laufen über den eingebauten Unbound-Resolver, der selbst ab den Root-Servern auflöst. Große öffentliche Resolver (8.8.8.8 u. a.) werden von Spamhaus abgewiesen, deshalb gibt es keinen Weiterleiter.
- Ab der eingestellten Anzahl Treffer (Standard: 1, einstellbar 1 bis 20, "Sperren ab … Listen") wird das Relay automatisch gesperrt, mit der Liste als Begründung. Steht es unter dieser Schwelle, hebt der Loadbalancer die automatische Sperre wieder auf. Manuelle Sperren hebt er nie selbst auf. Die automatische Sperre lässt sich abschalten ("Gelistete Relays automatisch sperren"), dann werden Treffer nur angezeigt.
- Antworten der Form `127.255.255.x` (Abfrage abgelehnt, typisch bei großen öffentlichen Resolvern) und Zeitüberschreitungen zählen nicht als Treffer, sondern als "keine Antwort" und werden beim Relay vermerkt. Für eine Liste ohne Antwort gilt der Stand der letzten Prüfung weiter: Ein gelistetes Relay wird nicht freigegeben, nur weil eine Liste einmal nicht antwortet.
- Bei jedem Lauf prüft der Loadbalancer jede Liste mit den Testeinträgen nach RFC 5782: `127.0.0.2` muss gelistet sein, `127.0.0.1` darf es nicht. Besteht eine Liste diesen Test nicht (abgeschaltete Liste, die alles listet, oder ein Resolver, der Antworten umschreibt), zählt sie in diesem Lauf als "keine Antwort" und kann kein Relay sperren. Der Hinweis steht beim Relay.
- Das letzte verfügbare Relay wird nie automatisch gesperrt. Ist ein Relay gelistet und es gibt kein anderes, das nicht gesperrt, erreichbar und schon einmal geprüft ist, bleibt es aktiv. Das steht dann nur im Log. Von Hand kann man trotzdem jedes Relay sperren.
- **Manuelle Freigabe übersteuert die Automatik.** Gibt der Admin ein Relay frei, das gerade gelistet ist (egal ob es automatisch oder von Hand gesperrt war), merkt sich der Loadbalancer die Listen, auf denen es steht, und sperrt es deswegen nicht wieder. Die Übersteuerung endet von selbst, wenn das Relay auf keiner Liste mehr steht oder auf einer weiteren Liste auftaucht; dann gilt die Automatik wieder. Beides steht im Protokoll ("Auto-Sperre übersteuert", "Übersteuerung beendet").
- Läuft eine befristete manuelle Sperre ab, während das Relay noch gelistet ist (und die Automatik es sperren würde), wird daraus direkt eine automatische Sperre. Das Relay wird also nicht für einen Prüfzyklus freigegeben.
- Wird die Blacklist-Prüfung oder die automatische Sperre ausgeschaltet oder die Liste der Zonen geleert, hebt der Loadbalancer alle automatischen Sperren auf (je ein Protokolleintrag). Manuelle Sperren bleiben.
- Geprüft wird die öffentliche IPv4-Adresse. Sie wird entweder aus dem Relay-Eintrag im Dashboard genommen (Feld "Öffentliche Versand-IP", bei der Installation `host=1.2.3.4`) oder aus dem Hostnamen aufgelöst. Ist das keine öffentliche IP (z. B. 10.x), steht im Dashboard ein Hinweis und es wird nicht geprüft. Trage dann die öffentliche IP ein.
- Spamhaus verlangt bei höherem Abfragevolumen einen DQS-Key (kostenlose Registrierung bei Spamhaus). Den Key trägst du im Dashboard unter Einstellungen ein (nur Kleinbuchstaben und Ziffern, 10 bis 64 Zeichen). Mit Key wird `zen.spamhaus.org` (und jede weitere `*.spamhaus.org`-Zone in der Liste) statt direkt über `<key>.zen.dq.spamhaus.net` abgefragt, nie zusätzlich. Ohne Key wird `zen.spamhaus.org` direkt über den eingebauten Resolver abgefragt. Der Key steht in der Datenbank (und damit im Backup), das Dashboard zeigt ihn nicht mehr an.

## Voraussetzungen

- Linux-Server (x86-64, das Image wird nur für `linux/amd64` gebaut) mit Docker und dem Compose-Plugin (`docker compose version` muss funktionieren), `curl` und `tar`. `setup.sh` muss als root oder als Mitglied der Gruppe `docker` laufen.
- Der Container läuft im Host-Netzwerk (`network_mode: host`). So sieht Postfix die echten Client-IPs für die Whitelist und sendet mit der IP des Servers.
- Diese Ports müssen frei sein: 25, 587, 8443 (alle per `.env` änderbar) und der interne DNS-Port 5335 (UDP und TCP, nur auf 127.0.0.1). Ein auf dem Host laufender Mailserver (Postfix, Exim) blockiert Port 25. `setup.sh` prüft das bei `install` und `start` (mit `ss`) und warnt.
- Die Relays müssen die öffentliche IP dieses Servers whitelisten (Relay-Zugriff ohne Anmeldung). Sonst nehmen sie keine Mails an.
- Der Server muss die Relays auf Port 25 (bzw. den angegebenen Port) erreichen.
- Ausgehend DNS ins Internet: UDP und TCP, Port 53. Der eingebaute Resolver fragt die Root- und Autoritativen Server direkt. Ohne das funktionieren die Blacklist-Abfragen nicht.
- Für das Dashboard ein Reverse-Proxy mit TLS (z. B. Caddy). Der Container spricht dort nur HTTP.

## Installation

Es genügt eine Datei: `setup.sh`. Sie legt neben sich alles an (`docker-compose.yml`, `.env`, `data/`, `backups/`). Lege sie also zuerst in ein eigenes Verzeichnis, z. B. `/opt/smtp-relay`.

Öffentliches Repository:

```bash
sudo mkdir -p /opt/smtp-relay && cd /opt/smtp-relay
sudo curl -fsSL -o setup.sh https://raw.githubusercontent.com/getZorma/SMTP-Loadbalancer/main/setup.sh
sudo chmod +x setup.sh
sudo ./setup.sh install
```

Privates Repository: ein GitHub-Token (Personal Access Token) mit Leserecht auf den Inhalt (`contents:read`) und, für das Image, `read:packages`. Das Token gehört nicht in die Kommandozeile (andere Benutzer sehen sie in `ps`). Deshalb liest `curl` den Header von der Standardeingabe und `sudo` gibt die Variable per `--preserve-env` weiter:

```bash
read -rs GITHUB_TOKEN; export GITHUB_TOKEN
sudo mkdir -p /opt/smtp-relay && cd /opt/smtp-relay
printf 'header = "Authorization: Bearer %s"\nheader = "Accept: application/vnd.github.raw"\n' "$GITHUB_TOKEN" \
  | sudo curl -fsSL -K - -o setup.sh "https://api.github.com/repos/getZorma/SMTP-Loadbalancer/contents/setup.sh?ref=main"
sudo chmod +x setup.sh
sudo --preserve-env=GITHUB_TOKEN ./setup.sh install
unset GITHUB_TOKEN
```

Ist `GITHUB_TOKEN` bei der Installation gesetzt, wird es in `.env` gespeichert (Datei nur für den Besitzer lesbar, Rechte 600) und von `setup.sh` für den Login bei `ghcr.io` und für das self-update benutzt. Es gelangt nicht in den Container (siehe [Konfiguration](#konfiguration)). `docker login` legt das Token außerdem in `~/.docker/config.json` des ausführenden Benutzers ab (bei `sudo`: `/root/.docker/config.json`), dort nur Base64-kodiert. Ein privates Image auf GHCR lässt sich ohne Token mit `read:packages` nicht laden.

`install` fragt:

1. Hostname (FQDN) des Loadbalancers, z. B. `smtp-lb.example.com` (vorbelegt mit `hostname -f`). Er wird als Postfix-Hostname und im TLS-Zertifikat verwendet.
2. Die Relays (optional), kommagetrennt: `host[:port][=öffentliche_IP]`, z. B. `smtp-relay-01.example.com=203.0.113.11,smtp-relay-02.example.com=203.0.113.12,smtp-relay-03.example.com=203.0.113.13,smtp-relay-04.example.com=203.0.113.14`. Leer lassen, um sie später im Dashboard anzulegen.
3. Netze, die auf Port 25 ohne Anmeldung senden dürfen (CIDR, kommagetrennt). Leer = nur der Server selbst, alle anderen brauchen einen SMTP-Benutzer auf Port 587.
4. Die Adresse, auf der das Dashboard hört (`0.0.0.0` = von außen erreichbar, `127.0.0.1` = nur lokal).
5. Das Passwort für das Dashboard (mindestens 10 Zeichen).

Hostname, Relays und Netze sind **Startwerte**: `setup.sh` schreibt sie für den ersten Start in `.env`, der Dienst übernimmt sie in seine Datenbank, und sobald der Container läuft, entfernt `setup.sh` sie wieder aus `.env` (die Fassung davor bleibt als `.env.bak`). Danach änderst du sie im Dashboard unter Einstellungen, Tab "Server" bzw. "Relays". In `.env` bleiben nur Ports, Dashboard-Adresse und Zeitzone (siehe [Konfiguration](#konfiguration)). Bricht die Installation vorher ab, bleiben die Startwerte in `.env` stehen und ein erneutes `./setup.sh install` übernimmt sie.

Ohne Terminal (Automatisierung) gehen alle Werte als Umgebungsvariablen. Übernommen und geprüft werden `MAIL_HOSTNAME`, `RELAYS`, `MYNETWORKS`, `HTTP_BIND`, die Ports (`SMTP_PORT`, `SUBMISSION_PORT`, `HTTP_PORT`, `DNS_PORT`), `TZ`, außerdem als Startwerte `TRUSTED_PROXIES`, `MESSAGE_SIZE_LIMIT`, `INET_PROTOCOLS`, `ADMIN_USER` und für `setup.sh` selbst `SMTPLB_IMAGE`, `SMTPLB_CONTAINER`, `SMTPLB_BRANCH`, `GITHUB_TOKEN` (diese vier landen nur in `.env`, wenn sie gesetzt sind), zusätzlich `ADMIN_PASSWORD`. Ohne Terminal ist `ADMIN_PASSWORD` Pflicht. `RELAYS` darf leer bleiben, die Relays legst du dann im Dashboard unter Einstellungen an. `MAIL_HOSTNAME` ist Pflicht, wenn `hostname -f` keinen FQDN liefert. `MYNETWORKS` darf leer bleiben.

```bash
read -rs ADMIN_PASSWORD; export ADMIN_PASSWORD
export MAIL_HOSTNAME=smtp-lb.example.com MYNETWORKS=10.0.0.0/8
export RELAYS=smtp-relay-01.example.com,smtp-relay-02.example.com
sudo --preserve-env=ADMIN_PASSWORD,MAIL_HOSTNAME,MYNETWORKS,RELAYS ./setup.sh install
unset ADMIN_PASSWORD
```

`sudo` reicht Umgebungsvariablen sonst nicht weiter. Das Passwort nie als Argument übergeben (`sudo env ADMIN_PASSWORD=... ./setup.sh` oder `sudo ADMIN_PASSWORD=... ./setup.sh`): Es stünde in der Prozessliste und in der Shell-History. Wenn `--preserve-env` bei dir nicht erlaubt ist, als root-Shell (`sudo -i`) arbeiten. `setup.sh` nimmt `ADMIN_PASSWORD` sofort aus der Umgebung und gibt es nur über die Standardeingabe an den Container weiter. Es steht weder in `.env` noch in Argumenten oder der Umgebung von `docker`.

Läuft `install` bei vorhandener `.env` erneut (z. B. nach einem Abbruch mit Strg-C), wird nichts abgefragt; `MAIL_HOSTNAME`, `RELAYS`, `MYNETWORKS` usw. aus der Umgebung werden ignoriert (mit Warnung, wenn sie von `.env` abweichen; Änderungen im Dashboard). Startwerte, die noch in `.env` stehen, werden übernommen und danach entfernt. Ist noch kein Dashboard-Passwort gesetzt, fragt `install` danach, sofern ein Terminal da ist oder `ADMIN_PASSWORD` gesetzt ist.

Am Ende zeigt `setup.sh` eine Zusammenfassung (Dashboard-Adresse und -Benutzer, Hostname, erlaubte Netze, Relays; gelesen aus der Datenbank des Dienstes). Danach: Relays whitelisten lassen, Reverse-Proxy einrichten (siehe unten), Port 8443 per Firewall einschränken. Fehlen noch Relays, oder darf niemand außer dem Server selbst einliefern (keine erlaubten Netze und kein SMTP-Benutzer), zeigt die Übersicht im Dashboard einen Hinweis mit Link zu den Einstellungen.

## setup.sh – Befehle

`setup.sh` arbeitet immer im Verzeichnis, in dem die (aufgelöste) Datei liegt, egal von wo oder über welchen Symlink es aufgerufen wird. Pfade mit Leerzeichen sind erlaubt.

| Befehl | Wirkung |
|---|---|
| `./setup.sh install` | Erstinstallation. Bei vorhandener `.env` wird nichts abgefragt, fehlende Schlüssel werden ergänzt und der Container gestartet. |
| `./setup.sh update [--no-self-update]` | Aktualisiert zuerst `setup.sh` selbst (außer mit `--no-self-update`), ergänzt fehlende Schlüssel in `.env` (nur Ports, Dashboard-Adresse, Zeitzone), schreibt `docker-compose.yml` neu, lädt das Image und erstellt den Container neu, wenn sich Image oder Konfiguration geändert haben. Schlägt das Laden des Images fehl, bricht `update` ab und der laufende Container bleibt unverändert. Startet die neue Version nicht, nennt `setup.sh` das bisherige Image (ID, Digest) und den Befehl für den Rückweg (siehe [Updates](#updates)). |
| `./setup.sh self-update` | Aktualisiert nur `setup.sh`. Die alte Version bleibt als `.setup.sh.bak`. |
| `./setup.sh passwd` | Setzt ein neues Dashboard-Passwort (Container muss laufen). Fragt zweimal ohne Anzeige, oder nimmt `ADMIN_PASSWORD` aus der Umgebung. Alle Dashboard-Sitzungen werden beendet. Zeigt danach den Benutzernamen für das Dashboard. |
| `./setup.sh status` | Container-Status, Version, Antwort des Dashboards, Hostname und Dashboard-Benutzer (aus der Datenbank), Länge der Warteschlange. Exit-Code 1, wenn der Container fehlt oder nicht läuft oder das Dashboard nicht antwortet (für Monitoring). |
| `./setup.sh logs [-f]` | Container-Logs, die letzten 200 Zeilen (`-f` = fortlaufend). |
| `./setup.sh start` / `stop` | Container starten / anhalten. Daten und Warteschlange bleiben erhalten. Ein angehaltener Container startet auch nach einem Neustart des Servers nicht von selbst. |
| `./setup.sh restart` | Container neu erstellen. Nötig, damit Änderungen an `.env` wirken. Ungültige Werte in `.env` werden vorher abgelehnt, der laufende Container bleibt dann unverändert. |
| `./setup.sh reconfigure` | Fragt die Werte aus `.env` erneut ab: Dashboard-Adresse, die vier Ports und die Zeitzone, vorbelegt mit den aktuellen Werten (Enter übernimmt). Prüft, ob die vier Ports verschieden sind und ob ein geänderter Port schon belegt ist, zeigt die Änderungen, schreibt sie nach Bestätigung in `.env` (vorherige Fassung: `.env.bak` bzw. `.env.bak.1`, siehe unten) und erstellt den Container neu. Bietet an, das Admin-Passwort neu zu setzen. Ohne Terminal: Werte als Umgebungsvariablen übergeben (z. B. `HTTP_BIND=127.0.0.1 ./setup.sh reconfigure`), alles andere bleibt unverändert. Hostname, erlaubte Netze, vertraute Proxys, Mailgröße, IP-Protokolle, Admin-Benutzername und Relays stehen im Dashboard unter Einstellungen. |
| `./setup.sh backup` | Sicherung nach `backups/` (die neuesten 14 bleiben). Siehe [Backup](#backup-und-wiederherstellung). |
| `./setup.sh uninstall [--purge]` | Entfernt Container und Image (samt dem Rückweg-Tag `:previous`). `data/`, `.env`, `backups/` und `docker-compose.yml` bleiben. Mit `--purge` werden auch `data/` (inkl. Mail-Warteschlange), `.env` samt Sicherungen, `backups/`, `docker-compose.yml` und `.setup.sh.bak` gelöscht; nur `setup.sh` bleibt. Beides verlangt zur Bestätigung den Namen des Verzeichnisses, `--purge` zusätzlich das Wort `LÖSCHEN`. Die Antworten werden von der Standardeingabe gelesen. |
| `./setup.sh version` | Versionen von `setup.sh`, Image und Dienst. |
| `./setup.sh help` | Hilfe. |

Ohne Argument zeigt `setup.sh` den Status (wenn installiert) oder startet die Installation. Weitere Schreibweisen: `password`, `--version`/`-V`, `--help`/`-h`.

Nach jedem erfolgreichen Start durch `install`, `update`, `start`, `restart` oder `reconfigure` prüft `setup.sh`, ob in `.env` noch Startwerte stehen (`MAIL_HOSTNAME`, `MYNETWORKS`, `RELAYS`, `TRUSTED_PROXIES`, `MESSAGE_SIZE_LIMIT`, `INET_PROTOCOLS`, `ADMIN_USER`). Meldet der laufende Dienst, dass er diese Einstellungen in der Datenbank führt, entfernt `setup.sh` die Zeilen (jeweils samt Kommentarzeile direkt darüber) und legt vorher `.env.bak` an. Startet der Container nicht oder ist das Image älter als 1.3, bleibt `.env` unverändert. Weicht ein Wert in `.env` von dem in der Datenbank ab, gilt die Datenbank, und `setup.sh` nennt beide Werte.

`.env.bak` ist die vorherige Fassung der `.env`. Enthält sie noch Startwerte, die in `.env` schon fehlen, wird sie nicht mehr überschrieben, denn sie wird für den Rückweg auf eine Version vor 1.3 gebraucht. Weitere Sicherungen heißen dann `.env.bak.1`.

Schreibende Befehle brauchen Schreibrechte im Verzeichnis, sonst brechen sie mit einem Hinweis auf `sudo` ab. Wurde einmal mit `sudo` installiert, gehört `.env` root (Rechte 600), und auch alle späteren Aufrufe brauchen `sudo`.

`start`, `restart`, `install`, `update` und `reconfigure` (bei Änderungen) schreiben `docker-compose.yml` jedes Mal neu. Änderungen von Hand gehen verloren. Der Container läuft darin mit einem frischen `/run` (tmpfs, damit nach einem unsauberen Stopp keine alten PID-Dateien den Start verhindern), ohne die Capability `NET_RAW` und mit `no-new-privileges`.

Gehört `data/` dem Container (root) und läuft `setup.sh` nicht als root, löscht `uninstall --purge` den Inhalt über einen kurzen Container mit dem Image. Ist das Image nicht mehr da (z. B. nach einem früheren `uninstall` ohne `--purge`), bleibt `data/` stehen und `setup.sh` nennt den `sudo rm -rf`-Befehl dafür. Läuft der Container nach `docker compose down` noch, löscht `--purge` nichts.

## Konfiguration

Seit `setup.sh` 1.3 steht in `.env` nur noch, was feststehen muss, bevor der Dienst startet. Alles andere wird im Dashboard unter Einstellungen gepflegt, steht in der Datenbank und wirkt sofort, ohne Neustart des Containers.

### .env

`.env` liegt neben `setup.sh`. Nach Änderungen: `./setup.sh restart` (oder geführt: `./setup.sh reconfigure`). Bei Updates ergänzt `setup.sh` fehlende Schlüssel dieser Tabelle (mit Standardwert), überschreibt aber nie vorhandene Werte.

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `SMTP_PORT` | `25` | Port ohne Anmeldung (nur für die erlaubten Netze). |
| `SUBMISSION_PORT` | `587` | Port mit STARTTLS und Anmeldung. |
| `HTTP_PORT` | `8443` | Dashboard, unverschlüsseltes HTTP. |
| `HTTP_BIND` | `0.0.0.0` (wird abgefragt) | Adresse, auf der das Dashboard hört. `127.0.0.1` = nur lokal erreichbar (Proxy auf demselben Server oder SSH-Tunnel). |
| `DNS_PORT` | `5335` | Port des eingebauten DNS-Resolvers (nur 127.0.0.1). |
| `TZ` | `Europe/Berlin` | Zeitzone im Container (Zeitstempel im Postfix-Log). |

Optional, für `setup.sh` selbst. Diese Schlüssel stehen nur in `.env`, wenn sie bei der Installation gesetzt waren oder von Hand eingetragen werden; fehlen sie, gilt der Standard:

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `SMTPLB_IMAGE` | `ghcr.io/getzorma/smtp-loadbalancer:latest` | Anderes Image oder Tag, z. B. um eine Version festzuhalten. Ein Name ohne `/` (z. B. `smtplb:dev`) gilt als lokal gebautes Image und wird nicht geladen. |
| `SMTPLB_CONTAINER` | `smtp-relay` | Name des Containers (und des Compose-Projekts). |
| `SMTPLB_BRANCH` | `main` | Branch, aus dem sich `setup.sh` aktualisiert. |
| `GITHUB_TOKEN` | leer | Nur für private Repositories: Login bei GHCR (`read:packages`) und self-update (`contents:read`). |

Beim Self-Update lässt sich die Quelle mit der Umgebungsvariablen (oder dem `.env`-Schlüssel) `SMTPLB_SETUP_URL` ersetzen, z. B. durch einen Spiegel oder `file:///pfad/setup.sh`. Das Token wird nie an eine solche Adresse geschickt.

### Einstellungen im Dashboard

Unter Einstellungen, Tab "Server". Jede Änderung schreibt die Postfix-Konfiguration neu, lädt Postfix neu und steht im Protokoll (alter und neuer Wert).

| Einstellung | Standard | Bedeutung | Startwert bei `install` |
|---|---|---|---|
| Hostname | `hostname -f` des Servers | FQDN des Loadbalancers (SMTP-Banner, HELO bei den Relays, Name im selbst erzeugten TLS-Zertifikat). Ein vorhandenes Zertifikat wird bei einer Änderung nicht neu erzeugt (siehe [Clients anbinden](#clients-anbinden)). | `MAIL_HOSTNAME` |
| Erlaubte Netze | leer | IP-Adressen oder Netze (CIDR, eine pro Zeile), die auf `SMTP_PORT` ohne Anmeldung senden dürfen. `127.0.0.1` und `::1` sind immer erlaubt. Alle anderen müssen Port 587 mit einem SMTP-Benutzer verwenden. Netze größer als `/8` (IPv4) bzw. `/32` (IPv6) werden abgelehnt (praktisch ein offenes Relay). IPv4 in IPv6-Schreibweise (`::ffff:10.0.0.0/104`) wird als IPv4-Netz gespeichert und geprüft. | `MYNETWORKS` |
| Maximale Mailgröße | 50 MiB | 1 MiB bis 1 GiB, im Dashboard in MiB. Kündigt ein Relay per EHLO ein kleineres Limit an (`SIZE`), gilt das kleinere; der wirksame Wert steht daneben (siehe [Grenzen](#grenzen)). | `MESSAGE_SIZE_LIMIT` (Bytes) |
| IP-Protokolle | IPv4 und IPv6 | Postfix `inet_protocols`: `all`, `ipv4` oder `ipv6`. Eine Änderung startet Postfix kurz neu (stop und start, ein reload genügt dafür nicht); Mails in der Warteschlange bleiben erhalten. Auch die Erreichbarkeitsprüfung benutzt nur diese Protokolle: Ein Relay ohne IPv6-Adresse gilt mit "nur IPv6" als nicht erreichbar. | `INET_PROTOCOLS` |
| Vertraute Proxys | `127.0.0.1`, `::1` | IPs oder Netze (CIDR, z. B. `172.18.0.0/16`) des Reverse-Proxys. Nur von dort wird `X-Forwarded-For` ausgewertet (Client-IP für die Login-Bremse und das Protokoll). Siehe [Reverse-Proxy](#reverse-proxy-caddy-für-das-dashboard). | `TRUSTED_PROXIES` |
| Admin-Benutzername | `admin` | Anmeldename im Dashboard (1 bis 64 Zeichen: `A-Z a-z 0-9 . _ @ -`). Die laufende Sitzung bleibt bei einer Änderung bestehen. | `ADMIN_USER` |

Die übrigen Tabs, ebenfalls in der Datenbank gespeichert:

| Tab | Inhalt |
|---|---|
| Relays | Relays anlegen, bearbeiten, löschen (Startwert bei `install`: `RELAYS`). |
| Verteilung & Prüfungen | Anteil aktiver Relays, schonendes Hochfahren, Erreichbarkeitsprüfung, Blacklist-Prüfung und automatische Sperre, Blacklist-Zonen, Spamhaus-DQS-Key, Verschlüsselung zu den Relays, Aufbewahrung. |
| Alarme & Spam-Bremse | Empfängeradresse und Webhook für Alarme, Schwellen, Wochenbericht, Spam-Bremse mit Ausnahmen. |
| NetworkBox Domains | Domains, die in den Ranglisten der Statistik ausgeblendet werden (siehe [NetworkBox Domains](#networkbox-domains)). |
| SMTP-Benutzer | Zugänge für Port 587. |
| Zugang | Passwort und Zwei-Faktor-Anmeldung des eigenen Kontos, weitere Dashboard-Benutzer (siehe [Dashboard-Benutzer und Zwei-Faktor](#dashboard-benutzer-und-zwei-faktor)). |

**Startwerte.** Die Umgebungsvariablen in der letzten Spalte übernimmt der Dienst beim Start nur für Einstellungen, für die in der Datenbank noch kein Wert steht: aus der Umgebungsvariablen, wenn sie gesetzt und nicht leer ist, sonst den Standard. Danach wird die Umgebungsvariable ignoriert, die Datenbank gilt. `RELAYS` wirkt nur beim allerersten Start. Ein ungültiger Startwert verhindert den Start nicht: Der Dienst schreibt eine Warnung ins Log (`./setup.sh logs`) und übernimmt die gültigen Einträge einer Liste (auch bei `RELAYS`) bzw. bei der Mailgröße die nächste erlaubte Grenze, sonst den Standard; `setup.sh` nennt den Wert, der stattdessen gilt. Bei `install` prüft `setup.sh` die Startwerte vorher und lehnt ungültige ab. `setup.sh` legt diese Werte nur für den ersten Start in `.env` ab und entfernt sie danach wieder (siehe [setup.sh – Befehle](#setupsh--befehle)).

Einzelne Werte lassen sich auf dem Server auch ohne Dashboard auslesen, z. B. ein vergessener Benutzername:

```bash
docker exec smtp-relay smtplb get admin_user     # auch: mail_hostname, mynetworks, trusted_proxies,
                                                  # message_size_limit, inet_protocols, relays
```

(Containername aus `SMTPLB_CONTAINER`.) `./setup.sh status` zeigt Hostname und Dashboard-Benutzer ebenfalls an.

**Was im Container ankommt.** `docker-compose.yml` enthält kein `env_file`, sondern eine feste Liste: `SMTP_PORT`, `SUBMISSION_PORT`, `HTTP_PORT`, `HTTP_BIND`, `DNS_PORT`, `TZ` und die Startwerte `MAIL_HOSTNAME`, `MYNETWORKS`, `RELAYS`, `TRUSTED_PROXIES`, `MESSAGE_SIZE_LIMIT`, `INET_PROTOCOLS`, `ADMIN_USER`, diese aber nur, solange sie in `.env` stehen. `GITHUB_TOKEN`, `SMTPLB_IMAGE`, `SMTPLB_CONTAINER`, `SMTPLB_BRANCH` und `ADMIN_PASSWORD` bleiben auf dem Host und sind in `docker inspect` und `/proc/1/environ` des Containers nicht zu finden. Prüfen:

```bash
docker inspect smtp-relay --format '{{range .Config.Env}}{{println .}}{{end}}'
```

Nach dem Update von einer älteren `setup.sh`, die noch `env_file: .env` benutzte, wird der Container einmal neu erstellt und enthält das Token dann nicht mehr.

**Regeln für Werte.** Werte ohne Anführungszeichen schreiben (Anführungszeichen um den ganzen Wert und ein Kommentar nach ` #` sind erlaubt, ebenso ein vorangestelltes `export`). Bei doppelten Schlüsseln gilt der letzte. Leerzeichen am Ende und CRLF-Zeilenenden stören nicht. Ein `$` im Wert ist verboten, denn Compose würde es als Variable auswerten und den Wert stillschweigend verändern. `setup.sh` lehnt eine `.env` mit `$` oder mit ungültigen Werten (Ports, Zeitzone, `HTTP_BIND`, `SMTPLB_*`) vor jedem Start oder Neustart ab und lässt den laufenden Container in Ruhe. Ein ungültiger Startwert (z. B. `MESSAGE_SIZE_LIMIT`) verhindert den Start nicht (siehe oben). Für die Compose-Interpolation zählt nur `.env`, nicht die Umgebung der Shell, aus der `setup.sh` aufgerufen wird.

## Reverse-Proxy (Caddy) für das Dashboard

Das Dashboard spricht nur HTTP. Ein Caddy davor übernimmt TLS und Zertifikate.

```caddyfile
smtp-lb-admin.example.com {
    reverse_proxy 127.0.0.1:8443
}
```

Caddy setzt `X-Forwarded-For` und `X-Forwarded-Proto` selbst. Das Dashboard setzt das Session-Cookie nur dann als `Secure`, wenn der Proxy `X-Forwarded-Proto: https` mitschickt.

Welche Proxys als vertrauenswürdig gelten, steht im Dashboard unter Einstellungen, Tab "Server", "Vertraute Proxys" (Standard: `127.0.0.1`, `::1`), nicht mehr in `.env`. Eine Änderung wirkt ab der nächsten Anfrage.

- Läuft Caddy auf demselben Server, setze `HTTP_BIND=127.0.0.1` (`./setup.sh reconfigure`). Dann ist das Dashboard von außen nicht erreichbar. Die vertrauten Proxys `127.0.0.1`, `::1` (Standard) passen.
- Läuft Caddy auf einem anderen Server, lasse `HTTP_BIND=0.0.0.0`, erlaube Port 8443 in der Firewall nur für dessen IP und trage diese IP als vertrauten Proxy ein. Bei der Installation geht das gleich mit `TRUSTED_PROXIES=192.0.2.20`.
- Läuft Caddy selbst in Docker (Bridge-Netz), sieht das Dashboard die Docker-Gateway-IP (z. B. `172.18.0.1`) als Absender. Trage diese als vertrauten Proxy ein.
- Läuft Caddy in einem Docker-Netz mit wechselnden Adressen, darf die Liste auch ein Netz enthalten, z. B. `172.18.0.0/16`.
- Stimmt die Liste nicht, sieht das Dashboard als Client-IP immer die IP des Proxys. Die Bremse bei falschen Passwörtern sperrt dann alle gemeinsam (auch den Admin). Kommt `X-Forwarded-For` von einer Adresse, die nicht in der Liste steht, schreibt der Dienst deshalb einmal eine Warnung ins Log (`./setup.sh logs`). Entfernst du im Dashboard genau den Proxy, über den du gerade angemeldet bist, wird die Änderung gespeichert, das Dashboard zeigt aber eine Warnung. Die Bremse greift nach 5 Fehlversuchen innerhalb von 10 Minuten von derselben IP und gilt, bis der älteste dieser Fehlversuche 10 Minuten zurückliegt. Jeder Versuch zählt schon vor der Passwortprüfung, auch viele gleichzeitige Versuche ergeben also höchstens 5 Prüfungen. In dieser Zeit wird auch das richtige Passwort abgewiesen (HTTP 429). Ein erfolgreicher Login setzt den Zähler zurück, ein Neustart des Containers ebenfalls.

Beispiel (ufw) für Caddy auf `192.0.2.20`:

```bash
sudo ufw allow from 192.0.2.20 to any port 8443 proto tcp
sudo ufw deny 8443/tcp
```

Docker setzt bei veröffentlichten Ports eigene iptables-Regeln. Hier gilt das nicht, weil der Container im Host-Netzwerk läuft und `ufw` greift. Prüfe die Regeln trotzdem von außen.

## Clients anbinden

Port 25 (intern, ohne Anmeldung):

- Nur Absender-IPs aus den erlaubten Netzen (Dashboard, Einstellungen, Server) und localhost dürfen senden. Eine Änderung wirkt sofort, ohne Neustart. Alle anderen werden abgewiesen (`Client host rejected`, im Dashboard unter "Abgelehnt") und dürfen höchstens 30 Verbindungen pro Minute aufbauen. Der Loadbalancer ist kein offenes Relay.
- Adressen mit `<` oder `>` (möglich in einem Local-Part in Anführungszeichen, z. B. `"a>b"@example.com`) werden mit `554 invalid address` abgelehnt, auf Port 25 und 587. Solche Adressen könnten sonst Felder im Postfix-Log und damit die Statistik fälschen. Normale Adressen, auch in Anführungszeichen, und der leere Absender `<>` (Bounces) gehen durch.
- Als SMTP-Server im Client bzw. Smarthost den Loadbalancer (seinen Hostnamen) eintragen, Port 25, keine Anmeldung. TLS ist auf diesem Port optional.

Port 587 (mit Anmeldung):

- Benutzer legst du im Dashboard an (Einstellungen, "SMTP-Benutzer"; Name: `a-z 0-9 . _ @ + -`, Passwort mindestens 12 Zeichen, "Erzeugen" macht eines). Das Passwort wird nur direkt nach dem Anlegen angezeigt. Gespeichert wird nur ein Hash (Argon2id, 19 MiB, 2 Durchläufe). Hashes aus Version 1.0 (PBKDF2) funktionieren weiter; ein neues Passwort wird als Argon2id gespeichert.
- Im Client: Server = Hostname des Loadbalancers, Port 587, Verschlüsselung STARTTLS (erforderlich, ohne TLS wird nicht angemeldet), Anmeldung mit Benutzername und Passwort (PLAIN/LOGIN).

TLS-Zertifikat:

- Beim ersten Start erzeugt der Dienst ein selbstsigniertes Zertifikat (10 Jahre, CN = Hostname). Clients, die das Zertifikat prüfen, melden einen Fehler, solange es nicht vertraut ist.
- Wird der Hostname später im Dashboard geändert, bleibt das vorhandene Zertifikat (mit dem alten Namen). Für den neuen Namen ein eigenes Zertifikat ablegen (unten) oder `data/tls/cert.pem` und `key.pem` löschen und `./setup.sh restart` ausführen; dann entsteht ein neues selbstsigniertes.
- Eigenes Zertifikat verwenden: Kette in `data/tls/cert.pem` und Schlüssel in `data/tls/key.pem` ablegen und `./setup.sh restart` ausführen.

```bash
sudo cp fullchain.pem data/tls/cert.pem
sudo cp privkey.pem   data/tls/key.pem
sudo chmod 600 data/tls/key.pem
./setup.sh restart
```

## Dashboard

Aufruf über die Adresse des Reverse-Proxys. Anmeldung mit dem Admin-Benutzernamen (Standard `admin`, änderbar unter Einstellungen, Server) und dem Passwort aus der Installation (ändern mit `./setup.sh passwd` oder im Dashboard unter Einstellungen). Den Benutzernamen gibt das Dashboard erst nach der Anmeldung preis. Eine Sitzung gilt 12 Stunden und verlängert sich bei Benutzung, endet aber spätestens 7 Tage nach der Anmeldung. Die Navigation hat elf Bereiche, dazu "Abmelden":

- **Übersicht**: Zustandsbanner (mit Hinweis und Link zu den Einstellungen, wenn noch kein Relay angelegt ist oder außer dem Server selbst niemand einliefern darf, weil es weder erlaubte Netze noch SMTP-Benutzer gibt), alle Relays mit Zustand (aktiv, standby, gesperrt, nicht erreichbar), Hinweis bei Notbetrieb ("aktiv trotz Sperre", "wird aber weiter benutzt"), Lastanteil (Anteil an den erfolgreichen Übergaben der letzten Stunde bzw. 24 Stunden), Zahl der zurückgestellten Zustellversuche und Bounces, angekündigte Höchstgröße (SIZE), Blacklist-Ergebnis, Ergebnis des letzten SMTP-Tests und letzter Fehler. Hier sperrst du Relays (mit Begründung und optionalem Ablaufdatum) und gibst sie wieder frei. "Jetzt prüfen" startet Erreichbarkeitstest und Blacklist-Abfrage sofort.
- **Statistik**: Verlauf und Ranglisten für 24 Stunden, 7, 30 oder 90 Tage: Last je Relay, Absenderdomains, Empfängerdomains, einliefernde Clients (IP und Login). Ein Klick auf eine Domain öffnet ein Fenster mit den einzelnen E-Mail-Adressen dieser Domain (höchstens die 500 häufigsten); dort lässt sich die Domain auch ausblenden (siehe [NetworkBox Domains](#networkbox-domains)). Auf ein Relay einschränkbar (die Clients-Liste gibt es nur gesamt).
- **Relay-Historie**: wann welches Relay aktiv, gesperrt, nicht erreichbar oder gelistet war, und wer davor auffällig verschickt hat (siehe [Relay-Historie und Verursacher](#relay-historie-und-verursacher)).
- **Zustellungen**: einzelne Zustellversuche mit Status, Relay, Domains, Client und Antwort des Relays. Filter nach Status und Relay. Die Suche findet Teile von Domains, Client-IP, Login, Queue-ID und Antworttext, auch bei abgelehnten Einlieferungen: Wer eine fehlende Mail sucht, findet sie hier auch dann, wenn sie nicht angenommen wurde. Ohne Suche fehlen die Ablehnungen in der Liste, damit viele davon die Zustellungen nicht verdrängen.
- **Endzustellung**: ob Gmail, Microsoft und andere die Mails wirklich annehmen, und die Warteschlange auf jedem Relay (siehe [Agent auf den Relays](#agent-auf-den-relays)).
- **Domain-Prüfung**: ob SPF, DKIM und DMARC der Absenderdomains zum Versand über die Relays passen (siehe [Domain-Prüfung](#domain-prüfung)).
- **Spam-Bremse**: wer in der letzten Stunde wie viel verschickt hat, Warnungen und Sperren (siehe [Spam-Bremse](#spam-bremse)).
- **Abgelehnt**: Einlieferungen, die der Loadbalancer nicht angenommen hat, mit Grund (siehe [Abgelehnte Einlieferungen](#abgelehnte-einlieferungen)).
- **Warteschlange**: aktuelle Mails in der Postfix-Warteschlange (Domains, Grund der Verzögerung). "Jetzt zustellen" stößt einen Zustellversuch für alle sofort an.
- **Einstellungen**: sieben Tabs. "Server" (Hostname, erlaubte Netze, maximale Mailgröße, IP-Protokolle, vertraute Proxys, Admin-Benutzername; die Ports und die Dashboard-Adresse aus `.env` nur zur Ansicht), "Relays", "Verteilung & Prüfungen", "Alarme & Spam-Bremse", "NetworkBox Domains", "SMTP-Benutzer" und "Zugang" (eigenes Passwort, Zwei-Faktor-Anmeldung, Dashboard-Benutzer; siehe [Einstellungen im Dashboard](#einstellungen-im-dashboard)).
- **Protokoll**: Verlauf aller Änderungen (Sperren, Freigaben, automatische Aktivierungen, Anmeldungen, fehlgeschlagene Anmeldungen), die letzten 200 oder 1000 Einträge, filterbar.

**Zählweise.** "Zugestellt" und "unzustellbar" zählen je Empfänger. "Zurückgestellt" zählt zurückgestellte Zustellversuche: Jeder erneute Versuch derselben Mail wird wieder gezählt (eine Mail, die viermal scheitert und dann ankommt, ergibt vier zurückgestellte Versuche und eine Zustellung). Eine Mail, die bis zum Ende der Frist (5 Tage) nicht zugestellt werden konnte, zählt einmal als unzustellbar. Das Volumen zählt jede Mail einmal, auch bei mehreren Empfängern. Abgelehnte Einlieferungen zählen in der Statistik nicht unter den vom Client behaupteten Domains; Gründe und Clients zeigt die Ansicht "Abgelehnt".

### Relay-Historie und Verursacher

Zeitleiste je Relay für 7, 30 oder 90 Tage und eine Liste aller Blacklist-Einträge mit Beginn, Ende und Dauer. Beim Update auf 1.7 trägt der Dienst die Vergangenheit aus dem Protokoll nach; Listungen stehen dort nur, wenn sie zu einer automatischen Sperre geführt haben. Einträge bleiben 400 Tage nach ihrem Ende.

"Verursacher" zeigt, wer in den 6, 24 oder 72 Stunden vor einer Listung über dieses Relay verschickt hat: Absenderadressen, Absenderdomains, Clients und Logins, sortiert nach Auffälligkeit (Menge, Anstieg gegenüber dem Durchschnitt der sieben Tage davor, Fehlerquote). Das ist ein Hinweis, kein Beweis: Blacklists nennen den Auslöser nicht. Clients und Logins gibt es nur so lange, wie einzelne Zustellungen aufbewahrt werden.

### Schonendes Hochfahren

Ein wieder freigegebenes Relay bekommt, sobald es aktiv wird, erst 10 %, dann 25, 50 und 75 % der Last eines normalen Relays. Nach der eingestellten Zeit (Einstellungen, "Schonend hochfahren", Standard 3 Tage, 0 = aus) läuft es voll mit. Solange es sich schont, wird es bei einem Wechsel nur gewählt, wenn kein anderes Relay in Reserve ist. Ist es das einzige aktive Relay, trägt es trotzdem die ganze Last.

### Agent auf den Relays

Der Loadbalancer sieht nur, ob ein Relay eine Mail angenommen hat. Was danach passiert, meldet ein kleiner Dienst auf dem Relay (`smtplb-agent`, eine Python-Datei ohne weitere Pakete):

- Länge und Alter der lokalen Warteschlange,
- jedes Zustellergebnis aus dem Postfix-Log: angenommen, verzögert oder abgelehnt, mit der Antwort des Empfängerservers.

Über die Queue-ID, die das Relay bei der Annahme nennt ("queued as ..."), ordnet der Loadbalancer jedes Ergebnis Absender und Login zu. Das klappt auch, wenn auf dem Relay ein Inhaltsfilter (z. B. Amavis) auf `127.0.0.1` dazwischen sitzt.

**Einrichten:** Einstellungen, Relays, "Agent einrichten", Adresse des Dashboards prüfen, "Befehl erzeugen" und den Befehl auf dem Relay ausführen. Er enthält einen Code, der einmal und eine Stunde lang gilt; den eigentlichen Schlüssel holt sich der Agent selbst. Voraussetzungen: Postfix, systemd, Python 3.7 oder neuer, `curl`, und das Relay muss das Dashboard per HTTPS erreichen. Hört das Dashboard nur auf `127.0.0.1`, geht das über den Reverse-Proxy; beschränkt der den Zugriff, müssen die Relays `/agent/` und `/api/agent/` erreichen.

```bash
journalctl -u smtplb-agent                                                              # Log
curl -fsSL https://DASHBOARD/agent/install.sh | sudo bash -s -- https://DASHBOARD       # aktualisieren (ohne Code)
curl -fsSL https://DASHBOARD/agent/install.sh | sudo bash -s -- --uninstall             # entfernen
```

**Sicherheit:** Der Agent verbindet sich nur nach außen, öffnet keinen Port, nimmt keine Befehle entgegen und aktualisiert sich nicht selbst. Er läuft als eigener Benutzer; nur wenn das Mail-Log ausschließlich für root lesbar ist, läuft er als root ohne Schreibrechte. Von Empfängern überträgt er nur die Domain. Der Schlüssel erlaubt nur Meldungen für dieses eine Relay, keinen Zugriff auf das Dashboard. Er meldet ab dem Zeitpunkt der Einrichtung; war er länger als sechs Stunden gestoppt, überspringt er ältere Zeilen.

**Anbieter-Ausweichen:** Lehnt ein bekannter Anbieter (Google, Microsoft, GMX/WEB.DE, Telekom und andere) innerhalb einer Stunde mindestens 10 Mails und 30 % der Zustellversuche eines Relays wegen Ruf der IP oder Menge ab, gehen Mails an diesen Anbieter sechs Stunden lang über andere Relays, notfalls über ein Relay aus der Reserve. Danach wird es wieder versucht. Alle anderen Mails laufen unverändert. Welche Domains zu einem Anbieter gehören, lernt der Dienst aus den Meldungen. Abschalten: Einstellungen, "Anbieter-Ausweichen".

Ergebnisse von Mails, die nicht über den Loadbalancer kamen (auch Bounces, die das Relay selbst verschickt), zählen mit und sind entsprechend gekennzeichnet. Einzelne Ergebnisse bleiben so lange wie einzelne Zustellungen, Summen so lange wie die Statistik.

### NetworkBox Domains

Liste interner Report-Domains, die in der Statistik unter Absenderdomains und Empfängerdomains nicht erscheinen sollen. Hinzufügen: in der Statistik auf die Domain klicken, "Zu NetworkBox Domains hinzufügen". Bearbeiten: Einstellungen, Tab "NetworkBox Domains", eine Domain pro Zeile (höchstens 2000). `example.com` blendet genau diese Domain aus, `*.example.com` alle ihre Subdomains (nicht `example.com` selbst).

Ausgeblendet wird nur in diesen beiden Ranglisten, andere Domains rücken nach. Verlauf, Summen, Clients, Relays und "Zustellungen" enthalten die Mails weiterhin. Ein Hinweis in der Statistik nennt, wie viele Domains und Vorgänge im gewählten Zeitraum ausgeblendet sind. Gezählt wird unverändert weiter: Wer eine Domain von der Liste nimmt, sieht auch ihre früheren Zahlen wieder.

### Dashboard-Benutzer und Zwei-Faktor

Unter Einstellungen, Tab "Zugang", legst du weitere Benutzer an. "Administrator" darf alles, "Nur ansehen" sieht alle Ansichten außer den Einstellungen und kann nichts ändern (das prüft der Server, nicht nur die Oberfläche). Der Haupt-Admin aus der Installation bleibt immer bestehen; nur sein Passwort setzt `./setup.sh passwd` zurück.

Jeder Benutzer kann für sich die Zwei-Faktor-Anmeldung einschalten: QR-Code mit einer Authenticator-App scannen, Code bestätigen, die acht Ersatzcodes aufbewahren. Jeder Code gilt nur einmal. Voraussetzung ist eine richtig gehende Uhr auf Server und Telefon. Sind Telefon und Ersatzcodes verloren, setzt ein Administrator sie zurück, beim Haupt-Admin die Konsole:

```bash
docker exec smtp-relay smtplb reset-2fa            # Haupt-Admin
docker exec smtp-relay smtplb reset-2fa lena       # anderer Benutzer
```

Die Schlüssel für die Zwei-Faktor-Codes liegen in der Datenbank und damit auch im Backup.

### Domain-Prüfung

Für jede Absenderdomain der letzten sieben Tage (die 300 stärksten, ohne NetworkBox Domains) prüft der Dienst einmal täglich im DNS:

- **SPF**: Darf jedes Relay mit seiner Versand-IP für diese Domain verschicken? Fehlt eins, nennt das Dashboard den Eintrag, der zu ergänzen ist. Geprüft werden alle Relays mit bekannter öffentlicher IPv4-Adresse, auch die in Reserve: Fällt ein Relay aus, übernehmen sie.
- **DKIM**: Selektoren stehen nur in den Mails. Postfix schreibt deshalb Domain und Selektor jeder durchlaufenden Signatur ins Log, der Dienst prüft, ob der Schlüssel dazu im DNS steht. Signiert erst das Relay, ist hier keine Signatur zu sehen; das ist dann kein Fehler. Ob die Signatur selbst gültig ist, wird nicht geprüft.
- **DMARC**: Gibt es einen Eintrag für die Domain oder die übergeordnete?

Ausgewertet wird die technische Absenderdomain (Envelope, Return-Path), nicht die sichtbare "Von"-Adresse. SPF-Einträge mit Makros kann die Prüfung nicht auswerten und meldet sie als fehlerhaft, obwohl sie gültig sein können.

### Spam-Bremse

Ein gestohlenes Passwort ist eine häufige Ursache für Blacklist-Einträge. Die Spam-Bremse zählt bei der Annahme die Empfänger je Login, Client-IP und Absenderadresse in der letzten Stunde. Sie löst aus, wenn es mehr sind als das Dreifache der stärksten Stunde, die dieser Absender in den letzten 14 Tagen hatte, frühestens ab 500 (beides einstellbar). Wer noch nie verschickt hat, darf also bis 500 Empfänger je Stunde.

| Einstellung | Wirkung |
|---|---|
| Nur warnen (Standard) | Alarm, sonst nichts. Dieselbe Quelle wird höchstens alle sechs Stunden gemeldet. |
| Login und Absenderadresse sperren | Automatische Sperre für die Sperrdauer (Standard 60 Minuten), bei IPs nur eine Warnung. Sinnvoll, wenn hinter einer IP viele Absender stehen. |
| Login, Absenderadresse und IP sperren | wie oben, auch IPs |
| Aus | keine Prüfung |

Gesperrte Absender bekommen `450 4.7.1`, eine vorläufige Ablehnung: Mailserver versuchen es später erneut, es geht nichts verloren, solange die Sperre kürzer ist als deren Frist. Schon angenommene Mails werden noch zugestellt. **Ausnahmen** trägst du auf der Seite "Spam-Bremse" oder in den Einstellungen ein: Domains (`example.com`, `*.example.com` für Subdomains), IPs, Netze (`10.0.0.0/8`), einzelne Absenderadressen und Logins. Passende Mails zählen gar nicht mit, auch nicht bei IP und Login; automatische Sperren für einen neu ausgenommenen Eintrag hebt der Dienst sofort auf. Mails von NetworkBox Domains zählen ebenfalls nicht. Beides gilt auch, wenn jemand mit gestohlenem Passwort eine ausgenommene Domain als Absender benutzt, deshalb Ausnahmen sparsam vergeben. Die eigenen Alarm-Mails und der Loadbalancer selbst werden nie gesperrt. Von Hand sperrst du Absender unter "Spam-Bremse" oder direkt in der Verursacher-Liste. Nach einer Freigabe von Hand bleibt der Absender mindestens eine Stunde frei.

### Alarme und Wochenbericht

Unter Einstellungen, Tab "Alarme & Spam-Bremse". Gemeldet werden, zusätzlich zu Relay-Wechsel und Spam-Bremse:

| Alarm | wann |
|---|---|
| Kein Relay erreichbar | nach einer Minute |
| Relay auf einer Blacklist | sofort, auch für Relays in Reserve, mit den auffälligsten Absendern |
| Warteschlange voll | ab 500 Mails für fünf Minuten, auf dem Loadbalancer und mit Agent auf jedem Relay |
| Viele unzustellbare Mails | ab 10 % einer Stunde und mindestens 50 Stück |
| Anbieter lehnt ein Relay ab | sofort (nur mit Agent) |
| Agent meldet sich nicht | nach 15 Minuten |

Ist ein Problem fünf Minuten vorbei, kommt eine Entwarnung. Alarme gehen per E-Mail und zusätzlich an einen Webhook (Slack, Microsoft Teams, Telegram oder eigene Adresse per JSON). Den Webhook solltest du einrichten: Fallen alle Relays aus, bleibt die Alarm-Mail in der Warteschlange liegen, der Webhook kommt trotzdem an. Der Webhook überträgt die Alarmtexte, also auch Absenderadressen und Relay-Namen, an den jeweiligen Dienst. Die gespeicherte Adresse bzw. das Bot-Token zeigt das Dashboard nicht wieder an; in Datenbank und Backup steht sie im Klartext. Nicht zustellbare Alarme versucht der Dienst zwei Tage lang erneut. Dass der Loadbalancer selbst ausfällt, kann er nicht melden, das muss eine externe Überwachung tun.

Der Wochenbericht kommt montags ab 8 Uhr per E-Mail: Mengen im Vergleich zur Vorwoche, Anteil und Ausfälle je Relay, Blacklist-Einträge, Annahme bei den Empfängern, stärkste Absenderdomains, Fälle der Spam-Bremse.

### Benachrichtigung bei Relay-Wechsel

Unter Einstellungen, Tab "Alarme & Spam-Bremse", trägst du eine Empfängeradresse ein (leer = keine Mails). Sobald sich ändert, welche Relays aktiv sind, geht eine Mail dorthin: welches Relay herausgefallen ist und warum (Blacklist mit Namen der Liste, nicht erreichbar, Sperre im Dashboard, gelöscht), welches nachgerückt ist und der Stand aller Relays. "Testmail senden" prüft den Weg.

- Absender ist die Adresse im Feld "Absender", ohne Eintrag `notify@<Hostname>` mit dem Hostnamen aus dem Tab "Server". Die Spam-Bremse sperrt diese Adresse nie automatisch. Der SPF-Eintrag ihrer Domain sollte die öffentlichen IPs der Relays erlauben, sonst kann der Empfänger die Mail ablehnen oder als Spam einsortieren.
- Die Mail geht etwa 15 bis 20 Sekunden nach dem Wechsel raus; mehrere Wechsel in dieser Zeit ergeben eine Mail. Auch Wechsel durch eine manuelle Sperre oder einen geänderten Anteil aktiver Relays werden gemeldet.
- Sie läuft über die eigenen, dann aktiven Relays und erscheint deshalb in Statistik und Zustellungen. Ist kein Relay verfügbar, wartet sie in der Warteschlange und kommt erst danach an; ein Webhook meldet das trotzdem.
- Einen Relay-Wechsel meldet der Dienst nicht, wenn ein Reserve-Relay gelistet wird oder ausfällt oder wenn das letzte verfügbare Relay trotz Listung aktiv bleibt, denn dann wechselt nichts.

### Abgelehnte Einlieferungen

Die Ansicht "Abgelehnt" zeigt für 24 Stunden, 7, 30 oder 90 Tage, was der Loadbalancer auf Port 25 und 587 abgewiesen hat und warum: Summen je Grund, zeitlicher Verlauf, die Clients mit den meisten Ablehnungen und die einzelnen Einträge. Filter: Grund, Port und Client (Klick auf die IP), dazu eine Suche in Client-IP, Login, Domains und Antworttext. Die Filter gelten für die einzelnen Einträge, Summen und Verlauf zeigen immer alles.

| Grund | Bedeutung | Abhilfe |
|---|---|---|
| IP nicht freigegeben | Die Client-IP steht auf Port 25 nicht in den erlaubten Netzen. | IP unter Einstellungen, Server, "Erlaubte Netze" eintragen, oder Port 587 mit SMTP-Benutzer verwenden. |
| Falsche Zugangsdaten | Benutzername oder Passwort falsch. | Zugangsdaten im Gerät prüfen. Von fremden IPs sind es meist Rateversuche. |
| Anmeldung erforderlich | Auf Port 587 ohne Anmeldung gesendet. | SMTP-Benutzer im Gerät hinterlegen. |
| TLS erforderlich | Auf Port 587 ohne STARTTLS. | STARTTLS im Gerät einschalten. |
| Mail zu groß | Größer als die wirksame maximale Mailgröße. | Kleiner senden oder das Limit anheben (siehe [Grenzen](#grenzen)). |
| Ungültige Adresse | Absender- oder Empfängeradresse fehlerhaft. | Adresse im sendenden Programm korrigieren. |
| Zu viele Verbindungen | Der Client überschreitet das Verbindungslimit. | Im sendenden Programm weniger Verbindungen einstellen. |
| Sonstiges | Keinem bekannten Grund zugeordnet. | Antworttext des Eintrags lesen. |

Die Summen je Grund und Client sind genau. Einzelne Einträge speichert der Dienst je Client-IP und Stunde höchstens 20, damit ein fehlerhaftes Gerät oder ein Angreifer die Datenbank nicht füllt. Aus demselben Grund unterscheidet er je Stunde höchstens 1000 Client-IPs; alle weiteren zählt er zusammen als "weitere Clients". Die Einträge bleiben so lange wie einzelne Zustellungen (Standard 14 Tage), die Summen so lange wie die Statistik (Standard 90 Tage). Ablehnungen aus der Zeit vor dieser Funktion ordnet der Dienst beim Update einmalig anhand des gespeicherten Antworttexts ein; für sie ist die Verteilung auf die Gründe zum Teil geschätzt.

### Verschlüsselung zu den Relays

Unter Einstellungen, Tab "Verteilung & Prüfungen", "Verschlüsselung zu den Relays (TLS)":

| Einstellung | Wirkung (Postfix `smtp_tls_security_level`) |
|---|---|
| Opportunistisch (Standard) | `may`: TLS, wenn das Relay es anbietet, sonst unverschlüsselt. Ein Angreifer im Netz zwischen Loadbalancer und Relay kann die Verschlüsselung unterdrücken. |
| TLS erzwingen | `encrypt`: nur verschlüsselt. Das Zertifikat des Relays wird nicht geprüft; das schützt vor Mitlesen, nicht vor einem untergeschobenen Relay. |
| TLS mit Zertifikatsprüfung | `secure`: nur verschlüsselt und nur, wenn das Zertifikat gültig ist und zum Hostnamen des Relays passt. Relays, die per IP-Adresse eingetragen sind oder ein selbstsigniertes Zertifikat haben, scheitern. |

Achtung: Kann ein Relay das Verlangte nicht, werden alle Mails an dieses Relay zurückgestellt (nicht zurückgewiesen) und bleiben in der Warteschlange, bis die Einstellung geändert oder das Relay angepasst ist. Vorher prüfen, ob alle Relays STARTTLS (und ein passendes Zertifikat) haben.

## Daten und Datenschutz

Alles liegt in `data/` neben `setup.sh`. Die Unterverzeichnisse gehören root (der Container läuft als root). Die Mail-Warteschlange darin ist der einzige Ort, an dem noch nicht zugestellte Mails liegen: `data/` nicht löschen, solange dort noch Mails warten.

| Pfad | Inhalt |
|---|---|
| `data/db/smtplb.sqlite` | Relays, Einstellungen, SMTP-Benutzer (Passwort-Hashes), Dashboard-Passwort (Argon2-Hash), Statistik, Protokoll |
| `data/tls/` | `cert.pem`, `key.pem` |
| `data/spool/` | Postfix-Warteschlange (enthält die Mails bis zur Übergabe) |
| `data/log/mail.log` | Postfix-Log (rotiert ab 50 MB, es bleiben 5 alte Dateien, komprimiert) |

**Was im Dashboard (Datenbank) steht:**

- Absender- und Empfängerdomain,
- seit Version 1.4 die vollständigen Absender- und Empfängeradressen angenommener Mails, als Summen je Stunde, Relay und Status (für die Adressliste in der Statistik). Beim ersten Start nach dem Update trägt der Dienst sie einmalig aus dem noch vorhandenen `mail.log` nach,
- IP des Clients und, bei Port 587, den Login-Namen,
- Zeitpunkt, Größe, Status (zugestellt, zurückgestellt, unzustellbar, abgelehnt), Relay und die Statusmeldung des Relays bzw. von Postfix (höchstens 300 Zeichen),
- bei abgelehnten Einlieferungen: Zeitpunkt, Grund, Port, IP des Clients, die von ihm behaupteten Absender- und Empfängerdomains (ungeprüft), der Antworttext mit unkenntlich gemachten Postfachnamen und, wenn Postfix ihn protokolliert, der versuchte Login-Name (höchstens 64 Zeichen; auch ein vertippter). Hat er die Form einer E-Mail-Adresse und ist kein angelegter SMTP-Benutzer, bleibt nur die Domain (`…@example.com`). Das versuchte Passwort wird nie gespeichert. Dazu Summen je Stunde, Grund, Port und Client-IP.

Nicht gespeichert werden Betreff und Inhalt der Mails und die vollständigen Adressen abgelehnter Einlieferungen. (Ein SMTP-Benutzer, den du selbst in Form einer Adresse anlegst, steht als Login-Name vollständig in der Datenbank.) Die Statusmeldung ist freier Text des Relays; manche Relays wiederholen darin die Empfängeradresse (z. B. `550 5.1.1 <name@example.com>: Recipient address rejected`). Vor dem Speichern ersetzt der Dienst darin jede Adresse durch `…@domain` (im Beispiel: `550 5.1.1 …@example.com: Recipient address rejected`). Das gilt auch für den Grund der Verzögerung in der Ansicht "Warteschlange".

Rechte: `data/db/` ist nur für root lesbar (0700, Datenbankdateien 0600), ebenso `data/log/` (0700). `data/` selbst bleibt für Postfix durchsuchbar.

**`data/log/mail.log` enthält ebenfalls die vollständigen Absender- und Empfängeradressen** (Zeilen mit `from=<…>` und `to=<…>`), dazu Client-IPs und Login-Namen, und für jede Mail Größe, Relay und Status. Anders als die Datenbank enthält es auch die Adressen abgelehnter Einlieferungen und jede Mail einzeln. Beschränke den Zugriff auf `data/` (Rechte, Backups, Log-Sammler) entsprechend und berücksichtige die Datei in deiner Aufbewahrungs- und Löschpflicht. Sie wird nur nach Größe rotiert (50 MB, 5 Dateien), nicht nach Alter.

Aufbewahrung in der Datenbank (Standard, im Dashboard unter Einstellungen einstellbar):

- Einzelne Zustellungen und einzelne Ablehnungen: 14 Tage ("Einzelne Zustellungen aufbewahren", 1 bis 365).
- Stündliche Summen der Statistik, auch je E-Mail-Adresse und der Ablehnungen je Client-IP: 90 Tage ("Statistik aufbewahren", 1 bis 3650).
- Protokoll der Änderungen: 365 Tage (fest).
- Metadaten der Mails in der Warteschlange (Client-IP, Login, Absenderadresse): 8 Tage (fest).

Ältere Einträge löscht der Dienst automatisch (alle 10 Minuten).

## Backup und Wiederherstellung

```bash
./setup.sh backup
```

Das Archiv `backups/smtp-relay-<Datum>-<Uhrzeit>.tar.gz` enthält:

- `data/db/`: eine konsistente Kopie der Datenbank (SQLite-Backup bei laufendem Betrieb, mit Integritätsprüfung),
- `data/tls/`: Zertifikat und privater Schlüssel,
- `.env` (mit `GITHUB_TOKEN`, falls gesetzt) und `docker-compose.yml`. Hostname, erlaubte Netze, vertraute Proxys, Mailgröße, IP-Protokolle und Admin-Benutzer stecken in der Datenbank.

Es enthält Passwort-Hashes, den privaten TLS-Schlüssel und das Token und ist deshalb nur für den Besitzer lesbar (Rechte 600, `backups/` 700). Kopiere es nur verschlüsselt oder auf gesicherte Ziele. Es bleiben die neuesten 14 Archive im Verzeichnis `backups/`. `backups/` liegt auf demselben Server wie die Daten: Für ein echtes Backup die Archive regelmäßig woandershin kopieren.

**Nicht enthalten** sind die Mail-Warteschlange (`data/spool/`) und das Postfix-Log (`data/log/`). Mails, die bei einem Totalverlust noch in der Warteschlange lagen, sind weg. Das Backup funktioniert auch bei angehaltenem Container (dann über einen kurzen Hilfscontainer mit dem Image).

**Wiederherstellen** (getestet: neuer, leerer Ordner, Archiv entpacken, `install`, danach Login mit dem alten Dashboard-Passwort, SMTP-Benutzer, Einstellungen, TLS-Zertifikat und Anmeldung auf Port 587 wie vorher):

```bash
# auf dem neuen Server: Verzeichnis anlegen und setup.sh hineinlegen (siehe Installation)
cd /opt/smtp-relay
sudo tar -xzf /pfad/zu/smtp-relay-XXXXXXXX-XXXXXX.tar.gz --strip-components=1
sudo ./setup.sh install        # erkennt .env, startet den Container, fragt nichts
```

Das Entpacken legt `.env`, `docker-compose.yml` und `data/db/`, `data/tls/` an. `install` findet die `.env`, lädt das Image, startet den Container und lässt das Dashboard-Passwort unverändert (es steckt in der Datenbank). `docker-compose.yml` wird dabei sowieso neu geschrieben. Relays und Server-Einstellungen kommen aus der Datenbank. Stammt das Backup von einer Version vor 1.3, stehen in dessen `.env` noch `MAIL_HOSTNAME`, `MYNETWORKS` usw.: Für Einstellungen, die die Datenbank schon hat, werden sie ignoriert, fehlende übernimmt der Dienst; danach entfernt `setup.sh` sie aus `.env`.

In einer bestehenden Installation, deren Daten beschädigt oder verloren sind:

```bash
cd /opt/smtp-relay
sudo ./setup.sh stop
sudo mv data data.alt          # alten Stand aufheben, nicht löschen
sudo tar -xzf /pfad/zu/smtp-relay-XXXXXXXX-XXXXXX.tar.gz --strip-components=1
sudo ./setup.sh start
```

Danach prüfen: `./setup.sh status`, Login im Dashboard, SMTP-Benutzer unter Einstellungen. Auf einem neuen Server mit anderer IP: Relays die neue IP whitelisten lassen, DNS/Firewall/Reverse-Proxy anpassen, bei anderem Hostnamen den Hostnamen im Dashboard unter Einstellungen, Server ändern; erlaubte Netze und vertraute Proxys dort ebenfalls prüfen. Das TLS-Zertifikat aus dem Backup gehört dann zum alten Namen; ein neues entsteht, wenn `data/tls/cert.pem` und `key.pem` gelöscht werden und der Container neu startet (`./setup.sh restart`).

## Updates

```bash
sudo ./setup.sh update
```

Das aktualisiert `setup.sh` selbst (und startet sich damit neu, mit denselben Argumenten), ergänzt fehlende Schlüssel in `.env`, lädt das neue Image und erstellt den Container neu. Mails in der Warteschlange bleiben in `data/spool` erhalten. Kurz vor dem Update ein `./setup.sh backup` zu machen kostet nichts. Der Container ist während des Austauschs einige Sekunden nicht erreichbar.

- Ohne Aktualisierung des Skripts: `./setup.sh update --no-self-update`.
- Die heruntergeladene `setup.sh` wird erst ersetzt, wenn sie ein Bash-Skript dieses Projekts ist, die Syntaxprüfung besteht und vollständig ist. Der Dateimodus bleibt erhalten, die vorherige Version liegt als `.setup.sh.bak` daneben. Ist `setup.sh` oder ihr Verzeichnis nicht beschreibbar, oder schlägt der Download fehl, macht `update` mit der vorhandenen Version weiter (mit Warnung). `self-update` allein bricht in dem Fall mit Fehler ab.
- Eine bestimmte Version festhalten: in `.env` `SMTPLB_IMAGE=ghcr.io/getzorma/smtp-loadbalancer:<Tag>` setzen (Tags: `latest`, der Kurz-Hash des Commits, bei Releases der Git-Tag `v…`).
- Lässt sich das Image nicht laden (Netzwerk, Token), bricht `update` mit Fehler ab. Der laufende Container wird dann nicht angerührt.

**Zurück zur vorherigen Version.** Bevor das neue Image geladen wird, merkt sich `setup.sh` das bisher laufende Image unter dem Tag `<repository>:previous` (z. B. `ghcr.io/getzorma/smtp-loadbalancer:previous`; es bleibt nur das jeweils letzte). Startet der neue Container nicht, oder nach einem erfolgreichen Update, gibt `setup.sh` das bisherige Image (ID, Digest, Version) und den Rückweg aus, etwa:

```bash
docker tag ghcr.io/getzorma/smtp-loadbalancer:previous ghcr.io/getzorma/smtp-loadbalancer:latest && /opt/smtp-relay/setup.sh restart
```

Hat `setup.sh` bei diesem Update die alten Schlüssel aus `.env` entfernt, enthält der ausgegebene Befehl zusätzlich das Zurückkopieren von `.env.bak` (siehe [Umstieg](#umstieg-von-versionen-vor-13)). Verwende deshalb die Ausgabe, nicht dieses Beispiel.

Das ist ein Rückweg für das Image. Die Datenbank wird bei einem Update nicht zurückgesetzt. Der nächste `./setup.sh update` lädt wieder das neueste Image. Soll die alte Version dauerhaft bleiben, `SMTPLB_IMAGE` in `.env` auf das gewünschte Tag setzen.

### Umstieg von Versionen vor 1.3

Bis `setup.sh` 1.2 standen Hostname (`MAIL_HOSTNAME`), erlaubte Netze (`MYNETWORKS`), vertraute Proxys (`TRUSTED_PROXIES`), Mailgröße (`MESSAGE_SIZE_LIMIT`), IP-Protokolle (`INET_PROTOCOLS`) und Admin-Benutzer (`ADMIN_USER`) in `.env`. Seit 1.3 stehen sie in der Datenbank und werden im Dashboard unter Einstellungen, Server geändert, ohne Neustart.

- Es ist nichts von Hand zu tun: `./setup.sh update` startet das neue Image; der Dienst übernimmt beim ersten Start die Werte aus `.env` in die Datenbank. Sobald der Container läuft, entfernt `setup.sh` die Zeilen aus `.env` (samt Kommentar darüber, vorherige Fassung: `.env.bak`) und meldet das mit einer Zeile. `RELAYS` wird ebenfalls entfernt; die Relays stehen schon seit 1.1 in der Datenbank.
- Läuft der Container nach dem Update nicht stabil, oder ist das Image noch älter als 1.3, bleibt `.env` unverändert. `setup.sh` entfernt die Zeilen dann beim nächsten erfolgreichen Start mit einem neuen Image.
- Werte in der alten `.env`, die seit 1.3 nicht mehr erlaubt sind, verhindern den Start nicht. Der Dienst übernimmt, was brauchbar ist: Eine Mailgröße außerhalb von 1 MiB bis 1 GiB setzt er auf die nächste Grenze (`0`, bisher unbegrenzt, auf 1 GiB), aus den Listen der Netze und Proxys lässt er nur die ungültigen Einträge weg. Sonst gilt der Standard. `setup.sh` nennt beide Werte; danach im Dashboard prüfen.
- Werden die alten Schlüssel später wieder in `.env` eingetragen, haben sie keine Wirkung: Die Datenbank hat Vorrang. `setup.sh` meldet abweichende Werte und entfernt die Zeilen beim nächsten Start wieder.
- `SMTPLB_IMAGE`, `SMTPLB_CONTAINER`, `SMTPLB_BRANCH` und `GITHUB_TOKEN` bleiben in `.env`, wenn du sie gesetzt hast. Leere Einträge und solche mit dem Standardwert (bis 1.2 schrieb `setup.sh` sie immer hinein) entfernt `setup.sh` dabei mit.

**Zurück auf eine Version vor 1.3.** Ein altes Image liest die Einstellungen aus `.env`, nicht aus der Datenbank. Die Zeilen müssen also vorher wieder hinein:

```bash
cd /opt/smtp-relay
sudo sh -c "grep -E '^(MAIL_HOSTNAME|MYNETWORKS|RELAYS|TRUSTED_PROXIES|MESSAGE_SIZE_LIMIT|INET_PROTOCOLS|ADMIN_USER)=' .env.bak >> .env"
sudo docker tag ghcr.io/getzorma/smtp-loadbalancer:previous ghcr.io/getzorma/smtp-loadbalancer:latest
sudo ./setup.sh restart
```

- Was du seit dem Umstieg im Dashboard geändert hast, steht nicht in `.env.bak`. Passe die Werte vor dem `restart` in `.env` an.
- Fehlen die Zeilen, startet `setup.sh` das alte Image nicht: Es würde mit Standardwerten laufen und die Mails aller internen Systeme abweisen. Der laufende Container bleibt unverändert, und `setup.sh` nennt den Befehl zum Zurückholen.
- Beim nächsten Umstieg nach vorn gilt wieder, was schon in der Datenbank steht. Änderungen, die du in der Zwischenzeit in `.env` gemacht hast, meldet `setup.sh`; trage sie im Dashboard nach.

## Fehlersuche

Erste Anlaufstellen: `./setup.sh status` und `./setup.sh logs -f`. Das Postfix-Log steht in `data/log/mail.log`.

**Port 25 ist belegt** (`setup.sh` warnt bei `install` und `start`, der Container startet dann nicht oder beendet sich sofort wieder): Auf dem Host läuft meist ein eigener Mailserver.

```bash
sudo ss -ltunp | grep -E ':(25|587|8443|5335)\b'
sudo systemctl disable --now postfix      # bzw. exim4
```

Alternativ mit `./setup.sh reconfigure` andere Ports wählen (oder `SMTP_PORT`, `SUBMISSION_PORT`, `HTTP_PORT`, `DNS_PORT` in `.env` setzen und `./setup.sh restart`). Dann müssen die Clients den anderen Port verwenden. Die Prüfung von `setup.sh` meldet jeden Listener auf dem Port, auch wenn er nur an einer anderen Adresse lauscht. Ohne `ss` auf dem Server prüft sie nur 127.0.0.1 per TCP. Beim Erstellen eines Containers meldet `setup.sh` "Dienst läuft", sobald unter `HTTP_PORT` das Dashboard antwortet. Läuft dort schon eine andere Instanz dieses Dienstes, kann das täuschen: `docker ps` und `./setup.sh logs` prüfen.

**Update oder Start schlägt fehl** ("Container ist abgestürzt", "antwortet nicht stabil"): `setup.sh` zeigt die letzten 40 Logzeilen. Bei `update` steht darunter der Rückweg (siehe [Updates](#updates)). Ein ungültiger Wert in `.env` wird schon vor dem Start abgelehnt und nennt den Schlüssel. Ungültige Startwerte (`MYNETWORKS`, `RELAYS` usw.) führen nur zu einer Warnung (siehe [Einstellungen im Dashboard](#einstellungen-im-dashboard)).

**"Das Image … ist älter als 1.3"**: siehe [Umstieg von Versionen vor 1.3](#umstieg-von-versionen-vor-13), Rückweg.

**Eine Änderung in `.env` wirkt nicht, die Zeile verschwindet beim Neustart:** Hostname, erlaubte Netze, vertraute Proxys, Mailgröße, IP-Protokolle, Admin-Benutzer und Relays stehen seit 1.3 in der Datenbank. Ändere sie im Dashboard unter Einstellungen.

**Ein Gerät kann nicht senden:** Die Ansicht "Abgelehnt" zeigt den Grund; nach der Client-IP suchen. Steht dort nichts, kommt die Verbindung nicht an (Firewall, falscher Port).

**Ein Relay steht auf "nicht erreichbar":**

- In der Übersicht steht die Meldung des letzten Tests (Zeitüberschreitung, Verbindung abgelehnt, falsches Banner).
- Vom Server testen: `nc -vz smtp-relay-01.example.com 25`. Viele Provider und Firewalls blockieren ausgehend Port 25.
- Das Relay muss die IP dieses Servers whitelisten, sonst weist es Mails ab (steht dann in den Zustellungen als Fehler).
- Der Hostname muss vom Server aus auflösbar sein.

**Blacklist-Abfragen schlagen fehl** (Hinweis "keine Antwort von: …" bei den Relays oder im Log "Eigener Resolver antwortet nicht"):

- Der eingebaute Resolver braucht ausgehend UDP und TCP auf Port 53 ins Internet (er fragt Root- und Autoritative Server selbst). Ist das gesperrt, laufen die Abfragen in Zeitüberschreitungen.
- Der Dienst fällt dann auf den System-Resolver des Servers zurück. Spamhaus antwortet darüber oft nicht.
- Test im Container: `docker exec smtp-relay python -c "import dns.resolver as r;x=r.Resolver(configure=False);x.nameservers=['127.0.0.1'];x.port=5335;print(x.resolve('example.com','A')[0])"` (Containername aus `SMTPLB_CONTAINER`, Port aus `DNS_PORT`). Die Ausgabe ist eine IP-Adresse.
- Bei einem Fehler in allen Listen wird eine automatische Sperre nicht aufgehoben.

**Anmeldung auf Port 587 schlägt fehl:**

- STARTTLS ist Pflicht. Ohne TLS gibt es keine Anmeldung.
- Stürzt Dovecot ab, startet der Dienst es neu (Port 25 läuft weiter). Nur wenn Postfix selbst nicht mehr läuft, beendet sich der Container (und Docker startet ihn neu).
- Den Grund zeigt die Ansicht "Abgelehnt" (Falsche Zugangsdaten, Anmeldung erforderlich, TLS erforderlich).
- Benutzername kleingeschrieben, Passwort mindestens 12 Zeichen (Benutzer im Dashboard prüfen).
- Dovecot-Fehler stehen in `./setup.sh logs`.

**Port 25: "Client host rejected" bzw. "Relay access denied":** Die Absender-IP steht nicht unter den erlaubten Netzen. Beim Betrieb hinter NAT oder Docker ist es die Adresse nach der Übersetzung, die zählt. Die richtige Adresse steht im Dashboard unter "Abgelehnt" (Grund "IP nicht freigegeben"). Trage sie unter Einstellungen, Server, "Erlaubte Netze" ein; das wirkt sofort.

**Dashboard nicht erreichbar oder Anmeldung wird gebremst:** `./setup.sh status` prüft die Antwort unter `HTTP_BIND:HTTP_PORT`. Nach 5 Fehlversuchen von derselben IP innerhalb von 10 Minuten wird der Login gesperrt, bis der älteste Fehlversuch 10 Minuten alt ist (Container-Neustart hebt die Sperre auf). Steht im Log "X-Forwarded-For von … das nicht unter den vertrauten Proxys steht", teilen sich alle Benutzer die IP des Proxys: im Dashboard unter Einstellungen, Server, "Vertraute Proxys" korrigieren. Anfragen mit mehr als 64 KiB werden mit HTTP 413 abgelehnt.

Wieder hineinkommen:

- Passwort vergessen: `./setup.sh passwd` (zeigt danach auch den Benutzernamen).
- Benutzername vergessen: `./setup.sh status` oder `docker exec smtp-relay smtplb get admin_user`.
- Durch falsche vertraute Proxys gesperrt (alle Fehlversuche zählen für die Proxy-IP): 10 Minuten warten oder `./setup.sh restart` (hebt die Sperre auf), dann anmelden und die Liste korrigieren. Notfalls das Dashboard ohne Proxy erreichen, z. B. per SSH-Tunnel: `ssh -L 8443:127.0.0.1:8443 server`, dann `http://127.0.0.1:8443/`.

**`setup.sh` meldet "Keine Berechtigung für Docker" oder "Keine Leserechte für .env":** mit `sudo` ausführen. Wurde die Installation mit `sudo` gemacht, gehört `.env` root.

## Grenzen

- Der Loadbalancer ist ein Single Point of Failure. Fällt der Server aus, kommt keine Mail mehr durch. Die Relays selbst sind redundant, der Loadbalancer ist es nicht. Sorge für Überwachung und ein Backup.
- Die Statistik zählt Übergaben an die Relays. Die endgültige Zustellung oder Ablehnung beim Empfängerserver passiert auf den Relays; sichtbar ist sie nur unter "Endzustellung" und nur mit dem Agenten auf dem Relay. "Zugestellt" heißt: das Relay hat die Mail angenommen.
- Blacklist-Prüfung gilt nur für IPv4-Adressen der Relays.
- Postfix merkt sich das Ergebnis der letzten Transport-Abfrage. Gehen viele Mails nacheinander an dieselbe einzelne Empfängeradresse (z. B. ein Massenlauf an ein Postfach), laufen sie alle über dasselbe Relay. Gemischter Verkehr an verschiedene Adressen verteilt sich normal.
- Höchstgröße: Kündigt ein Relay beim EHLO ein Limit an (`SIZE`), übernimmt der Loadbalancer das kleinste Limit aller benutzbaren (nicht gesperrten oder gerade aktiven) Relays als `message_size_limit`, höchstens aber die eingestellte maximale Mailgröße (Dashboard, Einstellungen, Server). Eine zu große Mail wird so schon bei der Einlieferung abgelehnt (`552`), statt später auf einem Teil der Relays zu bouncen. Relays ohne Angabe (oder `SIZE 0`) zählen nicht. Das angekündigte Limit steht in der Übersicht beim Relay und unter Einstellungen.
- Es gibt einen Admin-Account für das Dashboard, keine Rollen.
- Eine einzelne SQLite-Datenbank und eine Postfix-Instanz: gedacht für ein Mailaufkommen innerhalb eines Unternehmens, nicht für Massenversand.

## Entwicklung

Aufbau: `app/smtplb/` (Python-Dienst: Konfiguration, Auswahl der Relays, Postfix-/Dovecot-/Unbound-Steuerung, Blacklist-Prüfung, Web-API), `app/smtplb/static/` (Dashboard), `Dockerfile`, `setup.sh`, `tests/`.

Image lokal bauen:

```bash
docker build -t smtplb:dev .
```

Mit `SMTPLB_IMAGE=smtplb:dev` in `.env` (oder als Umgebungsvariable bei `install`, dann schreibt `setup.sh` es in `.env`) benutzt `setup.sh` dieses lokale Image, ohne es zu laden.

Unit-Tests (Python 3.12, kein Netzwerk, kein Postfix nötig):

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r tests/requirements.txt
python -m pytest tests/unit -q
```

`tests/unit/conftest.py` setzt den Importpfad selbst, `PYTHONPATH=app` schadet aber nicht.

Skript prüfen:

```bash
shellcheck setup.sh && bash -n setup.sh
```

Integrationstest (braucht Docker, `python3` und `curl` auf dem Host; startet vier Test-Relays auf `127.0.0.11` bis `127.0.0.14` und den Container im Host-Netzwerk, prüft Verteilung, Sperren, Ausfall, Statistik, Login auf Port 587, Warteschlange, TLS zu den Relays, SIZE, abgelehnte Adressen, Änderungen der Server-Einstellungen im laufenden Betrieb und nach einem Neustart, Gründe und Zahlen unter "Abgelehnt", Dovecot-Absturz, Neustart nach `docker kill` und Watchdog):

```bash
bash tests/integration/run.sh
```

Umgebungsvariablen für `tests/integration/run.sh`:

| Variable | Standard | Wirkung |
|---|---|---|
| `IMAGE` | `smtplb:dev` | Image, das getestet wird. |
| `SKIP_BUILD` | leer | Auf `1` setzen, um das Image nicht neu zu bauen. |
| `KEEP` | leer | Bei einem Fehler Container und Daten nicht löschen. |
| `SMTP_PORT`, `SUBMISSION_PORT`, `HTTP_PORT`, `DNS_PORT` | `2525`, `2587`, `28443`, `25335` | Ports des Containers unter Test. |
| `CTL_PORT` | `2699` | Steuerport der Test-Relays. |
| `PYTHON` | `python3` | Interpreter für die Test-Relays und die Prüfungen. |

Die Relay-Ports 2601 bis 2604 sind fest. Ist einer der benutzten Ports schon belegt, bricht der Test sofort ab.

CI: `.github/workflows/build.yml` führt bei jedem Push, Pull Request und manuell Unit-Tests, `shellcheck` und den Integrationstest aus. Bei Push auf `main` und bei Tags `v*` baut und veröffentlicht sie danach das Image `ghcr.io/getzorma/smtp-loadbalancer` (nur `linux/amd64`; Tags: `latest` für `main`, Kurz-Hash des Commits, bei Tags der Tag-Name).
