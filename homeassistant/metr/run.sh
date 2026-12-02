#!/bin/bash
# Start im Home-Assistant-Add-on: PostgreSQL (nur Unix-Socket im Container), Collector und App.
# Endet einer der drei, stoppt das Add-on mit Fehler; der Supervisor startet es neu (Watchdog).
# Optionen aus /data/options.json; Zeitzone und Sprache ohne Angabe aus Home Assistant (/core/api/config).
set -euo pipefail
OPT=/data/options.json
PY=/opt/metr/bin/python
SOCK=/run/postgresql
SUPERVISOR="${METR_HA_SUPERVISOR_URL:-http://supervisor/core}"
log() { echo "[$(date +%H:%M:%S)] $*"; }
opt() { "$PY" - "$OPT" "$1" <<'PY' 2>/dev/null || true
import json, sys
try:
    v = json.load(open(sys.argv[1])).get(sys.argv[2], "")
except (OSError, ValueError):
    v = ""
print(("on" if v else "off") if isinstance(v, bool) else ("" if v is None else v))
PY
}
ha_config() { SUPERVISOR="$SUPERVISOR" "$PY" - "$1" <<'PY' 2>/dev/null || true
import json, os, sys, urllib.request
t = os.environ.get("SUPERVISOR_TOKEN", "")
if t:
    r = urllib.request.Request(os.environ["SUPERVISOR"] + "/api/config", headers={"Authorization": "Bearer " + t})
    try:
        print(json.load(urllib.request.urlopen(r, timeout=5)).get(sys.argv[1], "") or "")
    except Exception:
        pass
PY
}

# --- Daten in /data ---
mkdir -p /data/postgres /data/geheim "$SOCK"
chmod o+x /data   # postgres (uid 70) muss in /data hinein, auch wenn der Ordner nur dem Besitzer offen ist
chown postgres:postgres /data/postgres "$SOCK"
chmod 700 /data/postgres
if [ ! -s /data/postgres/PG_VERSION ]; then
  log "Neue Datenbank in /data/postgres"
  gosu postgres initdb -D /data/postgres -U mqtt --auth-local=trust --auth-host=reject -E UTF8 --locale=C >/dev/null
fi
if [ ! -s /data/geheim/schluessel ]; then
  (cd /srv && "$PY" -m app.geheim neu /data/geheim/schluessel)
fi
chown -R 10010:10010 /data/geheim
chmod 700 /data/geheim
chmod 600 /data/geheim/schluessel

# --- Optionen ---
METR_TIMEZONE="$(opt zeitzone)"; [ -n "$METR_TIMEZONE" ] || METR_TIMEZONE="$(ha_config time_zone)"; [ -n "$METR_TIMEZONE" ] || METR_TIMEZONE=Europe/Berlin
METR_LANGUAGE="$(opt sprache)"; if [ -z "$METR_LANGUAGE" ] || [ "$METR_LANGUAGE" = auto ]; then METR_LANGUAGE="$(ha_config language | cut -c1-2)"; fi
case "$METR_LANGUAGE" in de|en) ;; *) METR_LANGUAGE=en ;; esac
MCP="$(opt mcp)"; [ -n "$MCP" ] || MCP=off
METR_BASE_URL="$(opt basis_url)"
log "Zeitzone $METR_TIMEZONE, Sprache $METR_LANGUAGE, MCP $MCP"

# --- PostgreSQL mit TimescaleDB: kein TCP, nur der Socket im Container ---
gosu postgres postgres -D /data/postgres -c listen_addresses='' -c unix_socket_directories="$SOCK" \
  -c shared_preload_libraries=timescaledb -c timescaledb.telemetry_level=off -c max_connections=40 \
  -c timezone="$METR_TIMEZONE" -c log_timezone="$METR_TIMEZONE" &
PG=$!
for _ in $(seq 1 60); do gosu postgres pg_isready -q -h "$SOCK" -U mqtt -d postgres && break; sleep 1; done
gosu postgres pg_isready -q -h "$SOCK" -U mqtt -d postgres || { log "PostgreSQL startet nicht"; exit 1; }
gosu postgres psql -h "$SOCK" -U mqtt -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='mqtt'" | grep -q 1 \
  || gosu postgres createdb -h "$SOCK" -U mqtt mqtt

# --- Collector und App (Benutzer 10010, nie root) ---
export METR_DB_URL="postgresql://mqtt@/mqtt?host=$SOCK" METR_SECRET_KEY_FILE=/data/geheim/schluessel \
  METR_TIMEZONE="$METR_TIMEZONE" TZ="$METR_TIMEZONE" METR_LANGUAGE="$METR_LANGUAGE" METR_PORT=8095 METR_COLLECTOR_URL=http://127.0.0.1:8096 \
  METR_COLLECTOR_PORT=8096 METR_COLLECTOR_BIND=127.0.0.1 METR_LOGIN=on METR_INGRESS=on METR_HA_SUPERVISOR=on METR_MCP_ENABLED="$MCP" \
  METR_MCP_NO_TOKEN=off METR_UPDATE_CHECK=off METR_BASE_URL="$METR_BASE_URL"
cd /srv
gosu 10010:10010 "$PY" -m app.collector &
COL=$!
gosu 10010:10010 "$PY" -m app.start &
APP=$!
ende() {
  kill -TERM "$APP" "$COL" 2>/dev/null || true
  wait "$APP" "$COL" 2>/dev/null || true
  gosu postgres pg_ctl -D /data/postgres stop -m fast >/dev/null 2>&1 || true
}
trap 'log "Beenden"; ende; exit 0' TERM INT
set +e
wait -n "$PG" "$COL" "$APP"
log "Ein Dienst ist beendet; das Add-on stoppt (der Supervisor startet es neu)"
ende
exit 1
