"""Home Assistant als Quelle (12/2026), gegen die Attrappe der WebSocket-API (tests/ha_attrappe.py):
Token verschlüsselt und nie sichtbar, Baum mit Entitäten und Bereichen, Aufzeichnung nur nach Auswahl, Metadaten aus
HA, Zähler-Erkennung, Zustände 1/0 (konfigurierbar), Attribute als Feld, Text verworfen, Wiederverbindung nach
Neustart, Keepalive, falsches Token, MCP-Werkzeuge mit Parameter quelle, Ingress-Anmeldung, Supervisor-Quelle.
Gegen ein echtes Home Assistant: tests/test_ha_echt.py."""
import json
import threading
import time

import pytest

from conftest import CollectorProzess, sql, warte
from ha_attrappe import HaAttrappe
from test_mcp import mcp  # noqa: F401 (Fixture)
from test_mcp_schreiben import ZWECK, m  # noqa: F401 (Fixture)

TOKEN = "metrtesttoken." + "a1b2c3d4" * 6     # unverwechselbar: darf in keinem Log und keiner Antwort stehen


@pytest.fixture
def ha():
    h = HaAttrappe(TOKEN)
    h.entitaeten = [{"entity_id": "sensor.aussen", "area_id": "garten", "device_id": None},
                    {"entity_id": "sensor.strom_gesamt", "area_id": None, "device_id": "geraet1"}]
    h.setze("sensor.aussen", "7.5", {"friendly_name": "Außentemperatur", "unit_of_measurement": "°C",
                                     "device_class": "temperature", "state_class": "measurement"})
    h.setze("sensor.strom_gesamt", "1000.0", {"friendly_name": "Strom gesamt", "unit_of_measurement": "kWh",
                                              "device_class": "energy", "state_class": "total_increasing"})
    h.setze("switch.pumpe", "off", {"friendly_name": "Pumpe"})
    h.setze("climate.wohnzimmer", "heat", {"friendly_name": "Wohnzimmer", "current_temperature": 21.5,
                                           "temperature": 22, "hvac_modes": ["heat", "off"]})
    h.setze("weather.zuhause", "sonnig", {"friendly_name": "Wetter"})
    h.start()
    yield h
    h.stop()


@pytest.fixture
def sammler(frisch, tmp_path, schluessel, monkeypatch):
    monkeypatch.setenv("METR_MQTT_KEEPALIVE", "2")      # stiller Ausfall nach etwa 4 s erkannt
    monkeypatch.setenv("METR_TREE_SAVE_SECONDS", "1")
    c = CollectorProzess(tmp_path / "collector.log", schluessel)
    c.start()
    yield c
    c.stop()
    assert TOKEN not in (tmp_path / "collector.log").read_text(errors="replace")   # nie im Log


def quelle(api, ha, **kw):
    r = api.post("/api/ha/quellen", json={"name": "HA Test", "url": ha.url, "token": TOKEN, **kw})
    assert r.status_code == 201, r.text
    assert TOKEN not in r.text
    return r.json()


def status(api, qid):
    return api.get(f"/api/broker/{qid}").json()


def verbunden(api, qid, soll="verbunden", timeout=20):
    return warte(lambda: status(api, qid)["status"] == soll, timeout, 0.3, f"HA {soll}")


def eintrag(api, qid, topic):
    return next((t for t in api.get(f"/api/broker/{qid}/baum").json().get("topics", []) if t["topic"] == topic), None)


def werte(rid):
    return sql("SELECT wert, delta FROM messwert WHERE reihe_id=%s ORDER BY zeit", (rid,))


def reihe(topic, feld=""):
    return sql("SELECT id, name, einheit, raum, beschreibung, art, typ, meta_quelle, meta_auto FROM reihe "
               "WHERE topic=%s AND feld=%s", (topic, feld))


# ---------- Quelle eintragen ----------
def test_token_verschluesselt_und_nie_sichtbar(api, ha):
    q = quelle(api, ha)
    assert (q["typ"], q["url"], q["token_gesetzt"], q["supervisor"]) == ("ha", ha.url, True, False)
    assert q["zustaende"]["on"] == 1 and q["zustaende"]["closed"] == 0 and not q["zustaende_eigen"]
    roh = bytes(sql("SELECT passwort_enc FROM broker WHERE id=%s", (q["id"],))[0][0])
    assert TOKEN.encode() not in roh and roh.startswith(b"gAAAA")     # Fernet
    assert TOKEN not in api.get("/api/broker").text
    # Adresse ändern ohne neues Token: Token verworfen (sonst ließe es sich an einen fremden Host umleiten)
    r = api.patch(f"/api/ha/quellen/{q['id']}", json={"url": "http://192.0.2.10:8123"})
    assert r.status_code == 200 and r.json()["token_verworfen"] and not r.json()["token_gesetzt"]
    # über den MQTT-Weg nicht änderbar
    assert api.patch(f"/api/broker/{q['id']}", json={"host": "andere"}).status_code == 422
    # ungültige Eingaben
    assert api.post("/api/ha/quellen", json={"name": "x", "url": "ftp://ha", "token": TOKEN}).status_code == 422
    assert api.post("/api/ha/quellen", json={"name": "x", "url": ha.url, "token": "kurz"}).status_code == 422
    assert api.patch(f"/api/ha/quellen/{q['id']}", json={"zustaende": {"AN!": 2}}).status_code == 422


def test_verbindung_pruefen(api, ha):
    q = quelle(api, ha)
    r = api.post("/api/ha/pruefen", json={"quelle_id": q["id"]})
    assert r.status_code == 200 and r.json() == {"ok": True, "version": "2026.11.3", "entitaeten": 5} and TOKEN not in r.text
    assert api.post("/api/ha/pruefen", json={"url": ha.url, "token": "falsch" * 5}).json()["ok"] is False
    # gespeichertes Token nie an eine andere Adresse
    assert api.post("/api/ha/pruefen", json={"quelle_id": q["id"], "url": "http://192.0.2.10:8123"}).status_code == 422
    assert api.post("/api/ha/pruefen", json={"url": "http://127.0.0.1:9", "token": TOKEN}).json()["ok"] is False


# ---------- Baum, Metadaten, Aufzeichnung ----------
def test_baum_aufzeichnung_metadaten_zaehler(api, ha, sammler):
    q = quelle(api, ha)
    qid = q["id"]
    verbunden(api, qid)
    e = warte(lambda: eintrag(api, qid, "sensor/aussen"), 10, 0.3, "Entität im Baum")
    assert (e["wert"], e["typ"]) == ("7.5", "zahl")
    assert e["info"] == {"entity_id": "sensor.aussen", "name": "Außentemperatur", "bereich": "Garten", "einheit": "°C",
                         "geraeteklasse": "temperature", "zustandsklasse": "measurement"}
    assert eintrag(api, qid, "sensor/strom_gesamt")["info"]["bereich"] == "Garten"     # Bereich über das Gerät
    assert eintrag(api, qid, "switch/pumpe")["typ"] == "zustand"
    k = eintrag(api, qid, "climate/wohnzimmer")
    assert k["typ"] == "text" and k["felder"]["current_temperature"] == "21.5" and "friendly_name" not in k["felder"]
    assert status(api, qid)["topics"] == 5
    # Startzustände (get_states) sind nur Baum, keine Messpunkte; ohne Auswahl wird nichts gespeichert
    ha.setze("sensor.aussen", "7.7", ha.zustaende["sensor.aussen"]["attributes"])
    time.sleep(1)
    assert sql("SELECT count(*) FROM messwert")[0][0] == 0
    # Auswahl: Zahl, Zähler, Zustand, Attribut-Feld, Text
    for muster, feld in (("sensor/aussen", ""), ("sensor/strom_gesamt", ""), ("switch/pumpe", ""),
                         ("climate/wohnzimmer", "current_temperature"), ("weather/zuhause", "")):
        r = api.post("/api/auswahl", json={"broker_id": qid, "muster": muster, "feld": feld})
        assert r.status_code == 201, r.text
    time.sleep(1.5)   # Collector übernimmt die Auswahl (Takt 0,5 s)
    verworfen0 = api.get("/api/status").json()["verworfen"]
    ha.setze("sensor.aussen", "8.25", ha.zustaende["sensor.aussen"]["attributes"])
    ha.setze("sensor.strom_gesamt", "1000.5", ha.zustaende["sensor.strom_gesamt"]["attributes"])
    ha.setze("switch.pumpe", "on", {"friendly_name": "Pumpe"})
    ha.setze("climate.wohnzimmer", "heat", {**ha.zustaende["climate.wohnzimmer"]["attributes"], "current_temperature": 21.75})
    ha.setze("weather.zuhause", "bewölkt", {"friendly_name": "Wetter"})
    ha.setze("sensor.strom_gesamt", "1001.25", ha.zustaende["sensor.strom_gesamt"]["attributes"])
    ha.setze("switch.pumpe", "off", {"friendly_name": "Pumpe"})
    aussen = reihe("sensor/aussen")[0]
    warte(lambda: werte(aussen[0]) == [(8.25, None)], 10, 0.3, "Zahl gespeichert")
    strom = reihe("sensor/strom_gesamt")[0]
    warte(lambda: werte(strom[0]) == [(1000.5, None), (1001.25, 0.75)], 10, 0.3, "Zähler mit Zuwachs")
    pumpe = reihe("switch/pumpe")[0]
    warte(lambda: [w for w, _ in werte(pumpe[0])] == [1.0, 0.0], 10, 0.3, "Zustand 1/0")
    klima = reihe("climate/wohnzimmer", "current_temperature")[0]
    warte(lambda: werte(klima[0]) == [(21.75, None)], 10, 0.3, "Attribut als Feld")
    wetter = reihe("weather/zuhause")[0]
    assert werte(wetter[0]) == []                                             # Text: nicht gespeichert …
    warte(lambda: api.get("/api/status").json()["verworfen"] > verworfen0, 5, 0.3, "Text gezählt")   # … und gezählt
    # Metadaten aus HA (nur leere Felder, Quelle homeassistant), Art Zähler aus state_class
    warte(lambda: reihe("sensor/aussen")[0][1] == "Außentemperatur", 10, 0.5, "Name aus friendly_name")
    _, name, einheit, raum, beschr, art, typ, mq, auto = reihe("sensor/aussen")[0]
    assert (name, einheit, raum, beschr, art, typ, mq) == ("Außentemperatur", "°C", "Garten", "Außentemperatur (sensor.aussen)",
                                                          "momentwert", "zahl", "homeassistant")
    assert {"name", "einheit", "raum", "beschreibung"} <= set(auto)
    s = reihe("sensor/strom_gesamt")[0]
    assert (s[1], s[2], s[5], "art" in s[8]) == ("Strom gesamt", "kWh", "zaehler", True)
    assert reihe("switch/pumpe")[0][6] == "zustand"
    # Diagramm-Daten über die normale API
    r = api.get(f"/api/reihen/{aussen[0]}/werte").json()
    assert [x["wert"] for x in r] == [8.25]
    assert TOKEN not in json.dumps(ha.nachrichten)        # das Token stand nur in der Anmeldenachricht


def test_zustaende_konfigurierbar_und_bereich_aenderung(api, ha, sammler):
    q = quelle(api, ha, zustaende={"heat": 1, "off": 0})
    verbunden(api, q["id"])
    assert status(api, q["id"])["zustaende"] == {"heat": 1, "off": 0}
    warte(lambda: eintrag(api, q["id"], "climate/wohnzimmer"), 10, 0.3, "Klima im Baum")
    assert eintrag(api, q["id"], "climate/wohnzimmer")["typ"] == "zustand"
    assert eintrag(api, q["id"], "switch/pumpe")["typ"] == "zustand"      # off steht in der eigenen Liste
    api.post("/api/auswahl", json={"broker_id": q["id"], "muster": "climate/+"})
    time.sleep(1.5)
    ha.setze("climate.wohnzimmer", "off", ha.zustaende["climate.wohnzimmer"]["attributes"])
    ha.setze("climate.wohnzimmer", "heat", ha.zustaende["climate.wohnzimmer"]["attributes"])
    rid = warte(lambda: reihe("climate/wohnzimmer"), 10, 0.3, "Reihe über Muster")[0][0]
    warte(lambda: [w for w, _ in werte(rid)] == [0.0, 1.0], 10, 0.3, "heat/off als 1/0")
    # Bereich in HA geändert: Baum folgt (Register neu geladen)
    ha.entitaeten = [{"entity_id": "climate.wohnzimmer", "area_id": "kueche", "device_id": None}]
    ha.register_geaendert()
    warte(lambda: eintrag(api, q["id"], "climate/wohnzimmer")["info"].get("bereich") == "Küche", 10, 0.3, "neuer Bereich")
    # Standard wiederherstellen ({} = Standard)
    r = api.patch(f"/api/ha/quellen/{q['id']}", json={"zustaende": {}}).json()
    assert r["zustaende"]["on"] == 1 and not r["zustaende_eigen"]


def test_wiederverbindung_nach_neustart(api, ha, sammler):
    q = quelle(api, ha)
    verbunden(api, q["id"])
    api.post("/api/auswahl", json={"broker_id": q["id"], "muster": "sensor/aussen"})
    rid = reihe("sensor/aussen")[0][0]
    time.sleep(1.5)
    ha.neustart(pause=2)
    verbunden(api, q["id"], "getrennt", 10)
    verbunden(api, q["id"], "verbunden", 20)         # Neuverbinden 1 s, 2 s, … (METR_MQTT_RETRY_MAX=3 im Test)
    assert ha.anmeldungen == 2
    time.sleep(1)
    ha.setze("sensor.aussen", "9.5", ha.zustaende["sensor.aussen"]["attributes"])
    warte(lambda: werte(rid) == [(9.5, None)], 10, 0.3, "Wert nach Neustart")
    arten = [a for (a,) in sql("SELECT art FROM ereignis WHERE broker_id=%s ORDER BY id", (q["id"],))]
    assert arten[-2:] == ["getrennt", "verbunden"]


def test_stiller_ausfall_per_ping_erkannt(api, ha, sammler):
    q = quelle(api, ha)
    verbunden(api, q["id"])
    ha.stumm = True                                    # Verbindung bleibt offen, aber HA antwortet nicht mehr
    t0 = time.time()
    verbunden(api, q["id"], "getrennt", 15)
    assert time.time() - t0 < 10                       # Keepalive 2 s: nach höchstens 2 x 2 s (+ Takt) erkannt
    assert "nicht erreichbar" in status(api, q["id"])["hinweis"]
    ha.stumm = False
    verbunden(api, q["id"], "verbunden", 20)


def test_falsches_token(api, ha, sammler):
    r = api.post("/api/ha/quellen", json={"name": "falsch", "url": ha.url, "token": "x" * 40})
    qid = r.json()["id"]
    warte(lambda: ha.abgelehnt >= 1, 15, 0.3, "Anmeldung abgelehnt")
    warte(lambda: "Anmeldung nötig" in status(api, qid)["hinweis"], 10, 0.3, "Hinweis Anmeldung")
    assert status(api, qid)["status"] == "getrennt"


# ---------- MCP ----------
def test_mcp_mit_ha_quelle(m, ha, sammler):  # noqa: F811
    q = m.post("/api/ha/quellen", json={"name": "Haus HA", "url": ha.url, "token": TOKEN}).json()
    warte(lambda: m.get(f"/api/broker/{q['id']}").json()["status"] == "verbunden", 20, 0.3, "verbunden")
    r = m.w("topics_durchsuchen", quelle="haus ha", text="garten")
    assert r["broker"] == {"id": q["id"], "name": "Haus HA", "typ": "ha"}
    assert {t["topic"] for t in r["topics"]} == {"sensor/aussen", "sensor/strom_gesamt"}
    t = next(t for t in r["topics"] if t["topic"] == "sensor/aussen")
    assert t["home_assistant"]["name"] == "Außentemperatur" and "domain/objekt" in r["hinweis"]
    assert m.w("topics_durchsuchen", quelle="Haus HA", praefix="sensor.au")["anzahl"] == 1     # entity_id-Form
    # Text ohne Feld: Fehler nennt die Attribute
    f = m.rpc("tools/call", {"name": "aufzeichnung_starten", "arguments": {
        "agent": "ha-test", "topic": "climate.wohnzimmer", "zweck": ZWECK, "quelle": "Haus HA"}})
    assert "current_temperature" in json.dumps(f, ensure_ascii=False)
    a = m.w("aufzeichnung_starten", agent="ha-test", topic="climate.wohnzimmer", feld="current_temperature",
            zweck=ZWECK, quelle="Haus HA")
    assert a["neu"] and a["broker"]["typ"] == "ha"
    assert sql("SELECT topic, feld, angelegt_von FROM reihe WHERE id=%s", (a["reihe_id"],)) == [
        ("climate/wohnzimmer", "current_temperature", "agent/ha-test")]
    # auf_topic_warten: neue Entität erscheint nach 1 s
    threading.Timer(1.0, lambda: ha.setze("sensor.neu", "3", {"friendly_name": "Neu"})).start()
    w = m.w("auf_topic_warten", topic="sensor.neu", sekunden=15, quelle="Haus HA")
    assert w["gefunden"] and w["topics"][0]["topic"] == "sensor/neu" and w["gewartet_sekunden"] < 15
    time.sleep(1.5)
    ha.setze("climate.wohnzimmer", "heat", {**ha.zustaende["climate.wohnzimmer"]["attributes"], "current_temperature": 20})
    warte(lambda: werte(a["reihe_id"]) == [(20.0, None)], 10, 0.3, "Agent-Reihe bekommt Werte")
    b = m.w("aufzeichnung_beenden", agent="ha-test", topic="climate.wohnzimmer", feld="current_temperature", quelle="Haus HA")
    assert b["beendet"] and b["reihe_ids"] == [a["reihe_id"]]


# ---------- Add-on: Supervisor-Quelle, Ingress, MCP-Schalter ----------
def test_supervisor_quelle_und_mcp_schalter(frisch, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    monkeypatch.setenv("METR_HA_SUPERVISOR", "on")
    monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)
    monkeypatch.setenv("METR_MCP_ENABLED", "off")
    with TestClient(app) as cl:
        b = [x for x in cl.get("/api/broker").json() if x["typ"] == "ha"]
        assert len(b) == 1 and b[0]["supervisor"] and b[0]["token_gesetzt"] and b[0]["url"] == "http://supervisor/core"
        assert sql("SELECT passwort_enc FROM broker WHERE id=%s", (b[0]["id"],)) == [(None,)]   # Token nie gespeichert
        assert cl.patch(f"/api/ha/quellen/{b[0]['id']}", json={"url": "http://192.0.2.1:8123"}).status_code == 422
        assert cl.patch(f"/api/ha/quellen/{b[0]['id']}", json={"name": "Mein Zuhause"}).status_code == 200
        assert cl.post("/mcp", json={}).status_code == 404
    with TestClient(app) as cl:                       # zweiter Start: keine zweite Quelle
        assert len([x for x in cl.get("/api/broker").json() if x["typ"] == "ha"]) == 1


def test_ingress_anmeldung(frisch, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    monkeypatch.setenv("METR_LOGIN", "on")
    monkeypatch.setenv("METR_INGRESS", "on")
    kopf = {"X-Remote-User-Name": "nutzer", "X-Remote-User-Display-Name": "Nutzer", "X-Remote-User-Id": "abc",
            "X-Ingress-Path": "/api/hassio_ingress/xyz", "X-Forwarded-Host": "ha.example:8123"}
    proxy = TestClient(app, client=("172.30.32.2", 40000))
    fremd = TestClient(app, client=("172.30.32.5", 40000))       # anderes Add-on im selben Netz
    r = proxy.get("/api/anmeldung", headers=kopf).json()
    assert r == {"login": True, "angemeldet": True, "benutzer": "Nutzer", "muss_wechseln": False, "ingress": True}
    assert proxy.get("/api/broker", headers=kopf).status_code == 200
    assert fremd.get("/api/broker", headers=kopf).status_code == 401           # Kopfzeilen allein reichen nie
    assert fremd.get("/api/anmeldung", headers=kopf).json()["angemeldet"] is False
    # Herkunft: Origin muss zum Host passen, unter dem HA aufgerufen wurde
    neu = {"name": "x", "layout": {"kacheln": []}}
    assert proxy.post("/api/dashboards", json=neu, headers={**kopf, "Origin": "https://boese.example"}).status_code == 403
    assert proxy.post("/api/dashboards", json=neu, headers={**kopf, "Origin": "http://ha.example:8123"}).status_code in (200, 201)
    # ohne INGRESS gilt der Proxy wie jeder andere Absender
    monkeypatch.setenv("METR_INGRESS", "off")
    assert proxy.get("/api/broker", headers=kopf).status_code == 401
