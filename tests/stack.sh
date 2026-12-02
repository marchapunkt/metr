#!/usr/bin/env bash
# Throwaway test stack (local, pinned images only). Usage: stack.sh up|restart|stop|start|down [db|mosquitto|homeassistant]
# stack.sh ha: Home Assistant (official image, fixed tag) with the demo integration on 127.0.0.1:METR_TEST_HA_PORT
# (default 58123), configuration under ${TMPDIR:-/tmp}/<prefix>-ha-konfig; without discovery integrations (no LAN scan).
# Runs with sudo -n docker. Only containers with the prefix mqttstat-test.
# Parallel runs (second worktree): METR_TEST_PREFIX (starts with mqttstat-test), METR_TEST_DB_PORT,
# METR_TEST_MQTT_PORT; run.sh derives METR_TEST_DB_URL and METR_TEST_MQTT from them.
set -eu
P="${METR_TEST_PREFIX:-mqttstat-test}"
case "$P" in mqttstat-test*) ;; *) echo "Prefix must start with mqttstat-test"; exit 2 ;; esac
DBPORT="${METR_TEST_DB_PORT:-55432}"; MQPORT="${METR_TEST_MQTT_PORT:-51883}"
DBIMG="timescale/timescaledb:2.32.1-pg17"; DBID=2f5e6969faa5
MQIMG="eclipse-mosquitto:2.0.23"; MQID=6a332cc7a8db
HAIMG="ghcr.io/home-assistant/home-assistant:2026.11.3"; HAPORT="${METR_TEST_HA_PORT:-58123}"
HADIR="${TMPDIR:-/tmp}/$P-ha-config"
D="${METR_TEST_DOCKER:-sudo -n docker}"   # CI: METR_TEST_DOCKER=docker
CONF=/tmp/$P-mosquitto-$(id -u).conf
check() { [ "${METR_TEST_CHECK_IMAGES:-1}" = 0 ] && return 0; [ "$($D image inspect -f '{{.Id}}' "$1" | cut -c8-19)" = "$2" ] || { echo "Image $1 differs"; exit 2; }; }
case "$1" in
  up)
    check $DBIMG $DBID; check $MQIMG $MQID
    printf 'listener 1883\nallow_anonymous true\n' > $CONF; chmod 644 $CONF
    $D inspect $P-db >/dev/null 2>&1 || $D run -d --name $P-db -p 127.0.0.1:$DBPORT:5432 \
      -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test $DBIMG >/dev/null
    $D inspect $P-mosquitto >/dev/null 2>&1 || $D run -d --name $P-mosquitto -p 127.0.0.1:$MQPORT:1883 \
      -v $CONF:/mosquitto/config/mosquitto.conf:ro $MQIMG >/dev/null
    $D start $P-db $P-mosquitto >/dev/null ;;
  restart|stop|start) $D "$1" "$P-$2" >/dev/null ;;
  ha)
    if ! $D inspect $P-homeassistant >/dev/null 2>&1; then
      mkdir -p "$HADIR"
      printf '%s\n' 'homeassistant:' '  name: METR-Test' '  time_zone: Europe/Berlin' '  unit_system: metric' \
        '  country: DE' '  currency: EUR' 'http:' 'api:' 'websocket_api:' 'config:' 'onboarding:' 'demo:' \
        'logger:' '  default: warning' > "$HADIR/configuration.yaml"
      $D run -d --name $P-homeassistant -p 127.0.0.1:$HAPORT:8123 -e TZ=Europe/Berlin \
        -v "$HADIR":/config $HAIMG >/dev/null
    fi
    $D start $P-homeassistant >/dev/null ;;
  ha-down) $D rm -f $P-homeassistant >/dev/null 2>&1 || true
    [ -d "$HADIR" ] && $D run --rm -v "$HADIR":/k --entrypoint sh $HAIMG -c 'rm -rf /k/* /k/.[!.]*' >/dev/null 2>&1; rmdir "$HADIR" 2>/dev/null || true ;;
  down) $D rm -f $P-db $P-mosquitto >/dev/null 2>&1 || true ;;
  *) echo "unknown"; exit 2 ;;
esac
