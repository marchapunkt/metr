"""Home Assistant als Quelle (broker.typ = 'ha'): liest Zustände über die WebSocket-API von HA, sendet nie Befehle.

Ablauf je Verbindung (eigener Thread, Neuverbinden wie beim MQTT-Collector: 1 s bis WARTE_MAX):
  auth (langlebiges Token oder im Add-on SUPERVISOR_TOKEN) -> Register für Bereiche, Geräte, Entitäten ->
  get_states (nur Baum, wie retained bei MQTT) -> subscribe_events state_changed (Baum und Aufzeichnung) ->
  subscribe_events *_registry_updated (Bereiche neu laden). Keepalive: nach KEEPALIVE s ohne Verkehr ein HA-ping;
  bleibt die Antwort KEEPALIVE s aus, wird neu verbunden (stiller Ausfall nach höchstens 2 x KEEPALIVE erkannt).

Abbildung: entity_id sensor.aussen_temp -> Topic sensor/aussen_temp (der Baum gruppiert nach Domain; die Oberfläche
zeigt zusätzlich den Bereich). Der Zustand ist der Wert; Attribute sind die Felder (wie JSON-Felder bei MQTT).
Zahlen werden Zahlen, Zustandstexte laut Abbildung (Standard ZUSTAENDE, je Quelle änderbar) 1/0, sonst wird der
Text nicht gespeichert und zählt als verworfen. Metadaten: friendly_name -> Name, unit_of_measurement -> Einheit,
Bereich -> Raum, state_class total/total_increasing -> Art Zähler.

Das Token steht nie im Log, im Status oder in einer Antwort (websockets-Logger auf WARNING: seine DEBUG-Ausgabe
enthielte die Anmeldenachricht).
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

from .. import geheim
from ..texte import t as T
from . import wert as w
from .kern import FELDER_MAX, KEEPALIVE, WARTE_MAX, Quelle

log = logging.getLogger("collector.ha")
logging.getLogger("websockets").setLevel(logging.WARNING)

SUPERVISOR_URL = "http://supervisor/core"
# Zustandstexte -> 1/0 (Kleinschreibung). Je Quelle änderbar (broker.ha_zustaende); diese Liste gilt ohne Angabe.
ZUSTAENDE = {"on": 1, "off": 0, "open": 1, "closed": 0, "home": 1, "not_home": 0, "locked": 1, "unlocked": 0,
             "detected": 1, "clear": 0, "true": 1, "false": 0}
UNGUELTIG = {"unavailable", "unknown", "none", ""}
# Attribute, die Metadaten sind und keine Felder (sie stehen in info bzw. den Metadaten der Reihe)
META_ATTRIBUTE = {"friendly_name", "unit_of_measurement", "icon", "entity_picture", "device_class", "state_class",
                  "supported_features", "attribution", "assumed_state", "editable", "restored", "id"}
REGISTER_EREIGNISSE = ("area_registry_updated", "device_registry_updated", "entity_registry_updated")
ZAEHLER_KLASSEN = {"total", "total_increasing"}
MAX_NACHRICHT = 64 * 1024 * 1024   # get_states einer großen Installation


class AnmeldungFehler(Exception):
    pass


def ws_url(url: str) -> str:
    """Adresse der WebSocket-API: http(s)://host[:port][/pfad] -> ws(s)://…/api/websocket; Supervisor: /core/websocket."""
    u = url.rstrip("/")
    if u == os.environ.get("METR_HA_SUPERVISOR_URL", SUPERVISOR_URL).rstrip("/"):
        return "ws" + u[4:] + "/websocket"
    if u.startswith("https://"):
        return "wss://" + u[8:] + "/api/websocket"
    if u.startswith("http://"):
        return "ws://" + u[7:] + "/api/websocket"
    raise ValueError("Adresse muss mit http:// oder https:// beginnen")


def ist_supervisor(url: str) -> bool:
    return url.rstrip("/") == SUPERVISOR_URL


def topic_von(entity_id: str) -> str:
    domain, _, objekt = entity_id.partition(".")
    return f"{domain}/{objekt}"


def entity_von(topic: str) -> str:
    """Topic sensor/aussen -> entity_id sensor.aussen (Agenten dürfen beides angeben)."""
    domain, _, objekt = topic.partition("/")
    return f"{domain}.{objekt}"


def zustaende_lesen(j) -> dict[str, float]:
    """Abbildung aus der Datenbank (jsonb) prüfen; ungültig oder leer -> Standard."""
    if isinstance(j, str):
        try:
            j = json.loads(j)
        except ValueError:
            j = None
    if not isinstance(j, dict) or not j:
        return {k: float(v) for k, v in ZUSTAENDE.items()}
    return {str(k).strip().lower(): float(v) for k, v in j.items() if v in (0, 1) and str(k).strip()}


def zustand_wert(text: str, typ: str = "auto", zustaende: dict | None = None):
    """Zustand (Text aus HA) -> (typ, wert) oder None. typ: auto|zahl|zustand."""
    zustaende = ZUSTAENDE if zustaende is None else zustaende
    t = str(text).strip()
    low = t.lower()
    if low in UNGUELTIG:
        return None
    if low in zustaende:
        return None if typ == "zahl" else ("zustand", float(zustaende[low]))
    if not w._ZAHL.match(t):
        return None
    x = float(t.replace(",", "."))
    if not math.isfinite(x):
        return None
    if typ == "zustand":
        return ("zustand", x) if x in (0.0, 1.0) else None
    return ("zahl", x)


def feld_wert(wert, typ: str, zustaende: dict):
    """Ein Attribut (Feld) -> (typ, wert) oder None."""
    if isinstance(wert, str):
        return zustand_wert(wert, typ, zustaende)
    return w.blatt(wert, typ)


def attribute_flach(attrs: dict) -> dict:
    """Attribute ohne Metadaten-Attribute, verschachtelt mit Punkt-Pfad (wie JSON-Felder)."""
    rest = {k: v for k, v in attrs.items() if k not in META_ATTRIBUTE}
    if not rest:
        return {}
    return w.json_felder(json.dumps(rest, default=str), FELDER_MAX + 1) or {}


def token_fuer(row: dict) -> str | None:
    if row.get("passwort_enc"):
        return geheim.entschluesseln(row["passwort_enc"])
    if ist_supervisor(row["host"]):
        return os.environ.get("SUPERVISOR_TOKEN") or None
    return None


class HaVerbindung(Quelle):
    """Eine Home-Assistant-Instanz: WebSocket-Verbindung in einem eigenen Thread."""

    def __init__(self, kern, row: dict):
        super().__init__(kern, row, row["host"].rstrip("/"))
        self.url = row["host"].rstrip("/")
        self.zustaende = zustaende_lesen(row.get("zustaende"))
        self._token = token_fuer(row)          # nie loggen, nie ausgeben
        self._halt = threading.Event()
        self._ws = None
        self._warte = 1.0
        self.version = ""
        self.bereiche: dict[str, str] = {}
        self.geraete: dict[str, str | None] = {}
        self.entitaeten: dict[str, tuple] = {}
        self._register_neu, self._register_zeit = False, 0.0
        self._t = threading.Thread(target=self._lauf, daemon=True, name=f"ha-{self.id}")
        self._t.start()

    def stop(self):
        self._halt.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001 (Verbindung ist ohnehin weg)
                pass
        self._t.join(5)

    # --- Verbindung ---
    def _lauf(self):
        while not self._halt.is_set():
            if not self._token:
                self._setze("getrennt", T("ha_status_token_fehlt"))
                self._halt.wait(WARTE_MAX)
                continue
            try:
                self._sitzung()
                text = T("broker_getrennt")
            except AnmeldungFehler:
                text = T("ha_status_anmeldung")
                self._warte = WARTE_MAX
            except (OSError, ConnectionClosed, InvalidHandshake, InvalidURI, TimeoutError, ValueError) as e:
                text = T("ha_status_weg", art=type(e).__name__)
            except Exception as e:  # noqa: BLE001 (eine Störung darf den Thread nie beenden)
                log.exception("Home Assistant %s: unerwarteter Fehler", self.id)
                text = T("ha_status_fehler", art=type(e).__name__)
            finally:
                self._ws = None
            if self._halt.is_set():
                break
            self._setze("getrennt", text)
            self._halt.wait(self._warte)
            self._warte = min(self._warte * 2, WARTE_MAX)

    @staticmethod
    def _lesen(ws, timeout):
        return json.loads(ws.recv(timeout=timeout))

    def _sitzung(self):
        with connect(ws_url(self.url), open_timeout=10, close_timeout=2, max_size=MAX_NACHRICHT,
                     ping_interval=None) as ws:
            self._ws = ws
            if self._halt.is_set():
                return
            m = self._lesen(ws, 10)
            if m.get("type") != "auth_required":
                raise ValueError("keine Home-Assistant-WebSocket-API")
            ws.send(json.dumps({"type": "auth", "access_token": self._token}))
            m = self._lesen(ws, 10)
            if m.get("type") == "auth_invalid":
                raise AnmeldungFehler()
            if m.get("type") != "auth_ok":
                raise ValueError("unerwartete Antwort bei der Anmeldung")
            self.version = str(m.get("ha_version", ""))
            self._warte = 1.0
            self._n, self._offen = 0, {}
            self._register_laden(ws)
            self._senden(ws, "zustaende", {"type": "get_states"})
            self._senden(ws, "abo", {"type": "subscribe_events", "event_type": "state_changed"})
            for ev in REGISTER_EREIGNISSE:
                self._senden(ws, "abo", {"type": "subscribe_events", "event_type": ev})
            self._setze("verbunden")
            log.info("Home Assistant %s verbunden (Version %s)", self.id, self.version or "?")
            verkehr, ping = time.monotonic(), None
            while not self._halt.is_set():
                try:
                    roh = ws.recv(timeout=1)
                except TimeoutError:
                    roh = None
                jetzt = time.monotonic()
                if roh is not None:
                    verkehr, ping = jetzt, None
                    try:
                        m = json.loads(roh)
                    except ValueError:
                        continue
                    for einzel in (m if isinstance(m, list) else [m]):
                        if isinstance(einzel, dict):
                            self._verarbeiten(einzel)
                if self._register_neu and jetzt - self._register_zeit > 2:
                    self._register_laden(ws)
                if ping is None and jetzt - verkehr >= KEEPALIVE:
                    self._senden(ws, "ping", {"type": "ping"})
                    ping = jetzt
                elif ping is not None and jetzt - ping > KEEPALIVE:
                    raise TimeoutError("ping")

    def _senden(self, ws, art, nachricht):
        self._n += 1
        self._offen[self._n] = art
        ws.send(json.dumps({"id": self._n, **nachricht}))

    def _register_laden(self, ws):
        self._register_neu, self._register_zeit = False, time.monotonic()
        self._senden(ws, "bereiche", {"type": "config/area_registry/list"})
        self._senden(ws, "geraete", {"type": "config/device_registry/list"})
        self._senden(ws, "entitaeten", {"type": "config/entity_registry/list"})

    # --- Nachrichten ---
    def _verarbeiten(self, m: dict):
        typ = m.get("type")
        if typ == "result":
            art = self._offen.pop(m.get("id"), None)
            if not m.get("success"):
                if art in ("bereiche", "geraete", "entitaeten"):   # Token ohne Admin-Rechte: dann ohne Bereiche
                    log.info("Home Assistant %s: %s nicht lesbar (%s)", self.id, art,
                             (m.get("error") or {}).get("code", "?"))
                return
            erg = m.get("result")
            if art == "zustaende" and isinstance(erg, list):
                for s in erg:
                    if isinstance(s, dict):
                        self.zustand(s, live=False)
            elif art in ("bereiche", "geraete", "entitaeten") and isinstance(erg, list):
                self._register(art, erg)
        elif typ == "pong":
            self._offen.pop(m.get("id"), None)
        elif typ == "event":
            ev = m.get("event") or {}
            et = ev.get("event_type")
            if et == "state_changed":
                neu = (ev.get("data") or {}).get("new_state")
                if isinstance(neu, dict):
                    self.zustand(neu, live=True)
            elif et in REGISTER_EREIGNISSE:
                self._register_neu = True

    def _register(self, art, liste):
        if art == "bereiche":
            self.bereiche = {a["area_id"]: str(a.get("name") or "") for a in liste if isinstance(a, dict) and a.get("area_id")}
        elif art == "geraete":
            self.geraete = {d["id"]: d.get("area_id") for d in liste if isinstance(d, dict) and d.get("id")}
        else:
            self.entitaeten = {e["entity_id"]: (e.get("area_id"), e.get("device_id"))
                               for e in liste if isinstance(e, dict) and e.get("entity_id")}
        # Bereiche der bekannten Entitäten nachziehen (Baum und Metadaten)
        with self.lock:
            for topic, e in self.baum.items():
                info = e.get("info") or {}
                eid = info.get("entity_id")
                if not eid:
                    continue
                b = self.bereich(eid)
                if (info.get("bereich") or "") != b:
                    info = {**info, "bereich": b} if b else {k: v for k, v in info.items() if k != "bereich"}
                    e["info"] = info
                    self.geaendert.add(topic)
                    self._meta(topic, info)

    def bereich(self, entity_id: str) -> str:
        area, geraet = self.entitaeten.get(entity_id, (None, None))
        return self.bereiche.get(area or self.geraete.get(geraet) or "", "")

    def _meta(self, topic: str, info: dict):
        """Metadaten-Vorschlag für die Reihe des Zustands (Feld '')."""
        name = info.get("name", "")
        eid = info.get("entity_id", "")
        meta = {"name": name, "einheit": info.get("einheit", ""), "beschreibung": f"{name} ({eid})" if name else eid,
                "raum": info.get("bereich", ""), "quelle": "homeassistant",
                "art": "zaehler" if info.get("zustandsklasse") in ZAEHLER_KLASSEN else ""}
        schl = (self.id, topic, "")
        if self.kern.ha.get(schl) != meta:
            self.kern.ha[schl] = meta
            self.kern.meta_neu = True

    def zustand(self, s: dict, live: bool):
        eid = s.get("entity_id")
        if not isinstance(eid, str) or "." not in eid:
            return
        topic = topic_von(eid)
        state = "" if s.get("state") is None else str(s.get("state"))
        attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
        felder = attribute_flach(attrs)
        info = {"entity_id": eid, "name": str(attrs.get("friendly_name") or ""), "bereich": self.bereich(eid),
                "einheit": str(attrs.get("unit_of_measurement") or ""), "geraeteklasse": str(attrs.get("device_class") or ""),
                "zustandsklasse": str(attrs.get("state_class") or "")}
        info = {k: v for k, v in info.items() if v}
        jetzt = datetime.now(timezone.utc)
        erg = zustand_wert(state, "auto", self.zustaende)
        with self.lock:
            e = self._eintrag_holen(topic, jetzt)
            if e is not None:
                e["wert"] = state[:300]
                e["felder"], e["felder_gekuerzt"] = self._felder_kuerzen(felder) if felder else (None, False)
                # nicht verfügbar: bisherigen Typ behalten (der Baum soll eine Zahl nicht kurz als Text zeigen)
                e["typ"] = erg[0] if erg else (e.get("typ") or "text") if state.strip().lower() in UNGUELTIG else "text"
                e["info"] = info
        self.zuletzt = jetzt
        self._meta(topic, info)
        if live:
            z = self.zustaende
            self.kern.aufzeichnen(
                self.id, topic,
                lambda feld, typ: zustand_wert(state, typ, z) if not feld else (feld_wert(felder[feld], typ, z) if feld in felder else None),
                jetzt)
