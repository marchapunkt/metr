#!/usr/bin/env bash
# Usage: bash tests/run.sh collector|mcp|package|ui|ha
# Starts throwaway containers via tests/stack.sh (sudo -n docker). Exit 2 = not checked.
set -u
cd "$(dirname "$0")/.."
SUITE="${1:-collector}"
W="$PWD/tests/stack.sh"
export METR_TEST_DB_URL="${METR_TEST_DB_URL:-postgresql://test:test@127.0.0.1:${METR_TEST_DB_PORT:-55432}/test}"
export METR_TEST_MQTT="${METR_TEST_MQTT:-127.0.0.1:${METR_TEST_MQTT_PORT:-51883}}"
export METR_TEST_WRAPPER="$W"

if ! bash "$W" up >/dev/null 2>&1; then echo "NOT CHECKED: '$W up' failed"; exit 2; fi

VENV="${METR_TEST_VENV:-${TMPDIR:-/tmp}/mqtt-statistics-venv-$(id -u)}"
STAMP="$VENV/.req-$(sha256sum requirements.txt | cut -c1-16)"
if [ ! -f "$STAMP" ]; then
  python3 -m venv "$VENV" && "$VENV/bin/pip" install -q -r requirements.txt && touch "$STAMP" \
    || { echo "NOT CHECKED: cannot build Python environment"; exit 2; }
fi

case "$SUITE" in
  collector) exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider tests/test_collector.py tests/test_collector_tree.py tests/test_ingest.py tests/test_cost.py ;;
  package) exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider tests/test_package.py tests/test_image.py tests/test_package_portable.py tests/test_database_server.py tests/test_consistency.py \
    $([ -f deploy/test_migrate_env.py ] && echo deploy/test_migrate_env.py) ;;
  ha)
    # Home Assistant: mock of the WebSocket API, add-on files and schema, the add-on image built from this checkout and started
    # with a simulated supervisor (options.json, ingress proxy, WebSocket mock). Needs only Docker (no sudo with METR_TEST_DOCKER=docker)
    # and runs in CI. A real Home Assistant in a test container (stack.sh ha, onboarding via API) only with METR_TEST_HA_REAL=1;
    # METR_TEST_ADDON=0 skips the image; official linter with METR_TEST_ADDON_LINTER=<app-linter>.
    T="tests/test_ha.py tests/test_ha_addon.py"
    if [ "${METR_TEST_HA_REAL:-0}" = 1 ]; then
      bash "$W" ha >/dev/null || { echo "NOT CHECKED: Home Assistant test container does not start"; exit 2; }
      export METR_TEST_HA_URL="http://127.0.0.1:${METR_TEST_HA_PORT:-58123}"
      export METR_TEST_HA_TOKEN_FILE="${METR_TEST_HA_TOKEN_FILE:-${TMPDIR:-/tmp}/${METR_TEST_PREFIX:-mqttstat-test}-ha-token}"
      "$VENV/bin/python" tests/ha_onboarding.py "$METR_TEST_HA_URL" "$METR_TEST_HA_TOKEN_FILE" || { echo "NOT CHECKED: onboarding failed"; exit 2; }
      T="$T tests/test_ha_real.py"
    fi
    if [ "${METR_TEST_ADDON:-1}" = 1 ]; then   # build the add-on image (app image of the same version as base)
      P="${METR_TEST_PREFIX:-mqttstat-test}"; D="${METR_TEST_DOCKER:-sudo -n docker}"
      AV="$(sed -n 's/^version: *"\{0,1\}\([^"]*\)"\{0,1\} *$/\1/p' homeassistant/metr/config.yaml | head -1)"   # the add-on version is the one in config.yaml
      [ -n "$AV" ] || { echo "ERROR: no version in homeassistant/metr/config.yaml"; exit 1; }
      $D build -q --build-arg VERSION="$AV" -t "$P-app:$AV" . >/dev/null \
        && $D build -q --build-arg METR_IMAGE="$P-app" --build-arg BUILD_VERSION="$AV" --build-arg BUILD_ARCH=amd64 \
             -t "$P-addon:$AV" homeassistant/metr >/dev/null || { echo "ERROR: add-on image not built"; exit 1; }
      export METR_TEST_ADDON_IMAGE="$P-addon:$AV"
    fi
    exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider $T ;;
  mcp) exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider tests/test_mcp.py tests/test_mcp_write.py tests/test_mcp_ingest.py ;;
  ui)
    # Build the UI (npm ci only if node_modules is missing), then API tests and interaction patterns in the browser against the real stack.
    # node_modules as a symlink is never touched (read-only, shared).
    if [ ! -d web/node_modules ]; then (cd web && npm ci --no-audit --no-fund >/dev/null 2>&1) || { echo "NOT CHECKED: npm ci failed"; exit 2; }; fi
    (cd web && npm run build >/dev/null 2>&1) || { echo "ERROR: npm run build failed"; exit 1; }
    export METR_TEST_UI_OUTPUT="${METR_TEST_UI_OUTPUT:-$(mktemp "${TMPDIR:-/tmp}/ui-interaction-patterns-XXXXXX.txt")}"   # a new file per run, never one from an old run
    "$VENV/bin/python" -m pytest -q -p no:cacheprovider -s tests/test_ui.py tests/test_ui_agent.py; rc=$?
    echo "Interaction pattern output: $METR_TEST_UI_OUTPUT"; grep -E "FAILED|passed," "$METR_TEST_UI_OUTPUT" | tail -15
    exit $rc ;;
  *) echo "unknown suite: $SUITE"; exit 2 ;;
esac
