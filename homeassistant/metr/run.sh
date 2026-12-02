#!/bin/bash
# Start inside the Home Assistant add-on: PostgreSQL (Unix socket only, inside the container), collector and app.
# If one of the three ends, the add-on stops with an error; the Supervisor restarts it (watchdog).
# Options from /data/options.json; time zone and language, if not set, come from Home Assistant (/core/api/config).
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

# --- Data in /data ---
mkdir -p /data/postgres /data/secret "$SOCK"
chmod o+x /data   # postgres (uid 70) must enter /data, even if the folder is open to the owner only
chown postgres:postgres /data/postgres "$SOCK"
chmod 700 /data/postgres
if [ ! -s /data/postgres/PG_VERSION ]; then
  log "New database in /data/postgres"
  gosu postgres initdb -D /data/postgres -U mqtt --auth-local=trust --auth-host=reject -E UTF8 --locale=C >/dev/null
fi
if [ ! -s /data/secret/key ]; then
  (cd /srv && "$PY" -m app.secret newValue /data/secret/key)
fi
chown -R 10010:10010 /data/secret
chmod 700 /data/secret
chmod 600 /data/secret/key

# --- Options ---
METR_TIMEZONE="$(opt timezone)"; [ -n "$METR_TIMEZONE" ] || METR_TIMEZONE="$(ha_config time_zone)"; [ -n "$METR_TIMEZONE" ] || METR_TIMEZONE=Europe/Berlin
METR_LANGUAGE="$(opt language)"; if [ -z "$METR_LANGUAGE" ] || [ "$METR_LANGUAGE" = auto ]; then METR_LANGUAGE="$(ha_config language | cut -c1-2)"; fi
case "$METR_LANGUAGE" in de|en) ;; *) METR_LANGUAGE=en ;; esac
MCP="$(opt mcp)"; [ -n "$MCP" ] || MCP=off
METR_BASE_URL="$(opt base_url)"
log "Time zone $METR_TIMEZONE, language $METR_LANGUAGE, MCP $MCP"

# --- PostgreSQL with TimescaleDB: no TCP, only the socket inside the container ---
gosu postgres postgres -D /data/postgres -c listen_addresses='' -c unix_socket_directories="$SOCK" \
  -c shared_preload_libraries=timescaledb -c timescaledb.telemetry_level=off -c max_connections=40 \
  -c timezone="$METR_TIMEZONE" -c log_timezone="$METR_TIMEZONE" &
PG=$!
for _ in $(seq 1 60); do gosu postgres pg_isready -q -h "$SOCK" -U mqtt -d postgres && break; sleep 1; done
gosu postgres pg_isready -q -h "$SOCK" -U mqtt -d postgres || { log "PostgreSQL does not start"; exit 1; }
gosu postgres psql -h "$SOCK" -U mqtt -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='mqtt'" | grep -q 1 \
  || gosu postgres createdb -h "$SOCK" -U mqtt mqtt

# --- Collector and app (user 10010, never root) ---
export METR_DB_URL="postgresql://mqtt@/mqtt?host=$SOCK" METR_SECRET_KEY_FILE=/data/secret/key \
  METR_TIMEZONE="$METR_TIMEZONE" TZ="$METR_TIMEZONE" METR_LANGUAGE="$METR_LANGUAGE" METR_PORT=8095 METR_COLLECTOR_URL=http://127.0.0.1:8096 \
  METR_COLLECTOR_PORT=8096 METR_COLLECTOR_BIND=127.0.0.1 METR_LOGIN=on METR_INGRESS=on METR_HA_SUPERVISOR=on METR_MCP_ENABLED="$MCP" \
  METR_MCP_NO_TOKEN=off METR_UPDATE_CHECK=off METR_BASE_URL="$METR_BASE_URL"
cd /srv
gosu 10010:10010 "$PY" -m app.collector &
COL=$!
gosu 10010:10010 "$PY" -m app.start &
APP=$!
end() {
  kill -TERM "$APP" "$COL" 2>/dev/null || true
  wait "$APP" "$COL" 2>/dev/null || true
  gosu postgres pg_ctl -D /data/postgres stop -m fast >/dev/null 2>&1 || true
}
trap 'log "Stopping"; end; exit 0' TERM INT
set +e
wait -n "$PG" "$COL" "$APP"
log "A service has ended; the add-on stops (the Supervisor restarts it)"
end
exit 1
