# METR

[English](README.md) · Deutsch

METR (Measurement, Evaluation, Tracking & Recording) zeichnet Werte aus MQTT (z. B. von einer Heizung, einem Smart-Home-Server oder Sensoren) und aus einfachen
HTTP-Aufrufen auf. Es zeigt sie als Diagramme, rechnet Kennzahlen je Stunde und Tag und bietet KI-Agenten auf Wunsch
Werkzeuge über MCP an. Alles läuft auf deinem eigenen Rechner. Deine Messwerte verlassen ihn nie. Die einzige ausgehende Anfrage ist die abschaltbare Prüfung auf neue Versionen (siehe Update).

![Dashboard mit Diagrammen und Kennzahlen](docs/screenshots/dashboard.png)

## Bildschirmfotos

| | |
| --- | --- |
| ![Dashboard](docs/screenshots/dashboard.png)<br>Dashboard mit Diagrammen und Kennzahlen | ![Vergleich](docs/screenshots/comparison.png)<br>Diagramm, das zwei Zeiträume vergleicht |
| ![Topics](docs/screenshots/topics.png)<br>Topics zum Aufzeichnen auswählen | ![Theme-Designer](docs/screenshots/theme-designer.png)<br>Theme-Designer |
| ![Ansicht am Telefon](docs/screenshots/mobile.png)<br>Dasselbe Dashboard am Telefon | |

Die Bilder zeigen Beispieldaten. Sie entstehen mit `web/dev/screenshots.mjs`. Die Oberfläche der Bilder ist englisch.

## Was es aufzeichnet

- **MQTT:** jeden MQTT-Broker (Mosquitto und andere). Du siehst alle Topics, die ankommen, und wählst, welche aufgezeichnet werden.
- **HTTP:** Geräte oder Skripte, die eine Webadresse aufrufen können, senden Werte direkt, ohne MQTT.
- **Home Assistant:** liest Entitäten aus Home Assistant (nur lesend), als Quelle oder als Home-Assistant-Add-on.
- **Agenten:** KI-Agenten können die Daten ansehen und Aufzeichnungen einrichten, über MCP (standardmäßig aus).

## Diagramme und Aussehen

- **Vergleich:** Jedes Diagramm kann einen zweiten Zeitraum (zum Beispiel die Vorwoche) als gestrichelte Linie neben dem aktuellen zeigen. Ein Schalter am Diagramm schaltet ihn ein und aus.
- **Verbrauch und Kosten:** Zähler lassen sich als Verbrauch je Zeitraum und, mit einem Preis, als Kosten zeigen.
- **Aussehen:** Theme (Farben), Stil (Anordnung) und Wirkung (Licht, Tiefe und Charakter: Flach, Ebenen, Material oder Messgerät) wählst du unter Einstellungen > Darstellung. Der Theme-Designer baut eigene Themes.

## Voraussetzungen

- **Docker** mit dem **Compose-Plugin ab Version 2.20** (`docker compose version` zeigt sie). 2.20 ist die älteste
  Version, die `depends_on` mit `required: false` versteht; damit macht `docker-compose.yml` die mitgelieferte
  Datenbank abschaltbar. Das alte `docker-compose` (Version 1) geht nicht.
  - Linux: Docker Engine mit Compose-Plugin (https://docs.docker.com/engine/install/).
  - Windows 10 oder 11 (64 Bit): Docker Desktop mit WSL-2-Backend (ab Docker Desktop 4.22 ist Compose 2.20 dabei).
  - macOS: Docker Desktop (ab 4.22).
  - NAS: nur, wenn das Docker-Paket Compose 2.20 oder neuer enthält.
- **Prozessor:** x86-64 (amd64) oder 64-Bit-ARM (arm64).
- **Arbeitsspeicher:** etwa 0,5 GB im Betrieb (gemessen an der Installation des Autors: Datenbank 390 MB, App 72 MB,
  Collector 29 MB, Sicherung 7 MB). Plane 1 GB freien Speicher ein.
- **Speicherplatz:** etwa 3 GB für die Images (gemessen), dazu deine Daten. Sie wachsen mit der Zahl der Werte;
  Rohwerte bleiben 90 Tage, Stunden- und Tageskennzahlen länger. Richtwert: 5 GB zum Start.
- **Ports am Rechner:** 8095 (Oberfläche) und 8098 (HTTP-Eingang), änderbar (`METR_PORT`, `METR_INGEST_PORT`).
- **Verbindungen nach außen:** zum MQTT-Broker und zu Home Assistant (wenn genutzt), zu `ghcr.io` für Installation und
  Update, zu `api.github.com` für die Update-Prüfung (abschaltbar).
- **Browser:** aktuelles Chrome, Edge, Firefox oder Safari (mindestens Chrome/Edge 111, Firefox 128, Safari 16.4;
  Vorgabe von Tailwind CSS 4).
- **Optional:** MQTT-Broker (z. B. Mosquitto), Home Assistant, ein eigener Datenbankserver statt des mitgelieferten
  (PostgreSQL 15+ mit TimescaleDB 2.20+, Community-Lizenz; siehe „Eigener Datenbankserver“).
- **Update-Knopf:** Der optionale Dienst `updater` bindet den Docker-Socket `/var/run/docker.sock` ein (Docker Desktop
  stellt ihn auch unter Windows und macOS bereit). Wer ihn steuert, hat volle Rechte am Rechner; siehe „Update“.
  Mit Rootless-Docker oder Podman geht der Knopf nicht; dort aktualisierst du von Hand.

## Installieren unter Linux oder macOS (ein Befehl)

Öffne ein Terminal auf dem Rechner und gib ein:

```
curl -fsSL https://raw.githubusercontent.com/marchapunkt/metr/main/package/install.sh | bash
```

Lieber vorher lesen? Herunterladen, lesen, dann starten:
`curl -fsSLO https://raw.githubusercontent.com/marchapunkt/metr/main/package/install.sh`, danach `bash install.sh`.

Das Skript legt den Ordner `~/metr` an, erzeugt Zufallspasswörter und den Schlüssel (alles in `.env`), lädt die
Programme und startet sie. Am Ende zeigt es die Adresse, z. B. `http://192.0.2.20:8095`. Sicherungen landen im Ordner
`backups/`.

Meldet das Skript „Kein Zugriff auf Docker“: mit `sudo` aufrufen (`… | sudo bash`) oder den Benutzer in die Gruppe
`docker` aufnehmen (`sudo usermod -aG docker $USER`, danach ab- und wieder anmelden).

Andere Ports oder ein anderer Ordner: Werte vor `bash` setzen, z. B.
`curl -fsSL …/install.sh | METR_PORT=9000 METR_DIR=/srv/metr bash`. Alle Optionen stehen oben in `install.sh`.

Sprache: Das Skript meldet sich auf Deutsch, wenn `LANG` mit `de` beginnt, sonst auf Englisch. Mit `METR_LANGUAGE=de`
oder `METR_LANGUAGE=en` vor `bash` legst du sie fest. Die Wahl steht danach als `METR_LANGUAGE` in der `.env`.

Eine feste Version statt der neuesten: `METR_VERSION` vor `bash` setzen, z. B.
`curl -fsSL …/install.sh | METR_VERSION=0.1.0 bash`. Die Zahl ist das Release ohne das führende `v`. Das Skript trägt
sie in die `.env` ein, und Compose nutzt sie als Image-Tag für die App und den Update-Dienst (Standard: `latest`).
Die mitgelieferte Datenbank ist getrennt festgelegt und folgt ihr nicht. Bei fester Version holen `docker compose pull`
und der Update-Knopf wieder dieselbe Version; zum Wechseln `METR_VERSION` in der `.env` ändern, dann
`docker compose pull` und `docker compose up -d`. Das Skript und die `docker-compose.yml` kommen immer vom Zweig `main`.

Zweite Installation auf demselben Rechner: eigener Ordner, eigener Projektname und eigene Ports, z. B.
`curl -fsSL …/install.sh | METR_DIR=~/metr-test METR_PROJECT=metr-test METR_PORT=9000 METR_INGEST_PORT=9001 bash`.
Der Projektname (`COMPOSE_PROJECT_NAME` in der `.env`) gibt Containern, Netz und Volumes (Datenbank, Sicherungen)
eigene Namen, die beiden Installationen teilen also keine Daten. Fest auf dem Rechner sind nur die zwei Ports
(`METR_PORT`, `METR_INGEST_PORT`); sie müssen sich unterscheiden. Ohne Skript machst du dasselbe von Hand in der `.env`
des neuen Ordners.

## Installieren unter Windows

Du brauchst Windows 10 oder 11 (64 Bit) und Docker Desktop mit WSL-2-Backend (Standard). Starte Docker Desktop und
warte auf „Engine running“. Öffne dann **PowerShell** (ohne Administratorrechte) und gib ein:

```
Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/marchapunkt/metr/main/package/install.ps1 -OutFile install.ps1
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Das Skript macht dasselbe wie `install.sh`: Ordner `metr` im Benutzerordner, `.env` mit Zufallspasswörtern und
Schlüssel (nur dein Benutzer darf sie lesen), Images laden, starten, Adresse anzeigen. Es läuft mit Windows PowerShell
5.1 und PowerShell 7; seine Meldungen sind englisch. Optionen, z. B.
`powershell -ExecutionPolicy Bypass -File .\install.ps1 -Port 9000 -Dir D:\metr` (Liste oben im Skript).

Unter Windows heißen die Einstellungen `-Version 0.1.0` für eine feste Version und `-Dir`, `-Project`, `-Port`,
`-IngestPort` für eine zweite Installation (siehe oben).

Unterschied zu Linux: Die Sicherungen bleiben im Docker-Volume `backups`. In einen Ordner kopieren:
`docker compose cp backup:/backup .\backups` im Installationsordner. Alle anderen Befehle dieser Anleitung
(`docker compose …`) funktionieren unverändert in PowerShell (im Installationsordner, `cd $HOME\metr`).

## Installieren nur mit Docker Compose (jedes System)

1. Ordner anlegen, `package/docker-compose.yml` und `package/.env.example` aus diesem Repository hineinlegen.
2. `.env.example` nach `.env` kopieren und die fünf Geheimnisse ausfüllen (`METR_SECRET_KEY`, `METR_DB_PASSWORD`,
   `METR_READER_PASSWORD`, `METR_AGENT_PASSWORD`, `METR_UPDATER_TOKEN`). Den Schlüssel liefert
   `docker run --rm ghcr.io/marchapunkt/metr python -m app.secret new-key`; die Passwörter sind beliebige lange
   Zufallsfolgen aus Buchstaben und Ziffern.
3. `docker compose up -d`

## Erste Anmeldung

1. Benutzer `admin`, Passwort `admin`.
2. Die Oberfläche verlangt sofort ein eigenes Passwort (mindestens 10 Zeichen). Merke es dir gut.
3. Unter Einstellungen › Broker trägst du deinen MQTT-Broker ein (Adresse, Port, bei Bedarf Benutzer und Passwort).
4. Unter Topics siehst du alles, was am Broker ankommt. Schalte die Werte ein, die du aufzeichnen willst.

Passwort vergessen? Im Installationsordner:
`docker compose exec db psql -U mqtt -d mqtt -c "DELETE FROM app_user"` und danach `docker compose restart app`.
Dann gilt wieder `admin` / `admin` mit Wechselzwang.

## Werte per HTTP senden (ohne MQTT)

Unter Einstellungen › HTTP-Eingang legst du eine Quelle an. Trage dort die Adresse des Geräts ein, das senden darf.
Das Gerät ruft dann z. B. `http://<rechner>:8098/ingest/<schlüssel>/heating/flow?value=42.5` auf.
Port 8098 ist nur für diese Aufrufe offen. Die Oberfläche zeigt die fertigen Befehle zum Kopieren.

**Docker Desktop (Windows, macOS):** Die App sieht jeden Absender mit der Adresse des Docker-Netz-Gateways (z. B.
`172.18.0.1`), nicht mit der echten Adresse des Geräts (gemessen unter Windows 11 mit Docker Desktop 4.101). Eine Quelle, die nur
`192.0.2.0/24` erlaubt, weist deshalb jeden Aufruf ab. Erlaube stattdessen den privaten Docker-Bereich `172.16.0.0/12`
(die abgewiesene Adresse steht im Protokoll der Quelle). Der Schlüssel in der Adresse bleibt der Schutz. Unter Linux kommt die echte Adresse an.

## Home Assistant

Zwei Wege, beide nur lesend (es wird nie geschaltet):

- **Als Quelle:** Einstellungen › Home Assistant › Home Assistant verbinden. Adresse (z. B.
  `http://homeassistant.local:8123`) und ein langlebiges Zugangstoken eintragen (Home Assistant: Profil › Sicherheit).
  Das Token wird verschlüsselt gespeichert. Entitäten erscheinen im Topic-Baum nach Bereich und Domain; Name, Einheit,
  Bereich und Zähler kommen aus Home Assistant.
- **Als Home-Assistant-Add-on:** Einstellungen › Add-ons › Add-on Store › Repositories,
  `https://github.com/marchapunkt/metr` hinzufügen, METR installieren. Es öffnet sich in der Seitenleiste,
  verbindet sich selbst mit Home Assistant und hat seine Datenbank im Add-on. Details: `homeassistant/metr/DOCS.md`.

## Agenten (MCP)

MCP ist zunächst aus. Unter Einstellungen › System schaltest du es ein. Die Oberfläche zeigt dann einmal einen
Zugangsschlüssel. Der Agent braucht die Adresse `http://<rechner>:8095/mcp` und den Kopf
`Authorization: Bearer <schlüssel>`. Ein neuer Schlüssel macht den alten sofort ungültig.

## Update

**Per Knopf:** Unter Einstellungen › System steht „Neue Version verfügbar“, wenn es eine gibt. Ein Klick auf
„Jetzt aktualisieren“ sichert zuerst die Datenbank und holt dann die neue Version. Die Seite lädt danach neu.

**Von Hand** (gleiches Ergebnis, ohne den Dienst updater; geht in Bash und PowerShell):

```
cd ~/metr
docker compose exec -T backup python -m app.backup now pre-update
docker compose pull
docker compose up -d
```

Die Update-Prüfung fragt höchstens alle 6 Stunden bei GitHub nach der neuesten Version und sendet nur
diese Anfrage. Abschalten: in `.env` `METR_UPDATE_CHECK=off`, danach `docker compose up -d`.

**Wie der Knopf gesichert ist.** Das Update führt ein kleiner Dienst `updater` aus. Er braucht Zugriff auf Docker,
und wer Docker steuert, hat volle Rechte am Rechner. Darum ist der Dienst eng begrenzt:

- Er hat keinen Port nach außen. Nur die App erreicht ihn im internen Compose-Netz.
- Er verlangt einen eigenen Schlüssel (`METR_UPDATER_TOKEN` in `.env`). Der Browser kennt ihn nie.
- Er kann genau drei Dinge in fester Reihenfolge: Datenbank sichern, neue Images laden, die Dienste `app`,
  `collector` und `backup` neu starten. Es gibt keinen freien Befehl und keine Eingabe von außen.
- Er sieht den Installationsordner nur lesend (als `/install`) und ändert keine Einstellung und keine Version.

Restrisiko: Wer die Images unter `ghcr.io/marchapunkt/` verändern könnte, käme über ein Update auf deinen Rechner; das
gilt auch für ein Update von Hand. Ohne den Dienst: `updater` aus `COMPOSE_PROFILES` entfernen und `METR_UPDATER_URL=`
leer setzen, danach `docker compose up -d --remove-orphans`. Updates gehen dann nur von Hand.

## Sicherung

Jeden Tag um 03:30 legt der Dienst `backup` eine Sicherung der Datenbank ab und behält die letzten 7
(`METR_BACKUP_KEEP`). Vor jedem Update kommt eine dazu (die letzten 3 bleiben). Wo sie liegen, bestimmt
`METR_BACKUP_VOLUME` in `.env`: Ordner `backups/` nach `install.sh`, Docker-Volume `backups` nach `install.ps1` oder
mit `.env.example` (herauskopieren mit `docker compose cp backup:/backup ./backups`).
Tägliche Sicherung abschalten: `METR_BACKUP_DAILY=off`. Sofort sichern:
`docker compose exec -T backup python -m app.backup now manual`.

Sichere auch die Datei `.env`. Sie enthält den Schlüssel `METR_SECRET_KEY`; ohne ihn lassen sich gespeicherte
Broker-Passwörter nicht mehr lesen.

**Wiederherstellen** (z. B. auf einem neuen Rechner, `.env` zurückgelegt, Sicherungsdatei im Sicherungsordner oder
-Volume; alle Zeilen gehen in Bash und PowerShell):

```
cd ~/metr
docker compose up -d db backup
docker compose exec -T db psql -U mqtt -d postgres -c "DROP DATABASE IF EXISTS mqtt WITH (FORCE)" -c "CREATE DATABASE mqtt"
# Rollen gibt es je Datenbankserver, sie stehen nicht in der Sicherung: zuerst create
docker compose exec -T db psql -U mqtt -d mqtt -c "CREATE ROLE reader NOLOGIN" -c "CREATE ROLE agent_writer NOLOGIN"
docker compose exec -T db psql -U mqtt -d mqtt -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "SELECT timescaledb_pre_restore()"
# Der Dateiname beginnt mit daily-, pre-update- oder manual-, z. B. daily-JJJJMMTT-HHMMSS.dump
# oder, bei einer selbst mit "now manual" erzeugten Sicherung, manual-JJJJMMTT-HHMMSS.dump
docker compose exec -T backup python -m app.backup restore daily-JJJJMMTT-HHMMSS.dump
docker compose exec -T db psql -U mqtt -d mqtt -c "SELECT timescaledb_post_restore()"
docker compose up -d
```

Meldungen von `pg_restore` über schon vorhandene Rollen oder die Erweiterung timescaledb sind harmlos. Ebenso
`role ... already exists` bei `CREATE ROLE`, wenn du auf demselben Datenbankserver zurückspielst. Die Passwörter
der Rollen setzt die App beim Start aus `.env`.

## Eigener Datenbankserver

Standard ist die mitgelieferte Datenbank (Dienst `db`). Stattdessen kannst du einen eigenen PostgreSQL-Server nutzen.

**Was der Server braucht**

- PostgreSQL 15 oder neuer.
- Die Erweiterung TimescaleDB ab Version 2.20 mit **Community-Lizenz** (`timescaledb.license = 'timescale'`, Standard der
  offiziellen Timescale-Images und -Pakete). METR nutzt Continuous Aggregates, Auffrisch- und Aufbewahrungsregeln
  und `time_bucket` mit Zeitzone. Seine Continuous Aggregates rechnen mit Zeitzonen; das nimmt TimescaleDB erst ab
  Version 2.20 an (getestet mit den offiziellen Images: 2.19 und älter lehnen es ab), und 2.20 gibt es nur für
  PostgreSQL 15 und neuer. Continuous Aggregates und Regeln fehlen in der Apache-2-Ausgabe, die viele verwaltete
  PostgreSQL-Dienste anbieten; dort startet METR nicht und meldet das klar.
- Eine leere Datenbank nur für METR und einen Benutzer, dem sie gehört. Die Erweiterung muss darin vorhanden sein
  oder vom Benutzer angelegt werden dürfen (`CREATE EXTENSION timescaledb`, meist einmal durch einen Administrator;
  `timescaledb` muss in `shared_preload_libraries` stehen).
- Der Benutzer muss Rollen anlegen dürfen (`CREATEROLE`): METR legt `reader` (Lesezugang für Agenten) und
  `agent_writer` (begrenztes Schreiben für Agenten) an und markiert sie mit dem Kommentar `METR`. Gibt es Rollen mit
  diesen Namen schon, die nicht von METR stammen, fasst es sie nicht an und meldet das.

METR legt seine Tabellen nur in dieser einen Datenbank an und ändert sonst nichts am Server.

**Einschalten** in `.env`, danach `docker compose up -d --remove-orphans`:

```
COMPOSE_PROFILES=updater
METR_DB_HOST=db.example.org
METR_DB_PORT=5432
METR_DB_NAME=metr
METR_DB_USER=metr
METR_DB_PASSWORD=<password>
METR_DB_SSLMODE=require
```

Ohne `db` in `COMPOSE_PROFILES` startet die mitgelieferte Datenbank nicht. Das Passwort darf beliebige Zeichen
enthalten. Beim Start prüft die App Verbindung, Versionen, Erweiterung und Rechte. Fehlt etwas, stehen eine klare
Meldung im Protokoll (`docker compose logs app`) und unter Einstellungen › System, und die App versucht es alle 15 Sekunden
erneut, ohne Absturzschleife. Das Passwort erscheint nie im Protokoll.

**Sicherung:** Der Dienst `backup` sichert mit `pg_dump` 17 und dem normalen METR-Benutzer auch deinen
Server (getestet mit einem Benutzer ohne Superuser-Recht), solange er PostgreSQL 17 oder älter ist. Bei einem neueren
Server oder eigener Sicherung des Servers: `METR_BACKUP_DAILY=off`; die Sicherung ist dann deine Aufgabe. Die Sicherung
vor einem Update per Knopf nutzt ebenfalls `pg_dump`.

**Wiederherstellen auf dem eigenen Server.** Eine TimescaleDB-Sicherung zurückzuspielen braucht einen Superuser des
Servers, denn ihm gehört der Katalog der Erweiterung (getestet: als normaler Benutzer gehen Hypertables und Continuous
Aggregates verloren). Ein Administrator macht es so:

1. Leere Datenbank vorbereiten: `CREATE DATABASE metr OWNER metr;`, darin `CREATE EXTENSION timescaledb;` und
   `SELECT timescaledb_pre_restore();`.
2. Die Datei als Superuser laden, z. B. über den Sicherungsdienst von METR (er liest aus dem Sicherungsordner
   oder -Volume):
   `docker compose exec -T -e METR_DB_USER=<superuser> -e METR_DB_PASSWORD=<sein password> backup python -m app.backup restore <file>`
3. `SELECT timescaledb_post_restore();` in der Datenbank, danach die Tabellen mit der Datei `package/restore-owner.sql`
   aus diesem Repository an den METR-Benutzer zurückgeben: `psql -v owner=metr -d metr -f restore-owner.sql`
   (als Superuser).
4. `docker compose up -d`. Meldungen über fehlende Rollen in Schritt 2 sind harmlos; METR setzt seine Rechte beim
   Start neu.

**Vorhandene Daten umziehen** (kein automatischer Umzug): Sicherung mit
`docker compose exec -T backup python -m app.backup now manual`, `.env` wie oben auf deinen Server umstellen,
dann die Datei `manual-….dump` wie beschrieben auf deinem Server zurückspielen. Die Daten der mitgelieferten Datenbank
bleiben im Volume `data`, bis du es entfernst.

## Deinstallieren

- Anhalten, Daten behalten: `cd ~/metr` und `docker compose down`
- Alles entfernen (auch alle Werte und das Sicherungs-Volume): `docker compose down -v`, danach den Ordner löschen
  (Linux: `sudo rm -rf ~/metr`).

## Einstellungen in `.env`

| Name | Bedeutung | Standard |
| --- | --- | --- |
| `COMPOSE_PROFILES` | `db` = mitgelieferte Datenbank, `updater` = Update-Knopf | `db,updater` |
| `METR_PORT` | Port der Oberfläche | 8095 |
| `METR_INGEST_PORT` | Port nur für den HTTP-Eingang | 8098 |
| `METR_BASE_URL` | Adresse der Oberfläche in Links (z. B. von Agenten) | `http://<ip>:<METR_PORT>` |
| `METR_TIMEZONE` | Zeitzone aller Anzeigen (auch in der Oberfläche) und der Tagesgrenzen. Gilt ab dem ersten Start. | Europe/Berlin |
| `METR_LANGUAGE` | `de` oder `en`: Sprache der Oberfläche als Standard, der Agenten-Fehlermeldungen (MCP) und der Ereignisse. Leer: Die Oberfläche folgt der Sprache des Browsers (Rückfall Englisch). Jeder Browser kann sie in den Einstellungen selbst wählen. | vom Installationsskript gesetzt |
| `METR_LOGIN` | `off` schaltet die Anmeldung ab. Nur in einem geschützten Netz. | on |
| `METR_MCP_NO_TOKEN` | `on`: MCP immer an und ohne Schlüssel. Nur in einem geschützten Netz. | off |
| `METR_MCP_HOSTS` | weitere erlaubte Adressen (host:port) für MCP ohne Schlüssel | leer |
| `METR_UPDATE_CHECK` | nach neuen Versionen suchen | on |
| `METR_VERSION` | Image-Version (`latest` oder z. B. `1.2.0`) | latest |
| `METR_BACKUP_DAILY`, `METR_BACKUP_TIME`, `METR_BACKUP_KEEP` | tägliche Sicherung | on, 03:30, 7 |
| `METR_BACKUP_VOLUME` | Ziel der Sicherungen: Name eines Docker-Volumes oder ein Ordner wie `./backups` | `backups` (Volume) |
| `METR_UID`, `METR_GID` | Benutzer und Gruppe des Sicherungsdienstes (für einen Sicherungsordner unter Linux/macOS) | 10010 |
| `METR_INGEST_DEFAULT_IPS` | Vorbelegung der erlaubten Absender neuer HTTP-Quellen | leer |
| `METR_INGEST_PROXIES` | Adressen deines eigenen Reverse-Proxys (nur dann zählt X-Forwarded-For) | leer |
| `METR_INGEST_URL` | Adresse in den Beispielbefehlen des HTTP-Eingangs | aus `METR_BASE_URL` und `METR_INGEST_PORT` |
| `METR_DB_HOST`, `METR_DB_PORT`, `METR_DB_NAME`, `METR_DB_USER`, `METR_DB_SSLMODE` | Datenbankserver (siehe „Eigener Datenbankserver“) | db, 5432, mqtt, mqtt, prefer |
| `METR_DB_PASSWORD`, `METR_READER_PASSWORD`, `METR_AGENT_PASSWORD`, `METR_UPDATER_TOKEN`, `METR_SECRET_KEY` | Geheimnisse, von den Installationsskripten erzeugt | — |
| `METR_IMAGE`, `METR_UPDATER_IMAGE`, `METR_UPDATE_REPO`, `METR_UPDATER_URL`, `METR_INSTALL_DIR` | von den Installationsskripten gesetzt; selten zu ändern | — |

Schalter verstehen `on`/`off` (auch `true`/`false`, `yes`/`no`, `1`/`0`). Nach einer Änderung: `docker compose up -d`.

Das Farbschema der Oberfläche wählt jeder Browser selbst (Einstellungen › Darstellung). Dort lässt sich ein Schema auch als Standard für alle Browser ohne eigene Wahl setzen. Linienfarben der Diagramme hängen nicht vom Schema ab; je Reihe lässt sich eine Farbe aus einer festen Palette wählen.

## Hilfe und Mitarbeit

Fragen und Fehler: Eröffne ein Issue. Sicherheitslücken: siehe `SECURITY.md` (private Meldung, kein öffentliches Issue).
Mitarbeit ist willkommen: siehe `CONTRIBUTING.md`. Änderungen je Version: `CHANGELOG.md`.

## Lizenz

MIT, siehe `LICENSE`. Lizenzen der verwendeten Software: `THIRD_PARTY_LICENSES.md` (englisch).
