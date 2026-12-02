"""Gegen ein echtes Home Assistant (Testcontainer, offizielles Image 2026.11.3, Demo-Integration; tests/run.sh ha
startet ihn und legt per Onboarding-API ein langlebiges Token an). Prüft: Verbindung, Baum mit Demo-Entitäten,
Bereich aus dem Register (per WebSocket angelegt und zugewiesen), Aufzeichnung (Zahl, Zähler, Zustand), Metadaten,
Zähler-Erkennung, Text verworfen, Wiederverbindung nach Neustart von HA, Token nie im Log oder in einer Antwort."""
import json
import os
import time

import httpx
import pytest
from websockets.sync.client import connect

from conftest import CollectorProzess, sql, stack, warte

URL = os.environ.get("METR_TEST_HA_URL", "")
DATEI = os.environ.get("METR_TEST_HA_TOKEN_FILE", "")
pytestmark = pytest.mark.skipif(not URL or not DATEI or not os.path.exists(DATEI),
                                reason="kein Home-Assistant-Testcontainer (tests/run.sh ha)")


class Geheim(str):
    """Token als str, aber ohne Klartext in pytest-Fehlerberichten (die zeigen die Werte der Fixtures)."""
    def __repr__(self):
        return "<token>"


@pytest.fixture
def token():
    return Geheim(open(DATEI).read().strip())


def setze(token, eid, state, attrs):
    """Zustand über die REST-API von HA setzen (löst state_changed aus wie ein Gerät)."""
    r = httpx.post(f"{URL}/api/states/{eid}", headers={"Authorization": f"Bearer {token}"},
                   json={"state": state, "attributes": attrs}, timeout=10)
    assert r.status_code in (200, 201), r.text


def ws_befehl(token, *befehle):
    with connect(URL.replace("http", "ws", 1) + "/api/websocket", open_timeout=10) as ws:
        ws.recv(timeout=10)
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        assert json.loads(ws.recv(timeout=10))["type"] == "auth_ok"
        aus = []
        for i, b in enumerate(befehle, 1):
            ws.send(json.dumps({"id": i, **b}))
            while True:
                m = json.loads(ws.recv(timeout=15))
                if m.get("id") == i and m.get("type") == "result":
                    aus.append(m)
                    break
        return aus


@pytest.fixture
def sammler(frisch, tmp_path, schluessel, monkeypatch):
    monkeypatch.setenv("METR_MQTT_KEEPALIVE", "5")
    c = CollectorProzess(tmp_path / "collector.log", schluessel)
    c.start()
    yield c
    c.stop()
    log = (tmp_path / "collector.log").read_text(errors="replace")
    assert open(DATEI).read().strip() not in log            # Token nie im Log


def eintrag(api, qid, topic):
    return next((t for t in api.get(f"/api/broker/{qid}/baum").json().get("topics", []) if t["topic"] == topic), None)


def test_echtes_home_assistant(api, sammler, token):
    r = api.post("/api/ha/quellen", json={"name": "HA Demo", "url": URL, "token": token})
    assert r.status_code == 201 and token not in r.text
    qid = r.json()["id"]
    p = api.post("/api/ha/pruefen", json={"quelle_id": qid}).json()
    assert p["ok"] and p["version"] == "2026.11.3" and p["entitaeten"] > 20
    warte(lambda: api.get(f"/api/broker/{qid}").json()["status"] == "verbunden", 30, 0.5, "verbunden")
    baum = warte(lambda: (b := api.get(f"/api/broker/{qid}/baum").json()["topics"]) and len(b) > 20 and b, 30, 0.5, "Demo-Entitäten")
    t = eintrag(api, qid, "sensor/outside_temperature")
    assert t and t["typ"] == "zahl" and t["info"]["einheit"] == "°C" and t["info"]["name"]
    zaehler = [x for x in baum if (x.get("info") or {}).get("zustandsklasse") in ("total", "total_increasing") and x["typ"] == "zahl"]
    assert zaehler, "Demo hat keinen Zähler (state_class total oder total_increasing)"
    z = zaehler[0]
    # Bereich: im Register anlegen und der Entität zuweisen; der Collector lädt das Register nach dem Ereignis neu
    # (HA erlaubt bei Entitäten ohne eigenen Namen den Bereich nur am Gerät: so prüft der Test den Weg über das Gerät)
    bereiche = ws_befehl(token, {"type": "config/area_registry/list"})[0]["result"]
    area = next((b["area_id"] for b in bereiche if b["name"] == "METR Testraum"), None)
    if area is None:
        a = ws_befehl(token, {"type": "config/area_registry/create", "name": "METR Testraum"})[0]
        assert a["success"], a
        area = a["result"]["area_id"]
    e = ws_befehl(token, {"type": "config/entity_registry/get", "entity_id": "sensor.outside_temperature"})[0]
    assert e["success"] and e["result"]["device_id"], e
    u = ws_befehl(token, {"type": "config/device_registry/update", "device_id": e["result"]["device_id"], "area_id": area})[0]
    assert u["success"], u
    warte(lambda: eintrag(api, qid, "sensor/outside_temperature")["info"].get("bereich") == "METR Testraum", 15, 0.5, "Bereich")
    # Aufzeichnen: Zahl, Zähler, Zustand (Schalter), Text
    schalter = next(x["topic"] for x in baum if x["topic"].startswith("switch/"))
    wetter = next(x["topic"] for x in baum if x["topic"].startswith("weather/"))
    for mu in ("sensor/outside_temperature", z["topic"], schalter, wetter):
        assert api.post("/api/auswahl", json={"broker_id": qid, "muster": mu}).status_code == 201
    time.sleep(1.5)
    attrs = {"friendly_name": t["info"]["name"], "unit_of_measurement": "°C", "device_class": "temperature",
             "state_class": "measurement"}
    z_eid = z["info"]["entity_id"]
    z_attrs = {"friendly_name": z["info"]["name"], "unit_of_measurement": z["info"].get("einheit", ""),
               "state_class": z["info"]["zustandsklasse"], "device_class": z["info"].get("geraeteklasse", "energy")}
    z0 = float(z["wert"])
    setze(token, "sensor.outside_temperature", "15.5", attrs)
    setze(token, z_eid, str(z0 + 1), z_attrs)
    setze(token, z_eid, str(z0 + 3), z_attrs)
    setze(token, schalter.replace("/", ".", 1), "on", {"friendly_name": "Schalter"})
    setze(token, schalter.replace("/", ".", 1), "off", {"friendly_name": "Schalter"})
    setze(token, wetter.replace("/", ".", 1), "sunny", {"friendly_name": "Wetter"})

    def werte(topic):
        return sql("SELECT m.wert, m.delta FROM messwert m JOIN reihe r ON r.id=m.reihe_id WHERE r.broker_id=%s AND r.topic=%s "
                   "ORDER BY m.zeit", (qid, topic))
    warte(lambda: werte("sensor/outside_temperature") == [(15.5, None)], 15, 0.5, "Temperatur gespeichert")
    warte(lambda: werte(z["topic"]) == [(z0 + 1, None), (z0 + 3, 2.0)], 15, 0.5, "Zähler mit Zuwachs")
    warte(lambda: [w for w, _ in werte(schalter)] == [1.0, 0.0], 15, 0.5, "Schalter 1/0")
    assert werte(wetter) == []
    warte(lambda: sql("SELECT raum FROM reihe WHERE broker_id=%s AND topic='sensor/outside_temperature'", (qid,))[0][0]
          == "METR Testraum", 15, 0.5, "Raum aus HA")
    n, e, art, mq = sql("SELECT name, einheit, art, meta_quelle FROM reihe WHERE broker_id=%s AND topic='sensor/outside_temperature'", (qid,))[0]
    assert (e, art, mq) == ("°C", "momentwert", "homeassistant") and n == t["info"]["name"]
    assert sql("SELECT art FROM reihe WHERE broker_id=%s AND topic=%s", (qid, z["topic"]))[0][0] == "zaehler"
    # Neustart von HA: getrennt, dann wieder verbunden, Werte kommen weiter
    stack("restart", "homeassistant")
    warte(lambda: api.get(f"/api/broker/{qid}").json()["status"] == "getrennt", 30, 0.5, "getrennt beim Neustart")
    warte(lambda: api.get(f"/api/broker/{qid}").json()["status"] == "verbunden", 180, 1, "wieder verbunden")
    warte(lambda: httpx.get(f"{URL}/api/config", headers={"Authorization": f"Bearer {token}"}, timeout=5).json()
          .get("state") == "RUNNING", 120, 1, "HA fertig gestartet")
    time.sleep(2)
    setze(token, "sensor.outside_temperature", "16.25", attrs)
    warte(lambda: werte("sensor/outside_temperature")[-1] == (16.25, None), 20, 0.5, "Wert nach Neustart")
    assert token not in api.get("/api/broker").text and token not in api.get(f"/api/broker/{qid}/baum").text
