"""Home Assistant as a source (broker.type = 'ha'): reads states via the HA WebSocket API, never sends commands.

Flow per connection (own thread, reconnect as in the MQTT collector: 1 s to WAIT_MAX):
  auth (long-lived token, or SUPERVISOR_TOKEN in the add-on) -> registries for areas, devices, entities ->
  get_states (tree only, like retained messages in MQTT) -> subscribe_events state_changed (tree and recording) ->
  subscribe_events *_registry_updated (reload areas). Keepalive: after KEEPALIVE s without traffic an HA ping;
  if the reply is missing for KEEPALIVE s, reconnect (silent failure detected after at most 2 x KEEPALIVE).

Mapping: entity_id sensor.aussen_temp -> topic sensor/aussen_temp (the tree groups by domain; the UI
additionally shows the area). The state is the value; attributes are the fields (like JSON fields in MQTT).
Numbers become numbers, state texts per mapping (default STATES, changeable per source) 1/0, otherwise the
text is not stored and counts as discarded. Metadata: friendly_name -> name, unit_of_measurement -> unit,
area -> room, state_class total/total_increasing -> kind counter.

The token never appears in the log, in the status or in a response (websockets logger at WARNING: its DEBUG output
would contain the login message).
"""
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timezone

from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI
from websockets.sync.client import connect

from .. import secret
from ..i18n import t as T
from . import value as w
from .core import FIELDS_MAX, KEEPALIVE, WAIT_MAX, Source

log = logging.getLogger("collector.ha")
logging.getLogger("websockets").setLevel(logging.WARNING)

SUPERVISOR_URL = "http://supervisor/core"
# State texts -> 1/0 (lowercase). Changeable per source (broker.ha_states); this list applies by default.
STATES = {"on": 1, "off": 0, "open": 1, "closed": 0, "home": 1, "not_home": 0, "locked": 1, "unlocked": 0,
             "detected": 1, "clear": 0, "true": 1, "false": 0}
INVALID = {"unavailable", "unknown", "none", ""}
# Attributes that are metadata and not fields (they are in info and the series metadata)
META_ATTRIBUTE = {"friendly_name", "unit_of_measurement", "icon", "entity_picture", "device_class", "state_class",
                  "supported_features", "attribution", "assumed_state", "editable", "restored", "id"}
REGISTER_EVENTS = ("area_registry_updated", "device_registry_updated", "entity_registry_updated")
COUNTER_CLASSES = {"total", "total_increasing"}
MAX_MESSAGE = 64 * 1024 * 1024   # get_states of a large installation


class LoginError(Exception):
    pass


def ws_url(url: str) -> str:
    """Address of the WebSocket API: http(s)://host[:port][/path] -> ws(s)://…/api/websocket; Supervisor: /core/websocket."""
    u = url.rstrip("/")
    if u == os.environ.get("METR_HA_SUPERVISOR_URL", SUPERVISOR_URL).rstrip("/"):
        return "ws" + u[4:] + "/websocket"
    if u.startswith("https://"):
        return "wss://" + u[8:] + "/api/websocket"
    if u.startswith("http://"):
        return "ws://" + u[7:] + "/api/websocket"
    raise ValueError("Address must start with http:// or https://")


def is_supervisor(url: str) -> bool:
    return url.rstrip("/") == SUPERVISOR_URL


def topic_from(entity_id: str) -> str:
    domain, _, object = entity_id.partition(".")
    return f"{domain}/{object}"


def entity_of(topic: str) -> str:
    """Topic sensor/aussen -> entity_id sensor.aussen (agents may give either)."""
    domain, _, object = topic.partition("/")
    return f"{domain}.{object}"


def read_states(j) -> dict[str, float]:
    """Validate the mapping from the database (jsonb); invalid or empty -> default."""
    if isinstance(j, str):
        try:
            j = json.loads(j)
        except ValueError:
            j = None
    if not isinstance(j, dict) or not j:
        return {k: float(v) for k, v in STATES.items()}
    return {str(k).strip().lower(): float(v) for k, v in j.items() if v in (0, 1) and str(k).strip()}


def state_value(text: str, type: str = "auto", states: dict | None = None):
    """State (text from HA) -> (type, value) or None. type: auto|number|state."""
    states = STATES if states is None else states
    t = str(text).strip()
    low = t.lower()
    if low in INVALID:
        return None
    if low in states:
        return None if type == "number" else ("state", float(states[low]))
    if not w._NUMBER.match(t):
        return None
    x = float(t.replace(",", "."))
    if not math.isfinite(x):
        return None
    if type == "state":
        return ("state", x) if x in (0.0, 1.0) else None
    return ("number", x)


def field_value(value, type: str, states: dict):
    """One attribute (field) -> (type, value) or None."""
    if isinstance(value, str):
        return state_value(value, type, states)
    return w.leaf(value, type)


def attributes_flat(attrs: dict) -> dict:
    """Attributes without metadata attributes, nested with dotted path (like JSON fields)."""
    rest = {k: v for k, v in attrs.items() if k not in META_ATTRIBUTE}
    if not rest:
        return {}
    return w.json_fields(json.dumps(rest, default=str), FIELDS_MAX + 1) or {}


def token_for(row: dict) -> str | None:
    if row.get("password_enc"):
        return secret.decrypt(row["password_enc"])
    if is_supervisor(row["host"]):
        return os.environ.get("SUPERVISOR_TOKEN") or None
    return None


class HaConnection(Source):
    """One Home Assistant instance: WebSocket connection in its own thread."""

    def __init__(self, core, row: dict):
        super().__init__(core, row, row["host"].rstrip("/"))
        self.url = row["host"].rstrip("/")
        self.states = read_states(row.get("states"))
        self._token = token_for(row)          # never log, never output
        self._stop = threading.Event()
        self._ws = None
        self._wait = 1.0
        self.version = ""
        self.areas: dict[str, str] = {}
        self.devices: dict[str, str | None] = {}
        self.entities: dict[str, tuple] = {}
        self._register_new, self._register_time = False, 0.0
        self._t = threading.Thread(target=self._run, daemon=True, name=f"ha-{self.id}")
        self._t.start()

    def stop(self):
        self._stop.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001 (connection is gone anyway)
                pass
        self._t.join(5)

    # --- Connection ---
    def _run(self):
        while not self._stop.is_set():
            if not self._token:
                self._set("disconnected", T("ha_status_token_missing"))
                self._stop.wait(WAIT_MAX)
                continue
            try:
                self._session()
                text = T("broker_disconnected")
            except LoginError:
                text = T("ha_status_login")
                self._wait = WAIT_MAX
            except (OSError, ConnectionClosed, InvalidHandshake, InvalidURI, TimeoutError, ValueError) as e:
                text = T("ha_status_gone", kind=type(e).__name__)
            except Exception as e:  # noqa: BLE001 (a fault must never end the thread)
                log.exception("Home Assistant %s: unexpected error", self.id)
                text = T("ha_status_error", kind=type(e).__name__)
            finally:
                self._ws = None
            if self._stop.is_set():
                break
            self._set("disconnected", text)
            self._stop.wait(self._wait)
            self._wait = min(self._wait * 2, WAIT_MAX)

    @staticmethod
    def _read(ws, timeout):
        return json.loads(ws.recv(timeout=timeout))

    def _session(self):
        with connect(ws_url(self.url), open_timeout=10, close_timeout=2, max_size=MAX_MESSAGE,
                     ping_interval=None) as ws:
            self._ws = ws
            if self._stop.is_set():
                return
            m = self._read(ws, 10)
            if m.get("type") != "auth_required":
                raise ValueError("not a Home Assistant WebSocket API")
            ws.send(json.dumps({"type": "auth", "access_token": self._token}))
            m = self._read(ws, 10)
            if m.get("type") == "auth_invalid":
                raise LoginError()
            if m.get("type") != "auth_ok":
                raise ValueError("unexpected response during login")
            self.version = str(m.get("ha_version", ""))
            self._wait = 1.0
            self._n, self._open = 0, {}
            self._load_register(ws)
            self._send(ws, "states", {"type": "get_states"})
            self._send(ws, "subscription", {"type": "subscribe_events", "event_type": "state_changed"})
            for ev in REGISTER_EVENTS:
                self._send(ws, "subscription", {"type": "subscribe_events", "event_type": ev})
            self._set("connected")
            log.info("Home Assistant %s connected (version %s)", self.id, self.version or "?")
            traffic, ping = time.monotonic(), None
            while not self._stop.is_set():
                try:
                    raw = ws.recv(timeout=1)
                except TimeoutError:
                    raw = None
                now = time.monotonic()
                if raw is not None:
                    traffic, ping = now, None
                    try:
                        m = json.loads(raw)
                    except ValueError:
                        continue
                    for single in (m if isinstance(m, list) else [m]):
                        if isinstance(single, dict):
                            self._process(single)
                if self._register_new and now - self._register_time > 2:
                    self._load_register(ws)
                if ping is None and now - traffic >= KEEPALIVE:
                    self._send(ws, "ping", {"type": "ping"})
                    ping = now
                elif ping is not None and now - ping > KEEPALIVE:
                    raise TimeoutError("ping")

    def _send(self, ws, kind, message):
        self._n += 1
        self._open[self._n] = kind
        ws.send(json.dumps({"id": self._n, **message}))

    def _load_register(self, ws):
        self._register_new, self._register_time = False, time.monotonic()
        self._send(ws, "areas", {"type": "config/area_registry/list"})
        self._send(ws, "devices", {"type": "config/device_registry/list"})
        self._send(ws, "entities", {"type": "config/entity_registry/list"})

    # --- Messages ---
    def _process(self, m: dict):
        type = m.get("type")
        if type == "result":
            kind = self._open.pop(m.get("id"), None)
            if not m.get("success"):
                if kind in ("areas", "devices", "entities"):   # token without admin rights: then without areas
                    log.info("Home Assistant %s: %s not readable (%s)", self.id, kind,
                             (m.get("error") or {}).get("code", "?"))
                return
            erg = m.get("result")
            if kind == "states" and isinstance(erg, list):
                for s in erg:
                    if isinstance(s, dict):
                        self.state(s, live=False)
            elif kind in ("areas", "devices", "entities") and isinstance(erg, list):
                self._register(kind, erg)
        elif type == "pong":
            self._open.pop(m.get("id"), None)
        elif type == "event":
            ev = m.get("event") or {}
            et = ev.get("event_type")
            if et == "state_changed":
                new_value = (ev.get("data") or {}).get("new_state")
                if isinstance(new_value, dict):
                    self.state(new_value, live=True)
            elif et in REGISTER_EVENTS:
                self._register_new = True

    def _register(self, kind, items):
        if kind == "areas":
            self.areas = {a["area_id"]: str(a.get("name") or "") for a in items if isinstance(a, dict) and a.get("area_id")}
        elif kind == "devices":
            self.devices = {d["id"]: d.get("area_id") for d in items if isinstance(d, dict) and d.get("id")}
        else:
            self.entities = {e["entity_id"]: (e.get("area_id"), e.get("device_id"))
                               for e in items if isinstance(e, dict) and e.get("entity_id")}
        # Update the areas of known entities (tree and metadata)
        with self.lock:
            for topic, e in self.tree.items():
                info = e.get("info") or {}
                entity_id = info.get("entity_id")
                if not entity_id:
                    continue
                b = self.area(entity_id)
                if (info.get("area") or "") != b:
                    info = {**info, "area": b} if b else {k: v for k, v in info.items() if k != "area"}
                    e["info"] = info
                    self.updated.add(topic)
                    self._meta(topic, info)

    def area(self, entity_id: str) -> str:
        area, device = self.entities.get(entity_id, (None, None))
        return self.areas.get(area or self.devices.get(device) or "", "")

    def _meta(self, topic: str, info: dict):
        """Metadata suggestion for the series of the state (field '')."""
        name = info.get("name", "")
        entity_id = info.get("entity_id", "")
        meta = {"name": name, "unit": info.get("unit", ""), "description": f"{name} ({entity_id})" if name else entity_id,
                "room": info.get("area", ""), "source": "homeassistant",
                "kind": "counter" if info.get("state_class") in COUNTER_CLASSES else ""}
        tree_key = (self.id, topic, "")
        if self.core.ha.get(tree_key) != meta:
            self.core.ha[tree_key] = meta
            self.core.meta_new = True

    def state(self, s: dict, live: bool):
        entity_id = s.get("entity_id")
        if not isinstance(entity_id, str) or "." not in entity_id:
            return
        topic = topic_from(entity_id)
        state = "" if s.get("state") is None else str(s.get("state"))
        attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
        fields = attributes_flat(attrs)
        info = {"entity_id": entity_id, "name": str(attrs.get("friendly_name") or ""), "area": self.area(entity_id),
                "unit": str(attrs.get("unit_of_measurement") or ""), "device_class": str(attrs.get("device_class") or ""),
                "state_class": str(attrs.get("state_class") or "")}
        info = {k: v for k, v in info.items() if v}
        now = datetime.now(timezone.utc)
        erg = state_value(state, "auto", self.states)
        with self.lock:
            e = self._get_entry(topic, now)
            if e is not None:
                e["value"] = state[:300]
                e["fields"], e["fields_shortened"] = self._shorten_fields(fields) if fields else (None, False)
                # unavailable: keep the previous type (the tree should not briefly show a number as text)
                e["type"] = erg[0] if erg else (e.get("type") or "text") if state.strip().lower() in INVALID else "text"
                e["info"] = info
        self.last = now
        self._meta(topic, info)
        if live:
            z = self.states
            self.core.record(
                self.id, topic,
                lambda field, type: state_value(state, type, z) if not field else (field_value(fields[field], type, z) if field in fields else None),
                now)
