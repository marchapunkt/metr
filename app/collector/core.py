"""Collector: listens read-only on the brokers (never sends), keeps the topic tree in RAM,
stores only selected values."""
import json
import logging
import os
import queue
import random
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import paho.mqtt.client as mqtt
import psycopg

from .. import db, secret, metadata
from ..i18n import t as T
from ..timeutil import berlin, berlin_ms
from . import value as w

log = logging.getLogger("collector")
TREE_MAX = 50_000      # topics per broker in RAM
WAIT_MAX = int(os.environ.get("METR_MQTT_RETRY_MAX", "60"))  # reconnect: wait up to 60 s
# Keepalive: after KEEPALIVE s without traffic paho sends a PINGREQ and closes the connection if
# nothing comes from the broker for another KEEPALIVE s (not even a PINGRESP). A silent failure is thus detected after
# at most 2 x KEEPALIVE (+ 1 s tick): 20 s -> about 40 s, below the limit of 60 s.
KEEPALIVE = int(os.environ.get("METR_MQTT_KEEPALIVE", "20"))
# Topic tree in the database (table topic_tree): changed entries every METR_TREE_SAVE_SECONDS s, loaded at start.
TREE_SAVE = float(os.environ.get("METR_TREE_SAVE_SECONDS", "30"))
TREE_AGE_DAYS = 30   # topics that have not arrived for this long are no longer loaded by the collector (and are deleted)
# JSON fields per topic in the tree (nested with dotted path). ems-esp sends well over 40 fields in boiler_data, solar_data and
# thermostat_data. Storage limit per topic: at most FIELDS_MAX fields, FIELD_VALUE_MAX characters per value
# and at most FIELD_CHARS characters together (key plus value, about 32 KB);
# beyond that it is truncated and fields_shortened is set. Recording works for every field regardless.
FIELDS_MAX = int(os.environ.get("METR_TREE_FIELDS_MAX", "500"))
FIELD_VALUE_MAX = 100
FIELD_CHARS = 32_000
# Write failures (a value could not be stored, e.g. the database refuses the INSERT): the status stays "write_error" until
# no write has failed for this many seconds. A successful write in between does not end it (one series may fail while
# others work); the event write_error marks the start, write_recovered the end.
WRITE_ERROR_SECONDS = float(os.environ.get("METR_WRITE_ERROR_SECONDS", "300"))


class Storage(threading.Thread):
    """Writes values in batches; survives database outages (buffer in RAM)."""

    def __init__(self, core=None):
        super().__init__(daemon=True, name="storage")
        self.q: queue.Queue = queue.Queue(maxsize=200_000)
        self.discarded_buffer = 0
        self.core = core

    def put(self, series_id, time, value, delta):
        try:
            self.q.put_nowait((series_id, time, value, delta))
        except queue.Full:
            self.discarded_buffer += 1

    def run(self):
        conn, batch = None, []
        while True:
            try:
                batch.append(self.q.get(timeout=1))
                while len(batch) < 1000:
                    batch.append(self.q.get_nowait())
            except queue.Empty:
                pass
            if not batch:
                continue
            try:
                if conn is None or conn.closed:
                    conn = db.connect()
                with conn.cursor() as c:
                    c.executemany(
                        "INSERT INTO reading (series_id, time, value, delta) VALUES (%s,%s,%s,%s) "
                        "ON CONFLICT DO NOTHING", batch)
                batch = []
            except psycopg.Error as e:
                log.warning("Saving failed, retrying: %s", e.__class__.__name__)
                # The database refuses the values (not just unreachable: that shows as database error and buffer)
                if self.core is not None and not isinstance(e, (psycopg.OperationalError, psycopg.InterfaceError)):
                    self.core.write_failed(e)
                try:
                    if conn:
                        conn.close()
                except psycopg.Error:
                    pass
                conn = None
                time.sleep(2)


class Source:
    """Shared part of a source in the collector: status, topic tree in RAM and its backup in topic_tree.
    Subclasses: Connection (MQTT broker) and ha.HaConnection (Home Assistant)."""

    def __init__(self, core, row: dict, source: str):
        self.core, self.id = core, row["id"]
        self.signature = row["signature"]
        self.status, self.since, self.error = "disconnected", datetime.now(timezone.utc), ""
        self.last = None
        self.tree: dict[str, dict] = {}
        self.updated: set[str] = set()     # topics changed since the last backup
        self.source = source
        self.lock = threading.Lock()
        self.load_tree()

    def _set(self, status, text=""):
        if status != self.status:
            self.status, self.since = status, datetime.now(timezone.utc)
            if status in ("connected", "disconnected"):
                # pass the detection time: on a database outage the event is written later
                self.core.event(status, text, self.id, self.since)
        self.error = text if status != "connected" else ""

    def stop(self):
        pass

    def load_tree(self):
        """Load the saved tree (only entries of the same target host:port) so it is not empty after a restart
        and `erstmals` is preserved. If the table or the database is missing, the tree stays empty."""
        try:
            c = self.core._c()
            c.execute("DELETE FROM topic_tree WHERE broker_id=%s AND time < now() - make_interval(days => %s)",
                      (self.id, TREE_AGE_DAYS))
            rows = c.execute("SELECT topic, first_seen, time, value, type, fields, count, info FROM topic_tree "
                             "WHERE broker_id=%s AND source=%s ORDER BY time DESC LIMIT %s",
                             (self.id, self.source, TREE_MAX)).fetchall()
        except psycopg.Error as e:
            log.warning("Topic tree not loaded: %s", e.__class__.__name__)
            self.core.dbconn = None
            return
        with self.lock:
            for topic, first_seen, time, value, type, fields, count, info in rows:
                self.tree[topic] = {"first_seen": first_seen, "time": time, "value": value, "type": type, "fields": fields,
                                    "count": count, "info": info}
        if rows:
            log.info("Source %s: %d topics loaded from the database", self.id, len(rows))

    def save_tree(self, c) -> int:
        """Writes the entries changed since the last backup; on errors they stay queued."""
        with self.lock:
            if not self.updated:
                return 0
            table_rows = [(self.id, t, self.source, e["first_seen"], e["time"], e["value"], e["type"],
                       json.dumps(e["fields"]) if e["fields"] is not None else None, e["count"],
                       json.dumps(e["info"]) if e.get("info") is not None else None)
                      for t in self.updated if (e := self.tree.get(t))]
            self.updated = set()
        try:
            with c.cursor() as cur:
                cur.executemany(
                    "INSERT INTO topic_tree (broker_id, topic, source, first_seen, time, value, type, fields, count, info) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb) ON CONFLICT (broker_id, topic) DO UPDATE SET "
                    "source=EXCLUDED.source, time=EXCLUDED.time, value=EXCLUDED.value, type=EXCLUDED.type, "
                    "fields=EXCLUDED.fields, count=EXCLUDED.count, info=EXCLUDED.info, "
                    "first_seen=CASE WHEN topic_tree.source=EXCLUDED.source THEN topic_tree.first_seen ELSE EXCLUDED.first_seen END",
                    table_rows)
        except psycopg.Error:
            with self.lock:
                self.updated |= {z[1] for z in table_rows}
            raise
        return len(table_rows)

    def _get_entry(self, topic, now):
        """Entry in the tree (created if there is room); None if the tree is full. Call under self.lock."""
        e = self.tree.get(topic)
        if e is None:
            if len(self.tree) >= TREE_MAX:
                return None
            e = self.tree[topic] = {"count": 0, "first_seen": now}
        self.updated.add(topic)
        e["count"] += 1
        e["time"] = now
        return e

    def tree_entry(self, topic, text, now):
        with self.lock:
            e = self._get_entry(topic, now)
            if e is None:
                return
            e["value"] = text[:300]
            fields = w.json_fields(text, FIELDS_MAX + 1)
            e["fields"], e["fields_shortened"] = self._shorten_fields(fields)
            e["type"] = self._type(text, fields)

    @staticmethod
    def _shorten_fields(fields):
        if fields is None:
            return None, False
        out, character = {}, 0
        for k, v in fields.items():
            s = str(v)[:FIELD_VALUE_MAX]
            character += len(k) + len(s)
            if len(out) >= FIELDS_MAX or character > FIELD_CHARS:
                return out, True
            out[k] = s
        return out, False

    @staticmethod
    def _type(text, fields):
        if fields is not None:
            return "json"
        a = w.scalar(text)
        return a[0] if a else "text"


class Connection(Source):
    """One broker: one paho connection with reconnect (1 s to WAIT_MAX)."""

    def __init__(self, core, row: dict):
        super().__init__(core, row, f"{row['host']}:{row['port']}")
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                        client_id=f"mqtt-statistics-{self.id}-{random.randrange(1 << 24):06x}")
        if row["username"]:
            pw = secret.decrypt(row["password_enc"]) if row["password_enc"] else None
            c.username_pw_set(row["username"], pw)
        c.reconnect_delay_set(min_delay=1, max_delay=WAIT_MAX)
        c.on_connect, c.on_disconnect, c.on_message = self._connect, self._disconnect, self._message
        self.client = c
        c.connect_async(row["host"], row["port"], keepalive=KEEPALIVE)
        c.loop_start()

    def _connect(self, client, userdata, flags, rc, props=None):
        if rc == 0:
            self._set("connected")
            client.subscribe("#", qos=0)   # discovery; only the selection is stored
        elif rc.value in (134, 135):
            self._set("disconnected", T("login_required"))
        else:
            self._set("disconnected", T("broker_rejected", rc=rc))

    def _disconnect(self, client, userdata, flags, rc, props=None):
        self._set("disconnected", self.error or T("broker_disconnected"))

    def _message(self, client, userdata, msg):
        try:
            self.core.message(self, msg.topic, msg.payload, bool(msg.retain))
        except Exception:  # a broken message must never stop the collector
            log.exception("Message not processed: %s", msg.topic)

    def stop(self):
        self.client.loop_stop()
        try:
            self.client.disconnect()
        except Exception:
            pass


class Core:
    def __init__(self):
        self.verb: dict[int, Connection] = {}
        self.selection: dict[int, list[dict]] = {}
        self.series_list: dict[tuple, dict] = {}
        self.last_value: dict[int, float] = {}
        self.suspicion: dict[int, tuple] = {}   # counter: held-back value (time, value) until the next value
        self.discarded = 0
        self.lock = threading.RLock()
        self.storage = Storage(self)
        self.dbconn = None
        self.events: queue.Queue = queue.Queue()
        self.db_error = ""
        self.write_error: dict | None = None   # persistent write failures (see WRITE_ERROR_SECONDS)
        self.write_lock = threading.Lock()
        self.ha: dict[tuple, dict] = {}     # discovery: (broker_id, state_topic, field) -> metadata
        self.meta_new = True                # backfill needed (start, new discovery data)
        self.meta_time = 0.0
        self.tree_time = time.monotonic()

    # --- Database ---
    def _c(self):
        if self.dbconn is None or self.dbconn.closed:
            self.dbconn = db.connect()
        return self.dbconn

    def event(self, kind, text, broker_id, time=None):
        self.events.put((kind, text, broker_id, time or datetime.now(timezone.utc)))

    def write_failed(self, e: BaseException) -> None:
        """A value could not be stored. Not reset by the next successful database action of the loop (that hid the
        failure before): the status stays write_error until no write has failed for WRITE_ERROR_SECONDS."""
        detail = f"{e.__class__.__name__}: {db.clean_error(e)}"[:300]
        with self.write_lock:
            first = self.write_error is None
            if first:
                self.write_error = {"since": datetime.now(timezone.utc), "count": 0}
            self.write_error.update(last=time.monotonic(), count=self.write_error["count"] + 1, error=detail)
        if first:
            log.error("Values cannot be stored, they are discarded: %s", detail)
            self.event("write_error", detail, None)

    def _check_write_error(self) -> None:
        with self.write_lock:
            w_ = self.write_error
            if w_ is None or time.monotonic() - w_["last"] < WRITE_ERROR_SECONDS:
                return
            self.write_error = None
        log.warning("Values are stored again (%d failed writes)", w_["count"])
        self.event("write_recovered", str(w_["count"]), None)

    def _write_events(self):
        while not self.events.empty():
            kind, text, bid, time = self.events.get()
            try:
                db.event(self._c(), kind, text, bid, time)
            except psycopg.Error:
                self.events.put((kind, text, bid, time))
                self.dbconn = None
                return

    def get_series(self, a: dict, topic: str, field: str, type: str):
        tree_key = (a["broker_id"], topic, field)
        r = self.series_list.get(tree_key)
        if r:
            return r
        c = self._c()
        name = f"{topic} · {field}" if field else topic
        row = c.execute(
            "INSERT INTO series (broker_id, selection_id, topic, field, type, kind, name) VALUES (%s,%s,%s,%s,'auto',%s,%s) "
            "ON CONFLICT (broker_id, topic, field) DO UPDATE SET selection_id = COALESCE(series.selection_id, EXCLUDED.selection_id) "
            "RETURNING id, type, kind, max_jump", (a["broker_id"], a["id"], topic, field, a["kind"], name)).fetchone()
        last = c.execute("SELECT value FROM reading WHERE series_id=%s ORDER BY time DESC LIMIT 1", (row[0],)).fetchone()
        r = {"id": row[0], "type": row[1], "kind": row[2], "max_jump": row[3]}
        if r["kind"] != "counter" and (self.ha.get(tree_key) or {}).get("kind") == "counter" and not last:
            # Home Assistant reports state_class total/total_increasing: counter, before the first value is stored.
            # Never against a choice by the user (meta_manual) and only once (meta_auto then contains 'kind').
            if c.execute("UPDATE series SET kind='counter', meta_auto = array_append(meta_auto, 'kind') WHERE id=%s "
                         "AND kind <> 'counter' AND NOT ('kind' = ANY(meta_manual)) AND NOT ('kind' = ANY(meta_auto)) "
                         "RETURNING id", (r["id"],)).fetchone():
                r["kind"] = "counter"
        if last:
            self.last_value[row[0]] = last[0]
        self.series_list[tree_key] = r
        return r

    # --- Messages ---
    def message(self, v: "Verbindung", topic: str, payload: bytes, retain: bool):
        now = datetime.now(timezone.utc)
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            v.tree_entry(topic, "<binary>", now)
            self.discarded += 1
            return
        v.last = now
        v.tree_entry(topic, text, now)
        ha = metadata.ha_read(topic, text) if topic.startswith("homeassistant/") else None
        if ha:
            st, field, meta = ha
            if self.ha.get((v.id, st, field)) != meta:
                self.ha[(v.id, st, field)] = meta
                self.meta_new = True
        if retain:   # old value on subscribe: tree only, never a new data point
            return
        self.record(v.id, topic, lambda field, type: w.evaluate(text, field, type), now)

    def record(self, source_id: int, topic: str, evaluate, now):
        """Stores the value for every matching selection of the source. evaluate(field, type) -> (type, value) or None."""
        seen = set()
        for a in self.selection.get(source_id, ()):
            if not w.matches(a["pattern"], topic):
                continue
            tree_key = (topic, a["field"])
            if tree_key in seen:
                continue
            erg = evaluate(a["field"], a["type"])
            if erg is None:
                self.discarded += 1
                continue
            seen.add(tree_key)
            try:
                with self.lock:
                    r = self.get_series(a, topic, a["field"], a["type"])
                    type, value = erg
                    if r["type"] == "auto":
                        r["type"] = type
                        self._c().execute("UPDATE series SET type=%s WHERE id=%s AND type='auto'", (type, r["id"]))
                    if r["kind"] == "counter":
                        # Plausibility (reset or outlier, largest allowed jump): wert.counter_step
                        z = {"prev": self.last_value.get(r["id"]), "suspicion": self.suspicion.pop(r["id"], None)}
                        write, discarded = w.counter_step(z, now, value, r.get("max_jump"))
                        self.discarded += discarded
                        if z["suspicion"] is not None:
                            self.suspicion[r["id"]] = z["suspicion"]
                        if z["prev"] is not None:
                            self.last_value[r["id"]] = z["prev"]
                    else:
                        write = [(now, value, None)]
                        self.last_value[r["id"]] = value
                for time, wt, delta in write:
                    self.storage.put(r["id"], time, wt, delta)
            except psycopg.Error as e:
                self.dbconn = None
                self.db_error = e.__class__.__name__
                self.discarded += 1
                self.write_failed(e)   # the value is lost: visible in the status until writes work again

    # --- Sync with the database ---
    def reconcile(self):
        c = self._c()
        rows = c.execute("SELECT id, host, port, username, password_enc, active, updated, type, ha_states FROM broker "
                         "WHERE type IN ('mqtt', 'ha')").fetchall()
        current = {}
        for id_, host, port, ben, pw, active, updated, type, states in rows:
            if active:
                current[id_] = {"id": id_, "host": host, "port": port, "username": ben, "password_enc": pw, "type": type,
                                "states": states,
                                "signature": (type, host, port, ben, bytes(pw) if pw else None, updated)}
        for id_ in list(self.verb):
            if id_ not in current or self.verb[id_].signature != current[id_]["signature"]:
                previous = self.verb.pop(id_)
                previous.stop()
                if id_ in current:   # same broker, new target or credentials: back up the previous state first
                    try:
                        previous.save_tree(c)
                    except psycopg.Error:
                        pass
        for id_, row in current.items():
            if id_ not in self.verb:
                try:
                    if row["type"] == "ha":
                        from .ha import HaConnection   # imported here: ha.py builds on Quelle from this module
                        self.verb[id_] = HaConnection(self, row)
                    else:
                        self.verb[id_] = Connection(self, row)
                except secret.KeyMissing as e:
                    log.error("Broker %s: %s", id_, e)
        new_value: dict[int, list[dict]] = {}
        for r in c.execute("SELECT id, broker_id, pattern, field, type, kind FROM selection WHERE active").fetchall():
            new_value.setdefault(r[1], []).append(dict(zip(("id", "broker_id", "pattern", "field", "type", "kind"), r)))
        # Clear the series cache so changed metadata/deletions take effect (kind/type are in the DB)
        with self.lock:
            db_series = {r[0]: r for r in c.execute("SELECT id, type, kind, max_jump FROM series").fetchall()}
            self.series_list = {k: v for k, v in self.series_list.items() if v["id"] in db_series}
            for v in self.series_list.values():
                v["type"], v["kind"], v["max_jump"] = db_series[v["id"]][1:4]
        self.selection = new_value

    def _metadata(self):
        """Pre-fill empty metadata (start, new discovery data, then every 5 s for new series)."""
        if not self.meta_new and time.monotonic() - self.meta_time < 5:
            return
        self.meta_new = False
        self.meta_time = time.monotonic()
        n = metadata.backfill(self._c(), dict(self.ha))
        if n:
            log.info("Metadata pre-filled: %d series", n)

    def _save_tree(self, immediate=False):
        if not immediate and time.monotonic() - self.tree_time < TREE_SAVE:
            return
        self.tree_time = time.monotonic()
        for v in list(self.verb.values()):
            v.save_tree(self._c())

    def loop(self, cadence=2.0):
        self.storage.start()
        try:
            while True:
                self._check_write_error()
                try:
                    self.reconcile()
                    self._write_events()
                    self._metadata()
                    self._save_tree()
                    self.db_error = ""
                except (psycopg.Error, OSError) as e:
                    self.dbconn = None
                    self.db_error = e.__class__.__name__
                    log.warning("Database unreachable: %s", self.db_error)
                time.sleep(cadence)
        finally:   # Shutdown (SIGTERM): back up the last state of the tree
            try:
                self.dbconn = None
                self._save_tree(immediate=True)
            except (psycopg.Error, OSError) as e:
                log.warning("Topic tree not backed up at shutdown: %s", e.__class__.__name__)

    # --- Info ---
    def status(self):
        we = self.write_error
        return {
            "brokers": {str(i): {"status": v.status, "since": berlin(v.since), "hint": v.error,
                                 "last_message": berlin(v.last), "topics": len(v.tree)}
                        for i, v in self.verb.items()},
            "discarded": self.discarded,
            "database": "error" if self.db_error else "write_error" if we else "ok",
            "write_error": None if we is None else {"since": berlin(we["since"]), "count": we["count"], "error": we["error"]},
            "buffer": self.storage.q.qsize(),
        }

    def tree(self, broker_id: int, prefix: str = ""):
        v = self.verb.get(broker_id)
        if v is None:
            return None
        with v.lock:
            items = [(t, dict(e)) for t, e in v.tree.items() if t.startswith(prefix)]
        return [{"topic": t, "value": e["value"], "time": berlin(e["time"]), "first_seen": berlin_ms(e["first_seen"]),
                 "type": e["type"], "fields": e["fields"], "fields_shortened": e.get("fields_shortened", False),
                 "count": e["count"], **({"info": e["info"]} if e.get("info") else {})} for t, e in sorted(items)]


def start_http(core: Core, port: int):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            b = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            from urllib.parse import urlparse, parse_qs
            u = urlparse(self.path)
            if u.path == "/status":
                return self._json(200, core.status())
            if u.path.startswith("/tree/"):
                try:
                    bid = int(u.path.split("/")[2])
                except ValueError:
                    return self._json(400, {"error": T("broker_id_invalid")})
                erg = core.tree(bid, parse_qs(u.query).get("prefix", [""])[0])
                return self._json(404 if erg is None else 200, {"error": T("broker_not_connected")} if erg is None else {"topics": erg})
            self._json(404, {"error": T("error_unknown")})

    # METR_COLLECTOR_BIND: 127.0.0.1 in the add-on (app in the same container); otherwise all addresses (Compose network)
    srv = ThreadingHTTPServer((os.environ.get("METR_COLLECTOR_BIND", "0.0.0.0"), port), H)
    threading.Thread(target=srv.serve_forever, daemon=True, name="http").start()
    return srv
