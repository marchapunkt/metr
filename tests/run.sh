#!/usr/bin/env bash
# Aufruf: bash tests/run.sh collector|mcp|oberflaeche|paket|ha
# Startet Wegwerf-Container per tests/stack.sh (sudo -n docker). Exit 2 = nicht geprüft.
set -u
cd "$(dirname "$0")/.."
SUITE="${1:-collector}"
W="$PWD/tests/stack.sh"
export TEST_DB_URL="${TEST_DB_URL:-postgresql://test:test@127.0.0.1:${MQTTSTAT_TEST_DB_PORT:-55432}/test}"
export TEST_MQTT="${TEST_MQTT:-127.0.0.1:${MQTTSTAT_TEST_MQTT_PORT:-51883}}"
export TEST_WRAPPER="$W"

if ! bash "$W" up >/dev/null 2>&1; then echo "NICHT GEPRÜFT: '$W up' schlug fehl"; exit 2; fi

VENV="${MQTT_TEST_VENV:-${TMPDIR:-/tmp}/mqtt-statistik-venv-$(id -u)}"
STAMP="$VENV/.req-$(sha256sum requirements.txt | cut -c1-16)"
if [ ! -f "$STAMP" ]; then
  python3 -m venv "$VENV" && "$VENV/bin/pip" install -q -r requirements.txt && touch "$STAMP" \
    || { echo "NICHT GEPRÜFT: Python-Umgebung nicht aufbaubar"; exit 2; }
fi

case "$SUITE" in
  collector) exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider tests/test_collector.py tests/test_collector_baum.py tests/test_eingang.py tests/test_kosten.py ;;
  paket) exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider tests/test_paket.py tests/test_image.py ;;
  ha)
    # Home Assistant: Attrappe der WebSocket-API (immer), echtes HA im Testcontainer (stack.sh ha, Onboarding per API;
    # MQTTSTAT_TEST_HA_ECHT=0 lässt es aus), Add-on (Schema immer; offizieller Linter mit ADDON_LINTER=<app-linter>;
    # Image bauen und mit simuliertem Supervisor starten mit MQTTSTAT_TEST_ADDON=1).
    T="tests/test_ha.py tests/test_ha_addon.py"
    if [ "${MQTTSTAT_TEST_HA_ECHT:-1}" = 1 ]; then
      bash "$W" ha >/dev/null || { echo "NICHT GEPRÜFT: Home-Assistant-Testcontainer startet nicht"; exit 2; }
      export TEST_HA_URL="http://127.0.0.1:${MQTTSTAT_TEST_HA_PORT:-58123}"
      export TEST_HA_TOKEN_DATEI="${TEST_HA_TOKEN_DATEI:-${TMPDIR:-/tmp}/${MQTTSTAT_TEST_PRAEFIX:-mqttstat-test}-ha-token}"
      "$VENV/bin/python" tests/ha_onboarding.py "$TEST_HA_URL" "$TEST_HA_TOKEN_DATEI" || { echo "NICHT GEPRÜFT: Onboarding schlug fehl"; exit 2; }
      T="$T tests/test_ha_echt.py"
    fi
    if [ "${MQTTSTAT_TEST_ADDON:-0}" = 1 ]; then   # Add-on-Image bauen (App-Image gleicher Version als Grundlage)
      P="${MQTTSTAT_TEST_PRAEFIX:-mqttstat-test}"; D="${MQTTSTAT_TEST_DOCKER:-sudo -n docker}"
      $D build -q --build-arg VERSION=0.1.0 -t "$P-app:0.1.0" . >/dev/null \
        && $D build -q --build-arg METR_IMAGE="$P-app" --build-arg BUILD_VERSION=0.1.0 --build-arg BUILD_ARCH=amd64 \
             -t "$P-addon:0.1.0" homeassistant/metr >/dev/null || { echo "FEHLER: Add-on-Image nicht gebaut"; exit 1; }
      export TEST_ADDON_BILD="$P-addon:0.1.0"
    fi
    exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider $T ;;
  mcp) exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider tests/test_mcp.py tests/test_mcp_schreiben.py tests/test_mcp_eingang.py ;;
  oberflaeche)
    # Oberfläche bauen (npm ci nur, wenn node_modules fehlt), dann API-Tests und Bedienmuster im Browser am echten Stack.
    # node_modules als Symlink wird nie angefasst (schreibgeschützt, gemeinsam).
    if [ ! -d web/node_modules ]; then (cd web && npm ci --no-audit --no-fund >/dev/null 2>&1) || { echo "NICHT GEPRÜFT: npm ci schlug fehl"; exit 2; }; fi
    (cd web && npm run build >/dev/null 2>&1) || { echo "FEHLER: npm run build schlug fehl"; exit 1; }
    export OBERFLAECHE_AUSGABE="${OBERFLAECHE_AUSGABE:-$(mktemp "${TMPDIR:-/tmp}/oberflaeche-bedienmuster-XXXXXX.txt")}"   # je Lauf eine neue Datei, nie die eines alten Laufs
    "$VENV/bin/python" -m pytest -q -p no:cacheprovider -s tests/test_oberflaeche.py tests/test_oberflaeche_agent.py; rc=$?
    echo "Bedienmuster-Ausgabe: $OBERFLAECHE_AUSGABE"; grep -E "FEHLGESCHLAGEN|bestanden," "$OBERFLAECHE_AUSGABE" | tail -15
    exit $rc ;;
  *) echo "unbekannte Suite: $SUITE"; exit 2 ;;
esac
