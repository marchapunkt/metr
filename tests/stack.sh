#!/usr/bin/env bash
# Wegwerf-Teststack (nur lokale, gepinnte Images). Aufruf: stack.sh up|restart|stop|start|down [db|mosquitto|homeassistant]
# stack.sh ha: Home Assistant (offizielles Image, fester Tag) mit Demo-Integration auf 127.0.0.1:MQTTSTAT_TEST_HA_PORT
# (Standard 58123), Konfiguration unter ${TMPDIR:-/tmp}/<Präfix>-ha-konfig; ohne Discovery-Integrationen (kein LAN-Scan).
# Läuft mit sudo -n docker. Nur Container mit Präfix mqttstat-test.
# Parallele Läufe (zweiter Worktree): MQTTSTAT_TEST_PRAEFIX (beginnt mit mqttstat-test), MQTTSTAT_TEST_DB_PORT,
# MQTTSTAT_TEST_MQTT_PORT; run.sh leitet TEST_DB_URL und TEST_MQTT daraus ab.
set -eu
P="${MQTTSTAT_TEST_PRAEFIX:-mqttstat-test}"
case "$P" in mqttstat-test*) ;; *) echo "Präfix muss mit mqttstat-test beginnen"; exit 2 ;; esac
DBPORT="${MQTTSTAT_TEST_DB_PORT:-55432}"; MQPORT="${MQTTSTAT_TEST_MQTT_PORT:-51883}"
DBIMG="timescale/timescaledb:2.32.1-pg17"; DBID=2f5e6969faa5
MQIMG="eclipse-mosquitto:2.0.23"; MQID=6a332cc7a8db
HAIMG="ghcr.io/home-assistant/home-assistant:2026.11.3"; HAPORT="${MQTTSTAT_TEST_HA_PORT:-58123}"
HADIR="${TMPDIR:-/tmp}/$P-ha-konfig"
D="${MQTTSTAT_TEST_DOCKER:-sudo -n docker}"   # CI: MQTTSTAT_TEST_DOCKER=docker
CONF=/tmp/$P-mosquitto-$(id -u).conf
pruefe() { [ "${MQTTSTAT_TEST_BILDER_PRUEFEN:-1}" = 0 ] && return 0; [ "$($D image inspect -f '{{.Id}}' "$1" | cut -c8-19)" = "$2" ] || { echo "Image $1 weicht ab"; exit 2; }; }
case "$1" in
  up)
    pruefe $DBIMG $DBID; pruefe $MQIMG $MQID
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
  *) echo "unbekannt"; exit 2 ;;
esac
