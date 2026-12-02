#!/usr/bin/env bash
# Aufruf: bash tests/run.sh collector|mcp|oberflaeche|paket|ha
# Startet Wegwerf-Container per tests/stack.sh (sudo -n docker). Exit 2 = nicht geprüft.
set -u
cd "$(dirname "$0")/.."
SUITE="${1:-collector}"
W="$PWD/tests/stack.sh"
export METR_TEST_DB_URL="${METR_TEST_DB_URL:-postgresql://test:test@127.0.0.1:${METR_TEST_DB_PORT:-55432}/test}"
export METR_TEST_MQTT="${METR_TEST_MQTT:-127.0.0.1:${METR_TEST_MQTT_PORT:-51883}}"
export METR_TEST_WRAPPER="$W"

if ! bash "$W" up >/dev/null 2>&1; then echo "NICHT GEPRÜFT: '$W up' schlug fehl"; exit 2; fi

VENV="${METR_TEST_VENV:-${TMPDIR:-/tmp}/mqtt-statistik-venv-$(id -u)}"
STAMP="$VENV/.req-$(sha256sum requirements.txt | cut -c1-16)"
if [ ! -f "$STAMP" ]; then
  python3 -m venv "$VENV" && "$VENV/bin/pip" install -q -r requirements.txt && touch "$STAMP" \
    || { echo "NICHT GEPRÜFT: Python-Umgebung nicht aufbaubar"; exit 2; }
fi

case "$SUITE" in
  collector) exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider tests/test_collector.py tests/test_collector_baum.py tests/test_eingang.py tests/test_kosten.py ;;
  paket) exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider tests/test_paket.py tests/test_image.py tests/test_package_portable.py tests/test_database_server.py \
    $([ -f deploy/test_migrate_env.py ] && echo deploy/test_migrate_env.py) ;;
  ha)
    # Home Assistant: Attrappe der WebSocket-API (immer), echtes HA im Testcontainer (stack.sh ha, Onboarding per API;
    # METR_TEST_HA_REAL=0 lässt es aus), Add-on (Schema immer; offizieller Linter mit METR_TEST_ADDON_LINTER=<app-linter>;
    # Image bauen und mit simuliertem Supervisor starten mit METR_TEST_ADDON=1).
    T="tests/test_ha.py tests/test_ha_addon.py"
    if [ "${METR_TEST_HA_REAL:-1}" = 1 ]; then
      bash "$W" ha >/dev/null || { echo "NICHT GEPRÜFT: Home-Assistant-Testcontainer startet nicht"; exit 2; }
      export METR_TEST_HA_URL="http://127.0.0.1:${METR_TEST_HA_PORT:-58123}"
      export METR_TEST_HA_TOKEN_FILE="${METR_TEST_HA_TOKEN_FILE:-${TMPDIR:-/tmp}/${METR_TEST_PREFIX:-mqttstat-test}-ha-token}"
      "$VENV/bin/python" tests/ha_onboarding.py "$METR_TEST_HA_URL" "$METR_TEST_HA_TOKEN_FILE" || { echo "NICHT GEPRÜFT: Onboarding schlug fehl"; exit 2; }
      T="$T tests/test_ha_echt.py"
    fi
    if [ "${METR_TEST_ADDON:-0}" = 1 ]; then   # Add-on-Image bauen (App-Image gleicher Version als Grundlage)
      P="${METR_TEST_PREFIX:-mqttstat-test}"; D="${METR_TEST_DOCKER:-sudo -n docker}"
      $D build -q --build-arg VERSION=0.1.0 -t "$P-app:0.1.0" . >/dev/null \
        && $D build -q --build-arg METR_IMAGE="$P-app" --build-arg BUILD_VERSION=0.1.0 --build-arg BUILD_ARCH=amd64 \
             -t "$P-addon:0.1.0" homeassistant/metr >/dev/null || { echo "FEHLER: Add-on-Image nicht gebaut"; exit 1; }
      export METR_TEST_ADDON_IMAGE="$P-addon:0.1.0"
    fi
    exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider $T ;;
  mcp) exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider tests/test_mcp.py tests/test_mcp_schreiben.py tests/test_mcp_eingang.py ;;
  oberflaeche)
    # Oberfläche bauen (npm ci nur, wenn node_modules fehlt), dann API-Tests und Bedienmuster im Browser am echten Stack.
    # node_modules als Symlink wird nie angefasst (schreibgeschützt, gemeinsam).
    if [ ! -d web/node_modules ]; then (cd web && npm ci --no-audit --no-fund >/dev/null 2>&1) || { echo "NICHT GEPRÜFT: npm ci schlug fehl"; exit 2; }; fi
    (cd web && npm run build >/dev/null 2>&1) || { echo "FEHLER: npm run build schlug fehl"; exit 1; }
    export METR_TEST_UI_OUTPUT="${METR_TEST_UI_OUTPUT:-$(mktemp "${TMPDIR:-/tmp}/oberflaeche-bedienmuster-XXXXXX.txt")}"   # je Lauf eine neue Datei, nie die eines alten Laufs
    "$VENV/bin/python" -m pytest -q -p no:cacheprovider -s tests/test_oberflaeche.py tests/test_oberflaeche_agent.py; rc=$?
    echo "Bedienmuster-Ausgabe: $METR_TEST_UI_OUTPUT"; grep -E "FEHLGESCHLAGEN|bestanden," "$METR_TEST_UI_OUTPUT" | tail -15
    exit $rc ;;
  *) echo "unbekannte Suite: $SUITE"; exit 2 ;;
esac
