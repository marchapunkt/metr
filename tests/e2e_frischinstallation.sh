#!/usr/bin/env bash
# Ende-zu-Ende-Test „Frischinstallation“ auf einem Rechner mit Docker (ohne GitHub, ohne ghcr):
#   1. Images lokal bauen (Version 0.9.0) und in eine Wegwerf-Registry auf 127.0.0.1 legen
#   2. paket/install.sh in einem leeren Ordner (eigener Projektname, eigene Ports)
#   3. tests/e2e_ablauf.py: Login admin/admin, Wechselzwang, Broker (Test-Mosquitto), Topic aufzeichnen, HTTP-Eingang am
#      eigenen Port, MCP mit Schlüssel, Sicherung
#   4. Version 0.9.1 bauen und in die Registry legen; Update per Knopf; App meldet 0.9.1, Daten sind noch da
#   5. alles Eigene entfernen (Projekt, Volumes, Testcontainer, Images, Ordner) – auch bei Fehlern
# Aufruf im Projektordner (oder im exportierten Repo): bash tests/e2e_frischinstallation.sh
# Einstellbar: METR_E2E_PROJECT (metr-e2e), METR_E2E_PORT (18095), METR_E2E_INGEST_PORT (18098), METR_E2E_REGISTRY_PORT (15000),
# METR_TEST_DOCKER ("docker" oder "sudo -n docker"). Fremde Container und Projekte werden nie angefasst (nur Namen mit METR_E2E_PROJECT).
set -euo pipefail
cd "$(dirname "$0")/.."
QUELLE="$PWD"
P="${METR_E2E_PROJECT:-metr-e2e}"; case "$P" in *e2e*) ;; *) echo "METR_E2E_PROJECT muss e2e enthalten"; exit 2;; esac
PORT="${METR_E2E_PORT:-18095}"; EPORT="${METR_E2E_INGEST_PORT:-18098}"; RPORT="${METR_E2E_REGISTRY_PORT:-15000}"
DOCKER="${METR_TEST_DOCKER:-}"
if [ -z "$DOCKER" ]; then if docker info >/dev/null 2>&1; then DOCKER=docker; else DOCKER="sudo -n docker"; fi; fi
D=($DOCKER)
REG="127.0.0.1:$RPORT"
IMG="$REG/$P-app"; UIMG="$REG/$P-updater"
ARBEIT="$(mktemp -d "${TMPDIR:-/tmp}/$P-XXXXXX")"
ZIEL="$ARBEIT/installation"
log() { printf '\n[%s] %s\n' "$(TZ=Europe/Berlin date +%H:%M:%S)" "$*"; }

aufraeumen() {
  log "Aufräumen (nur $P)"
  if [ -f "$ZIEL/docker-compose.yml" ]; then (cd "$ZIEL" && "${D[@]}" compose -p "$P" down -v --remove-orphans >/dev/null 2>&1 || true); fi
  "${D[@]}" rm -f "$P-mosquitto" "$P-registry" >/dev/null 2>&1 || true
  # backups/ kann Dateien anderer Benutzer enthalten: mit dem eigenen Image löschen
  "${D[@]}" run --rm --user 0 --network none --entrypoint rm -v "$ARBEIT:/a" "$IMG:test" -rf /a/installation >/dev/null 2>&1 || true
  "${D[@]}" image rm -f "$IMG:test" "$UIMG:test" "$P-app:0.9.0" "$P-app:0.9.1" "$P-updater:0.9.0" >/dev/null 2>&1 || true
  rm -rf "$ARBEIT"
  log "Reste: $("${D[@]}" ps -a --format '{{.Names}}' | grep -c "^$P" || true) Container, $("${D[@]}" volume ls -q | grep -c "^$P" || true) Volumes"
}
trap aufraeumen EXIT

baue() {   # baue <version>
  "${D[@]}" build -q --target app --build-arg VERSION="$1" -t "$P-app:$1" "$QUELLE" >/dev/null
  "${D[@]}" tag "$P-app:$1" "$IMG:test" && "${D[@]}" push -q "$IMG:test" >/dev/null
}

log "Registry und Test-Mosquitto"
"${D[@]}" run -d --name "$P-registry" -p "127.0.0.1:$RPORT:5000" registry:2 >/dev/null
printf 'listener 1883\nallow_anonymous true\n' > "$ARBEIT/mosquitto.conf"; chmod 644 "$ARBEIT/mosquitto.conf"
"${D[@]}" run -d --name "$P-mosquitto" -v "$ARBEIT/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro" eclipse-mosquitto:2.0.23 >/dev/null

log "Images bauen (0.9.0)"
baue 0.9.0
"${D[@]}" build -q --target updater --build-arg VERSION=0.9.0 -t "$P-updater:0.9.0" "$QUELLE" >/dev/null
"${D[@]}" tag "$P-updater:0.9.0" "$UIMG:test" && "${D[@]}" push -q "$UIMG:test" >/dev/null

log "Installation mit install.sh"
mkdir -p "$ARBEIT/paket"
# Platzhalter getrennt geschrieben, damit export.sh sie hier nicht ersetzt (im Export ist install.sh schon ersetzt: dann ohne Wirkung)
sed "s/__PRODUKT""__/metr-telemetry/g; s/__OWNER""__/beispiel/g; s/__ANZEIGE""__/METR/g" paket/install.sh > "$ARBEIT/paket/install.sh"
cp paket/docker-compose.yml paket/.env.example "$ARBEIT/paket/"
METR_DIR="$ZIEL" METR_PROJECT="$P" METR_PORT="$PORT" METR_INGEST_PORT="$EPORT" METR_VERSION=test METR_IMAGE="$IMG" \
  METR_UPDATER_IMAGE="$UIMG" METR_SOURCE="$ARBEIT/paket" bash "$ARBEIT/paket/install.sh"
"${D[@]}" network connect --alias mosquitto "${P}_default" "$P-mosquitto"
stat -c '%a %U' "$ZIEL/.env" | grep -q '^600 ' || { echo "FEHLER: .env nicht 600"; exit 1; }
ls -ld "$ZIEL/backups" >/dev/null
grep -q "^METR_SECRET_KEY=.\{44\}$" "$ZIEL/.env" || { echo "FEHLER: METR_SECRET_KEY fehlt in .env"; exit 1; }

log "Ablauf 1 (Version 0.9.0)"
python3 -I tests/e2e_ablauf.py --url "http://127.0.0.1:$PORT" --eingang "http://127.0.0.1:$EPORT" --version 0.9.0 \
  --broker mosquitto --mqtt-container "$P-mosquitto" --docker "$DOCKER" --ziel "$ZIEL" --projekt "$P" --teil 1

log "Neue Version 0.9.1 in die Registry, Update per Knopf"
baue 0.9.1
python3 -I tests/e2e_ablauf.py --url "http://127.0.0.1:$PORT" --eingang "http://127.0.0.1:$EPORT" --version 0.9.1 \
  --broker mosquitto --mqtt-container "$P-mosquitto" --docker "$DOCKER" --ziel "$ZIEL" --projekt "$P" --teil 2
log "E2E BESTANDEN"
