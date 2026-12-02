"""Home Assistant as a source (12/2026), against the mock of the WebSocket API (tests/ha_mock.py):
token encrypted and never visible, tree with entities and areas, recording only after selection, metadata from
HA, counter detection, states 1/0 (configurable), attributes as field, text discarded, reconnect after
restart, keepalive, wrong token, MCP tools with parameter source, ingress login, supervisor source.
Against a real Home Assistant: tests/test_ha_real.py."""
import json
import threading
import time

import pytest

from conftest import CollectorProcess, sql, wait
from ha_mock import HaMock
from test_mcp import mcp  # noqa: F401 (fixture)
from test_mcp_write import PURPOSE, m  # noqa: F401 (fixture)

TOKEN = "metrtesttoken." + "a1b2c3d4" * 6     # unmistakable: must appear in no log and no response


@pytest.fixture
def ha():
    h = HaMock(TOKEN)
    h.entities = [{"entity_id": "sensor.outdoor", "area_id": "garden", "device_id": None},
                    {"entity_id": "sensor.electricity_total", "area_id": None, "device_id": "device1"}]
    h.set("sensor.outdoor", "7.5", {"friendly_name": "Außentemperatur", "unit_of_measurement": "°C",
                                     "device_class": "temperature", "state_class": "measurement"})
    h.set("sensor.electricity_total", "1000.0", {"friendly_name": "Strom gesamt", "unit_of_measurement": "kWh",
                                              "device_class": "energy", "state_class": "total_increasing"})
    h.set("switch.pump", "off", {"friendly_name": "Pump"})
    h.set("climate.living_room", "heat", {"friendly_name": "LivingRoom", "current_temperature": 21.5,
                                           "temperature": 22, "hvac_modes": ["heat", "off"]})
    h.set("weather.forecast", "sunny", {"friendly_name": "Weather"})
    h.start()
    yield h
    h.stop()


@pytest.fixture
def collector(fresh, tmp_path, key, monkeypatch):
    monkeypatch.setenv("METR_MQTT_KEEPALIVE", "2")      # silent outage detected after about 4 s
    monkeypatch.setenv("METR_TREE_SAVE_SECONDS", "1")
    c = CollectorProcess(tmp_path / "collector.log", key)
    c.start()
    yield c
    c.stop()
    assert TOKEN not in (tmp_path / "collector.log").read_text(errors="replace")   # never in the log


def source(api, ha, **kw):
    r = api.post("/api/ha/sources", json={"name": "HA Test", "url": ha.url, "token": TOKEN, **kw})
    assert r.status_code == 201, r.text
    assert TOKEN not in r.text
    return r.json()


def status(api, qid):
    return api.get(f"/api/broker/{qid}").json()


def connected(api, qid, soll="connected", timeout=20):
    return wait(lambda: status(api, qid)["status"] == soll, timeout, 0.3, f"HA {soll}")


def entry(api, qid, topic):
    return next((t for t in api.get(f"/api/broker/{qid}/tree").json().get("topics", []) if t["topic"] == topic), None)


def values(rid):
    return sql("SELECT value, delta FROM reading WHERE series_id=%s ORDER BY time", (rid,))


def series(topic, field=""):
    return sql("SELECT id, name, unit, room, description, kind, type, meta_source, meta_auto FROM series "
               "WHERE topic=%s AND field=%s", (topic, field))


# ---------- Add a source ----------
def test_token_encrypted_and_never_visible(api, ha):
    q = source(api, ha)
    assert (q["type"], q["url"], q["token_set"], q["supervisor"]) == ("ha", ha.url, True, False)
    assert q["states"]["on"] == 1 and q["states"]["closed"] == 0 and not q["states_custom"]
    raw = bytes(sql("SELECT password_enc FROM broker WHERE id=%s", (q["id"],))[0][0])
    assert TOKEN.encode() not in raw and raw.startswith(b"gAAAA")     # Fernet
    assert TOKEN not in api.get("/api/broker").text
    # Change the address without a new token: token discarded (otherwise it could be redirected to a foreign host)
    r = api.patch(f"/api/ha/sources/{q['id']}", json={"url": "http://192.0.2.10:8123"})
    assert r.status_code == 200 and r.json()["token_discarded"] and not r.json()["token_set"]
    # not changeable via the MQTT route
    assert api.patch(f"/api/broker/{q['id']}", json={"host": "other"}).status_code == 422
    # invalid input
    assert api.post("/api/ha/sources", json={"name": "x", "url": "ftp://ha", "token": TOKEN}).status_code == 422
    assert api.post("/api/ha/sources", json={"name": "x", "url": ha.url, "token": "short"}).status_code == 422
    assert api.patch(f"/api/ha/sources/{q['id']}", json={"states": {"AN!": 2}}).status_code == 422


def test_check_connection(api, ha):
    q = source(api, ha)
    r = api.post("/api/ha/check", json={"source_id": q["id"]})
    assert r.status_code == 200 and r.json() == {"ok": True, "version": "2026.11.3", "entities": 5} and TOKEN not in r.text
    assert api.post("/api/ha/check", json={"url": ha.url, "token": "wrong" * 5}).json()["ok"] is False
    # stored token never to another address
    assert api.post("/api/ha/check", json={"source_id": q["id"], "url": "http://192.0.2.10:8123"}).status_code == 422
    assert api.post("/api/ha/check", json={"url": "http://127.0.0.1:9", "token": TOKEN}).json()["ok"] is False


# ---------- Tree, metadata, recording ----------
def test_tree_recording_metadata_counter(api, ha, collector):
    q = source(api, ha)
    qid = q["id"]
    connected(api, qid)
    e = wait(lambda: entry(api, qid, "sensor/outdoor"), 10, 0.3, "entity in the tree")
    assert (e["value"], e["type"]) == ("7.5", "number")
    assert e["info"] == {"entity_id": "sensor.outdoor", "name": "Außentemperatur", "area": "Garden", "unit": "°C",
                         "device_class": "temperature", "state_class": "measurement"}
    assert entry(api, qid, "sensor/electricity_total")["info"]["area"] == "Garden"     # area via the device
    assert entry(api, qid, "switch/pump")["type"] == "state"
    k = entry(api, qid, "climate/living_room")
    assert k["type"] == "text" and k["fields"]["current_temperature"] == "21.5" and "friendly_name" not in k["fields"]
    assert status(api, qid)["topics"] == 5
    # Initial states (get_states) are tree only, no data points; without a selection nothing is stored
    ha.set("sensor.outdoor", "7.7", ha.states["sensor.outdoor"]["attributes"])
    time.sleep(1)
    assert sql("SELECT count(*) FROM reading")[0][0] == 0
    # Selection: number, counter, state, attribute field, text
    for pattern, field in (("sensor/outdoor", ""), ("sensor/electricity_total", ""), ("switch/pump", ""),
                         ("climate/living_room", "current_temperature"), ("weather/forecast", "")):
        r = api.post("/api/selection", json={"broker_id": qid, "pattern": pattern, "field": field})
        assert r.status_code == 201, r.text
    time.sleep(1.5)   # the collector picks up the selection (interval 0.5 s)
    discarded0 = api.get("/api/status").json()["discarded"]
    ha.set("sensor.outdoor", "8.25", ha.states["sensor.outdoor"]["attributes"])
    ha.set("sensor.electricity_total", "1000.5", ha.states["sensor.electricity_total"]["attributes"])
    ha.set("switch.pump", "on", {"friendly_name": "Pump"})
    ha.set("climate.living_room", "heat", {**ha.states["climate.living_room"]["attributes"], "current_temperature": 21.75})
    ha.set("weather.forecast", "bewölkt", {"friendly_name": "Weather"})
    ha.set("sensor.electricity_total", "1001.25", ha.states["sensor.electricity_total"]["attributes"])
    ha.set("switch.pump", "off", {"friendly_name": "Pump"})
    outdoor = series("sensor/outdoor")[0]
    wait(lambda: values(outdoor[0]) == [(8.25, None)], 10, 0.3, "number stored")
    electricity = series("sensor/electricity_total")[0]
    wait(lambda: values(electricity[0]) == [(1000.5, None), (1001.25, 0.75)], 10, 0.3, "counter with increment")
    pump = series("switch/pump")[0]
    wait(lambda: [w for w, _ in values(pump[0])] == [1.0, 0.0], 10, 0.3, "state 1/0")
    climate = series("climate/living_room", "current_temperature")[0]
    wait(lambda: values(climate[0]) == [(21.75, None)], 10, 0.3, "attribute as field")
    weather = series("weather/forecast")[0]
    assert values(weather[0]) == []                                             # text: not stored ...
    wait(lambda: api.get("/api/status").json()["discarded"] > discarded0, 5, 0.3, "text counted")   # ... and counted
    # Metadata from HA (empty fields only, source homeassistant), kind counter from state_class
    wait(lambda: series("sensor/outdoor")[0][1] == "Außentemperatur", 10, 0.5, "name from friendly_name")
    _, name, unit, room, desc, kind, type, mq, auto = series("sensor/outdoor")[0]
    assert (name, unit, room, desc, kind, type, mq) == ("Außentemperatur", "°C", "Garden", "Außentemperatur (sensor.outdoor)",
                                                          "gauge", "number", "homeassistant")
    assert {"name", "unit", "room", "description"} <= set(auto)
    s = series("sensor/electricity_total")[0]
    assert (s[1], s[2], s[5], "kind" in s[8]) == ("Strom gesamt", "kWh", "counter", True)
    assert series("switch/pump")[0][6] == "state"
    # Chart data via the normal API
    r = api.get(f"/api/series/{outdoor[0]}/values").json()
    assert [x["value"] for x in r] == [8.25]
    assert TOKEN not in json.dumps(ha.messages)        # the token appeared only in the login message


def test_states_configurable_and_range_change(api, ha, collector):
    q = source(api, ha, states={"heat": 1, "off": 0})
    connected(api, q["id"])
    assert status(api, q["id"])["states"] == {"heat": 1, "off": 0}
    wait(lambda: entry(api, q["id"], "climate/living_room"), 10, 0.3, "climate in the tree")
    assert entry(api, q["id"], "climate/living_room")["type"] == "state"
    assert entry(api, q["id"], "switch/pump")["type"] == "state"      # off is in the custom list
    api.post("/api/selection", json={"broker_id": q["id"], "pattern": "climate/+"})
    time.sleep(1.5)
    ha.set("climate.living_room", "off", ha.states["climate.living_room"]["attributes"])
    ha.set("climate.living_room", "heat", ha.states["climate.living_room"]["attributes"])
    rid = wait(lambda: series("climate/living_room"), 10, 0.3, "series via pattern")[0][0]
    wait(lambda: [w for w, _ in values(rid)] == [0.0, 1.0], 10, 0.3, "heat/off as 1/0")
    # Area changed in HA: tree follows (registry reloaded)
    ha.entities = [{"entity_id": "climate.living_room", "area_id": "kitchen", "device_id": None}]
    ha.register_updated()
    wait(lambda: entry(api, q["id"], "climate/living_room")["info"].get("area") == "Küche", 10, 0.3, "new area")
    # Restore default ({} = default)
    r = api.patch(f"/api/ha/sources/{q['id']}", json={"states": {}}).json()
    assert r["states"]["on"] == 1 and not r["states_custom"]


def test_reconnection_after_restart(api, ha, collector):
    q = source(api, ha)
    connected(api, q["id"])
    api.post("/api/selection", json={"broker_id": q["id"], "pattern": "sensor/outdoor"})
    rid = series("sensor/outdoor")[0][0]
    time.sleep(1.5)
    ha.restart(pause=2)
    connected(api, q["id"], "disconnected", 10)
    connected(api, q["id"], "connected", 20)         # reconnect after 1 s, 2 s, ... (METR_MQTT_RETRY_MAX=3 in the test)
    assert ha.logins == 2
    time.sleep(1)
    ha.set("sensor.outdoor", "9.5", ha.states["sensor.outdoor"]["attributes"])
    wait(lambda: values(rid) == [(9.5, None)], 10, 0.3, "value after restart")
    kinds = [a for (a,) in sql("SELECT kind FROM event WHERE broker_id=%s ORDER BY id", (q["id"],))]
    assert kinds[-2:] == ["disconnected", "connected"]


def test_silent_failure_detected_by_ping(api, ha, collector):
    q = source(api, ha)
    connected(api, q["id"])
    ha.mute = True                                    # connection stays open, but HA no longer answers
    t0 = time.time()
    connected(api, q["id"], "disconnected", 15)
    assert time.time() - t0 < 10                       # keepalive 2 s: detected after at most 2 x 2 s (+ interval)
    assert "nicht erreichbar" in status(api, q["id"])["hint"]
    ha.mute = False
    connected(api, q["id"], "connected", 20)


def test_wrong_token(api, ha, collector):
    r = api.post("/api/ha/sources", json={"name": "wrong", "url": ha.url, "token": "x" * 40})
    qid = r.json()["id"]
    wait(lambda: ha.rejected >= 1, 15, 0.3, "login rejected")
    wait(lambda: "Anmeldung nötig" in status(api, qid)["hint"], 10, 0.3, "login note")
    assert status(api, qid)["status"] == "disconnected"


# ---------- MCP ----------
def test_mcp_with_ha_source(m, ha, collector):  # noqa: F811
    q = m.post("/api/ha/sources", json={"name": "Haus HA", "url": ha.url, "token": TOKEN}).json()
    wait(lambda: m.get(f"/api/broker/{q['id']}").json()["status"] == "connected", 20, 0.3, "connected")
    r = m.w("browse_topics", source="haus ha", text="garden")
    assert r["broker"] == {"id": q["id"], "name": "Haus HA", "type": "ha"}
    assert {t["topic"] for t in r["topics"]} == {"sensor/outdoor", "sensor/electricity_total"}
    t = next(t for t in r["topics"] if t["topic"] == "sensor/outdoor")
    assert t["home_assistant"]["name"] == "Außentemperatur" and "domain/objekt" in r["hint"]
    assert m.w("browse_topics", source="Haus HA", prefix="sensor.ou")["count"] == 1     # entity_id form
    # Text without a field: the error names the attributes
    f = m.rpc("tools/call", {"name": "start_recording", "arguments": {
        "agent": "ha-test", "topic": "climate.living_room", "purpose": PURPOSE, "source": "Haus HA"}})
    assert "current_temperature" in json.dumps(f, ensure_ascii=False)
    a = m.w("start_recording", agent="ha-test", topic="climate.living_room", field="current_temperature",
            purpose=PURPOSE, source="Haus HA")
    assert a["new_value"] and a["broker"]["type"] == "ha"
    assert sql("SELECT topic, field, created_by FROM series WHERE id=%s", (a["series_id"],)) == [
        ("climate/living_room", "current_temperature", "agent/ha-test")]
    # wait_for_topic: a new entity appears after 1 s
    threading.Timer(1.0, lambda: ha.set("sensor.new", "3", {"friendly_name": "Neu"})).start()
    w = m.w("wait_for_topic", topic="sensor.new", seconds=15, source="Haus HA")
    assert w["found"] and w["topics"][0]["topic"] == "sensor/new" and w["waited_seconds"] < 15
    time.sleep(1.5)
    ha.set("climate.living_room", "heat", {**ha.states["climate.living_room"]["attributes"], "current_temperature": 20})
    wait(lambda: values(a["series_id"]) == [(20.0, None)], 10, 0.3, "agent series receives values")
    b = m.w("stop_recording", agent="ha-test", topic="climate.living_room", field="current_temperature", source="Haus HA")
    assert b["ended"] and b["series_ids"] == [a["series_id"]]


# ---------- Add-on: supervisor source, ingress, MCP switch ----------
def test_supervisor_source_and_mcp_toggle(fresh, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    monkeypatch.setenv("METR_HA_SUPERVISOR", "on")
    monkeypatch.setenv("SUPERVISOR_TOKEN", TOKEN)
    monkeypatch.setenv("METR_MCP_ENABLED", "off")
    with TestClient(app) as cl:
        b = [x for x in cl.get("/api/broker").json() if x["type"] == "ha"]
        assert len(b) == 1 and b[0]["supervisor"] and b[0]["token_set"] and b[0]["url"] == "http://supervisor/core"
        assert sql("SELECT password_enc FROM broker WHERE id=%s", (b[0]["id"],)) == [(None,)]   # token never stored
        assert cl.patch(f"/api/ha/sources/{b[0]['id']}", json={"url": "http://192.0.2.1:8123"}).status_code == 422
        assert cl.patch(f"/api/ha/sources/{b[0]['id']}", json={"name": "Mein Zuhause"}).status_code == 200
        assert cl.post("/mcp", json={}).status_code == 404
    with TestClient(app) as cl:                       # second start: no second source
        assert len([x for x in cl.get("/api/broker").json() if x["type"] == "ha"]) == 1


def test_ingress_login(fresh, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    monkeypatch.setenv("METR_LOGIN", "on")
    monkeypatch.setenv("METR_INGRESS", "on")
    header = {"X-Remote-User-Name": "user", "X-Remote-User-Display-Name": "Nutzer", "X-Remote-User-Id": "abc",
            "X-Ingress-Path": "/api/hassio_ingress/xyz", "X-Forwarded-Host": "ha.example:8123"}
    proxy = TestClient(app, client=("172.30.32.2", 40000))
    foreign = TestClient(app, client=("172.30.32.5", 40000))       # another add-on in the same network
    r = proxy.get("/api/login", headers=header).json()
    assert r == {"login": True, "loggedIn": True, "username": "Nutzer", "must_change": False, "ingress": True}
    assert proxy.get("/api/broker", headers=header).status_code == 200
    assert foreign.get("/api/broker", headers=header).status_code == 401           # headers alone never suffice
    assert foreign.get("/api/login", headers=header).json()["loggedIn"] is False
    # Origin: the Origin header must match the host under which HA was called
    new_value = {"name": "x", "layout": {"tiles": []}}
    assert proxy.post("/api/dashboards", json=new_value, headers={**header, "Origin": "https://evil.example"}).status_code == 403
    assert proxy.post("/api/dashboards", json=new_value, headers={**header, "Origin": "http://ha.example:8123"}).status_code in (200, 201)
    # without INGRESS the proxy counts like any other sender
    monkeypatch.setenv("METR_INGRESS", "off")
    assert proxy.get("/api/broker", headers=header).status_code == 401
