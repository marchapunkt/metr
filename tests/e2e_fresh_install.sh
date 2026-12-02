#!/usr/bin/env bash
# End-to-end test "fresh installation" on a machine with Docker (no GitHub, no ghcr):
#   1. Build images locally (version 0.9.0) and put them in a throwaway registry on 127.0.0.1
#   2. package/install.sh in an empty folder (own project name, own ports)
#   3. tests/e2e_flow.py: login admin/admin, forced password change, broker (test Mosquitto), record a topic, HTTP input on
#      its own port, MCP with key, backup
#   4. Build version 0.9.1 and put it in the registry; update via button; app reports 0.9.1, data is still there
#   5. Remove everything created (project, volumes, test containers, images, folder), also on errors
# Run in the project folder (or in the exported repo): bash tests/e2e_fresh_install.sh
# Settings: METR_E2E_PROJECT (metr-e2e), METR_E2E_PORT (18095), METR_E2E_INGEST_PORT (18098), METR_E2E_REGISTRY_PORT (15000),
# METR_TEST_DOCKER ("docker" or "sudo -n docker"). Foreign containers and projects are never touched (only names with METR_E2E_PROJECT).
set -euo pipefail
cd "$(dirname "$0")/.."
SOURCE="$PWD"
P="${METR_E2E_PROJECT:-metr-e2e}"; case "$P" in *e2e*) ;; *) echo "METR_E2E_PROJECT must contain e2e"; exit 2;; esac
PORT="${METR_E2E_PORT:-18095}"; EPORT="${METR_E2E_INGEST_PORT:-18098}"; RPORT="${METR_E2E_REGISTRY_PORT:-15000}"
DOCKER="${METR_TEST_DOCKER:-}"
if [ -z "$DOCKER" ]; then if docker info >/dev/null 2>&1; then DOCKER=docker; else DOCKER="sudo -n docker"; fi; fi
D=($DOCKER)
REG="127.0.0.1:$RPORT"
IMG="$REG/$P-app"; UIMG="$REG/$P-updater"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/$P-XXXXXX")"
TARGET="$WORK/installation"
log() { printf '\n[%s] %s\n' "$(TZ=Europe/Berlin date +%H:%M:%S)" "$*"; }

clean_up() {
  log "Cleaning up (only $P)"
  if [ -f "$TARGET/docker-compose.yml" ]; then (cd "$TARGET" && "${D[@]}" compose -p "$P" down -v --remove-orphans >/dev/null 2>&1 || true); fi
  "${D[@]}" rm -f "$P-mosquitto" "$P-registry" >/dev/null 2>&1 || true
  # backups/ may contain files of other users: delete with our own image
  "${D[@]}" run --rm --user 0 --network none --entrypoint rm -v "$WORK:/a" "$IMG:test" -rf /a/installation >/dev/null 2>&1 || true
  "${D[@]}" image rm -f "$IMG:test" "$UIMG:test" "$P-app:0.9.0" "$P-app:0.9.1" "$P-updater:0.9.0" >/dev/null 2>&1 || true
  rm -rf "$WORK"
  log "Leftovers: $("${D[@]}" ps -a --format '{{.Names}}' | grep -c "^$P" || true) containers, $("${D[@]}" volume ls -q | grep -c "^$P" || true) volumes"
}
trap clean_up EXIT

build() {   # baue <version>
  "${D[@]}" build -q --target app --build-arg VERSION="$1" -t "$P-app:$1" "$SOURCE" >/dev/null
  "${D[@]}" tag "$P-app:$1" "$IMG:test" && "${D[@]}" push -q "$IMG:test" >/dev/null
}

log "Registry and test Mosquitto"
"${D[@]}" run -d --name "$P-registry" -p "127.0.0.1:$RPORT:5000" registry:2 >/dev/null
printf 'listener 1883\nallow_anonymous true\n' > "$WORK/mosquitto.conf"; chmod 644 "$WORK/mosquitto.conf"
"${D[@]}" run -d --name "$P-mosquitto" -v "$WORK/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro" eclipse-mosquitto:2.0.23 >/dev/null

log "Building images (0.9.0)"
build 0.9.0
"${D[@]}" build -q --target updater --build-arg VERSION=0.9.0 -t "$P-updater:0.9.0" "$SOURCE" >/dev/null
"${D[@]}" tag "$P-updater:0.9.0" "$UIMG:test" && "${D[@]}" push -q "$UIMG:test" >/dev/null

log "Installation with install.sh"
mkdir -p "$WORK/package"
# Placeholders written split so export.sh does not replace them here (in the export install.sh is already replaced: then no effect)
sed "s/__PRODUCT""__/metr-telemetry/g; s/__OWNER""__/example/g; s/__DISPLAY""__/METR/g" package/install.sh > "$WORK/package/install.sh"
cp package/docker-compose.yml package/.env.example "$WORK/package/"
METR_DIR="$TARGET" METR_PROJECT="$P" METR_PORT="$PORT" METR_INGEST_PORT="$EPORT" METR_VERSION=test METR_IMAGE="$IMG" \
  METR_UPDATER_IMAGE="$UIMG" METR_SOURCE="$WORK/package" bash "$WORK/package/install.sh"
"${D[@]}" network connect --alias mosquitto "${P}_default" "$P-mosquitto"
stat -c '%a %U' "$TARGET/.env" | grep -q '^600 ' || { echo "ERROR: .env is not 600"; exit 1; }
ls -ld "$TARGET/backups" >/dev/null
grep -q "^METR_SECRET_KEY=.\{44\}$" "$TARGET/.env" || { echo "ERROR: METR_SECRET_KEY missing in .env"; exit 1; }

log "Run 1 (version 0.9.0)"
python3 -I tests/e2e_flow.py --url "http://127.0.0.1:$PORT" --ingest "http://127.0.0.1:$EPORT" --version 0.9.0 \
  --broker mosquitto --mqtt-container "$P-mosquitto" --docker "$DOCKER" --target "$TARGET" --project "$P" --part 1

log "New version 0.9.1 into the registry, update via button"
build 0.9.1
python3 -I tests/e2e_flow.py --url "http://127.0.0.1:$PORT" --ingest "http://127.0.0.1:$EPORT" --version 0.9.1 \
  --broker mosquitto --mqtt-container "$P-mosquitto" --docker "$DOCKER" --target "$TARGET" --project "$P" --part 2
log "E2E PASSED"
