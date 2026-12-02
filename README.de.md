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

## Was du brauchst

- Einen Rechner, der ständig läuft: Linux-PC, Mini-PC oder ein NAS mit Docker. Prozessor x86 (amd64) oder ARM (arm64).
- Docker mit dem Compose-Plugin. Prüfen: `docker compose version` zeigt eine Versionsnummer.
  Fehlt Docker: Anleitung unter https://docs.docker.com/engine/install/ (für Linux), beim NAS über dessen Paketzentrum.
- Etwa 1 GB freien Speicher für den Anfang. Die Daten wachsen mit der Zahl der aufgezeichneten Werte.

## Installieren (ein Befehl)

Öffne ein Terminal auf dem Rechner und gib ein:

```
curl -fsSL https://raw.githubusercontent.com/marchapunkt/metr/main/paket/install.sh | bash
```

Du möchtest das Skript vorher lesen? Lade es herunter, lies es und starte es dann:
`curl -fsSLO https://raw.githubusercontent.com/marchapunkt/metr/main/paket/install.sh`, danach `bash install.sh`.

Das Skript legt den Ordner `~/metr` an, erzeugt zufällige Passwörter, lädt die Programme und startet sie.
Am Ende zeigt es die Adresse, z. B. `http://192.0.2.20:8095` (deine Adresse ist eine andere). Öffne sie im Browser.

Meldet das Skript „Kein Zugriff auf Docker“: Rufe es mit `sudo` auf (`… | sudo bash`) oder nimm deinen Benutzer
in die Gruppe `docker` auf (`sudo usermod -aG docker $USER`, danach ab- und wieder anmelden).

Andere Ports oder ein anderer Ordner: Werte vor `bash` setzen, z. B.
`curl -fsSL …/install.sh | PORT=9000 ZIEL=/srv/metr bash`.

Sprache: Das Skript meldet sich auf Deutsch, wenn `LANG` mit `de` beginnt, sonst auf Englisch. Mit `SPRACHE=de` oder `SPRACHE=en` vor `bash` legst du sie fest.
Die Wahl steht danach als `SPRACHE` in der `.env`.

## Erste Anmeldung

1. Benutzer `admin`, Passwort `admin`.
2. Die Oberfläche verlangt sofort ein eigenes Passwort (mindestens 10 Zeichen). Merke es dir gut.
3. Unter Einstellungen › Broker trägst du deinen MQTT-Broker ein (Adresse, Port, bei Bedarf Benutzer und Passwort).
4. Unter Topics siehst du alles, was am Broker ankommt. Schalte die Werte ein, die du aufzeichnen willst.

Passwort vergessen? Im Installationsordner:
`docker compose exec db psql -U mqtt -d mqtt -c "DELETE FROM benutzer"` und danach `docker compose restart app`.
Dann gilt wieder `admin` / `admin` mit Wechselzwang.

## Werte per HTTP senden (ohne MQTT)

Unter Einstellungen › HTTP-Eingang legst du eine Quelle an. Trage dort die Adresse des Geräts ein, das senden darf.
Das Gerät ruft dann z. B. `http://<rechner>:8098/eingang/<schlüssel>/heizung/vorlauf?wert=42.5` auf.
Port 8098 ist nur für diese Aufrufe offen. Die Oberfläche zeigt die fertigen Befehle zum Kopieren.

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

**Von Hand** (gleiches Ergebnis, ohne den Updater-Dienst):

```
cd ~/metr
docker compose exec -T sicherung python -m app.sicherung jetzt vor-update
docker compose pull
docker compose up -d
```

Die Update-Prüfung fragt höchstens alle 6 Stunden bei GitHub nach der neuesten Version. Sie sendet dabei nur
diese Anfrage. Abschalten: in `.env` `UPDATE_PRUEFEN=aus`, danach `docker compose up -d`.

**Wie der Knopf abgesichert ist.** Ein kleiner Dienst `updater` führt das Update aus. Er braucht dafür Zugriff auf
Docker. Wer Docker steuert, hat volle Rechte am Rechner. Deshalb ist der Dienst eng begrenzt:

- Er hat keinen Port nach außen. Nur die App erreicht ihn, im internen Netz von Docker Compose.
- Er verlangt einen eigenen Schlüssel (`UPDATER_TOKEN` in `.env`). Der Browser kennt diesen Schlüssel nie.
- Er kann genau drei Dinge, immer in dieser Reihenfolge: Datenbank sichern, neue Images holen, die Dienste
  `app`, `collector` und `sicherung` neu starten. Es gibt keinen freien Befehl und keine Eingabe von außen.
- Den Installationsordner sieht er nur lesend. Er ändert keine Einstellung und keine Version.

Das Restrisiko: Wer die Images unter `ghcr.io/marchapunkt/` verändern könnte, käme über ein Update auf deinen Rechner.
Das gilt aber genauso für ein Update von Hand. Willst du den Dienst nicht: in `.env` die Zeilen
`COMPOSE_PROFILES=` und `UPDATER_URL=` leer setzen, dann `docker compose up -d --remove-orphans`.
Updates gehen dann nur noch von Hand.

## Sicherung

Jeden Tag um 03:30 Uhr legt der Dienst `sicherung` eine Sicherung der Datenbank im Ordner `sicherung/` ab.
Er behält die letzten 7 (`SICHERUNG_BEHALTEN`). Vor jedem Update kommt eine weitere dazu (die letzten 3 bleiben).
Abschalten: `SICHERUNG_TAEGLICH=aus` in `.env`. Sofort sichern:
`docker compose exec -T sicherung python -m app.sicherung jetzt hand`.

Sichere zusätzlich die Datei `.env` und den Ordner `geheim/` (mit `sudo`, er gehört dem Programm).
Ohne den Schlüssel in `geheim/` lassen sich gespeicherte Broker-Passwörter nicht mehr lesen.

**Wiederherstellen** (z. B. auf einem neuen Rechner, Ordner mit `.env` und `geheim/` zurückgelegt):

```
cd ~/metr
docker compose up -d db
docker compose exec -T db psql -U mqtt -d postgres -c "DROP DATABASE IF EXISTS mqtt WITH (FORCE)" -c "CREATE DATABASE mqtt"
# Rollen gibt es je Datenbank-Server, sie stehen nicht in der Sicherung: vorher anlegen
docker compose exec -T db psql -U mqtt -d mqtt -c "CREATE ROLE leser NOLOGIN" -c "CREATE ROLE agent_schreiber NOLOGIN"
docker compose exec -T db psql -U mqtt -d mqtt -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "SELECT timescaledb_pre_restore()"
docker compose exec -T db pg_restore -U mqtt -d mqtt --no-owner < sicherung/taeglich-JJJJMMTT-HHMMSS.dump
docker compose exec -T db psql -U mqtt -d mqtt -c "SELECT timescaledb_post_restore()"
docker compose up -d
```

Meldungen von `pg_restore` zu schon vorhandenen Rollen oder zur Erweiterung timescaledb sind harmlos.
Die App setzt die Passwörter der Rollen beim Start aus `.env`.

## Deinstallieren

- Anhalten, Daten behalten: `cd ~/metr && docker compose down`
- Alles entfernen (auch alle aufgezeichneten Werte): `cd ~/metr && docker compose down -v`, danach den
  Ordner löschen (`sudo rm -rf ~/metr`).

## Einstellungen in `.env`

| Name | Bedeutung | Standard |
| --- | --- | --- |
| `PORT` | Port der Oberfläche | 8095 |
| `EINGANG_PORT` | Port nur für den HTTP-Eingang | 8098 |
| `BASIS_URL` | Adresse der Oberfläche in Links (z. B. von Agenten) | `http://<ip>:<PORT>` |
| `ZEITZONE` | Zeitzone aller Anzeigen (auch in der Oberfläche) und der Tagesgrenzen. Gilt ab dem ersten Start. | Europe/Berlin |
| `SPRACHE` | `de` oder `en`: Sprache der Oberfläche als Standard, der Agenten-Fehlermeldungen (MCP) und der Ereignisse. Leer: Die Oberfläche folgt der Sprache des Browsers (Rückfall Englisch). Jeder Browser kann sie in den Einstellungen selbst wählen. | vom Installationsskript gesetzt |
| `LOGIN` | `aus` schaltet die Anmeldung ab. Nur in einem geschützten Netz. | an |
| `MCP_OHNE_TOKEN` | `ja`: MCP immer an und ohne Schlüssel. Nur in einem geschützten Netz. | aus |
| `MCP_HOSTS` | weitere erlaubte Adressen (Host:Port) für MCP ohne Schlüssel | leer |
| `UPDATE_PRUEFEN` | Prüfung auf neue Versionen | an |
| `VERSION` | Image-Version (`latest` oder z. B. `1.2.0`) | latest |
| `SICHERUNG_TAEGLICH`, `SICHERUNG_UHRZEIT`, `SICHERUNG_BEHALTEN` | tägliche Sicherung | an, 03:30, 7 |
| `EINGANG_STANDARD_IPS` | Vorbelegung erlaubter Absender neuer HTTP-Quellen | leer |
| `EINGANG_PROXIES` | Adressen eines eigenen Reverse-Proxys (nur dann zählt X-Forwarded-For) | leer |

Nach einer Änderung: `docker compose up -d`.

Das Farbschema der Oberfläche wählt jeder Browser selbst (Einstellungen › Darstellung). Dort lässt sich ein Schema auch als Standard für alle Browser ohne eigene Wahl setzen. Linienfarben der Diagramme hängen nicht vom Schema ab; je Reihe lässt sich eine Farbe aus einer festen Palette wählen.

## Hilfe und Mitarbeit

Fragen und Fehler: Eröffne ein Issue. Sicherheitslücken: siehe `SECURITY.md` (private Meldung, kein öffentliches Issue).
Mitarbeit ist willkommen: siehe `CONTRIBUTING.md`. Änderungen je Version: `CHANGELOG.md`.

## Lizenz

MIT, siehe `LICENSE`. Lizenzen der verwendeten Software: `THIRD_PARTY_LICENSES.md` (englisch).
