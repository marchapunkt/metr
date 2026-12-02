"""Against a real Home Assistant (test container, official image 2026.11.3, demo integration; tests/run.sh ha
starts it and creates a long-lived token via the onboarding API). Checks: connection, tree with demo entities,
area from the registry (created and assigned via WebSocket), recording (number, counter, state), metadata,
counter detection, text discarded, reconnect after an HA restart, token never in the log or in a response."""
import json
import os
import time

import httpx
import pytest
from websockets.sync.client import connect

from conftest import CollectorProcess, sql, stack, wait

URL = os.environ.get("METR_TEST_HA_URL", "")
FILE = os.environ.get("METR_TEST_HA_TOKEN_FILE", "")
pytestmark = pytest.mark.skipif(not URL or not FILE or not os.path.exists(FILE),
                                reason="no Home Assistant test container (tests/run.sh ha)")


class Secret(str):
    """Token as str, but without plaintext in pytest failure reports (they show the fixture values)."""
    def __repr__(self):
        return "<token>"


@pytest.fixture
def token():
    return Secret(open(FILE).read().strip())


def set(token, entity_id, state, attrs):
    """Set a state via the HA REST API (triggers state_changed like a device)."""
    r = httpx.post(f"{URL}/api/states/{entity_id}", headers={"Authorization": f"Bearer {token}"},
                   json={"state": state, "attributes": attrs}, timeout=10)
    assert r.status_code in (200, 201), r.text


def ws_command(token, *commands):
    with connect(URL.replace("http", "ws", 1) + "/api/websocket", open_timeout=10) as ws:
        ws.recv(timeout=10)
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        assert json.loads(ws.recv(timeout=10))["type"] == "auth_ok"
        aus = []
        for i, b in enumerate(commands, 1):
            ws.send(json.dumps({"id": i, **b}))
            while True:
                m = json.loads(ws.recv(timeout=15))
                if m.get("id") == i and m.get("type") == "result":
                    aus.append(m)
                    break
        return aus


@pytest.fixture
def collector(fresh, tmp_path, key, monkeypatch):
    monkeypatch.setenv("METR_MQTT_KEEPALIVE", "5")
    c = CollectorProcess(tmp_path / "collector.log", key)
    c.start()
    yield c
    c.stop()
    log = (tmp_path / "collector.log").read_text(errors="replace")
    assert open(FILE).read().strip() not in log            # token never in the log


def entry(api, qid, topic):
    return next((t for t in api.get(f"/api/broker/{qid}/tree").json().get("topics", []) if t["topic"] == topic), None)


def test_real_home_assistant(api, collector, token):
    r = api.post("/api/ha/sources", json={"name": "HA Demo", "url": URL, "token": token})
    assert r.status_code == 201 and token not in r.text
    qid = r.json()["id"]
    p = api.post("/api/ha/check", json={"source_id": qid}).json()
    assert p["ok"] and p["version"] == "2026.11.3" and p["entities"] > 20
    wait(lambda: api.get(f"/api/broker/{qid}").json()["status"] == "connected", 30, 0.5, "connected")
    tree = wait(lambda: (b := api.get(f"/api/broker/{qid}/tree").json()["topics"]) and len(b) > 20 and b, 30, 0.5, "demo entities")
    t = entry(api, qid, "sensor/outside_temperature")
    assert t and t["type"] == "number" and t["info"]["unit"] == "°C" and t["info"]["name"]
    counter = [x for x in tree if (x.get("info") or {}).get("state_class") in ("total", "total_increasing") and x["type"] == "number"]
    assert counter, "Demo has no counter (state_class total or total_increasing)"
    z = counter[0]
    # Area: create it in the registry and assign it to the entity; the collector reloads the registry after the event
    # (for entities without their own name HA allows the area only on the device: so the test checks the route via the device)
    areas = ws_command(token, {"type": "config/area_registry/list"})[0]["result"]
    area = next((b["area_id"] for b in areas if b["name"] == "METR Testraum"), None)
    if area is None:
        a = ws_command(token, {"type": "config/area_registry/create", "name": "METR Testraum"})[0]
        assert a["success"], a
        area = a["result"]["area_id"]
    e = ws_command(token, {"type": "config/entity_registry/get", "entity_id": "sensor.outside_temperature"})[0]
    assert e["success"] and e["result"]["device_id"], e
    u = ws_command(token, {"type": "config/device_registry/update", "device_id": e["result"]["device_id"], "area_id": area})[0]
    assert u["success"], u
    wait(lambda: entry(api, qid, "sensor/outside_temperature")["info"].get("area") == "METR Testraum", 15, 0.5, "area")
    # Record: number, counter, state (switch), text
    toggle = next(x["topic"] for x in tree if x["topic"].startswith("switch/"))
    weather = next(x["topic"] for x in tree if x["topic"].startswith("weather/"))
    for mu in ("sensor/outside_temperature", z["topic"], toggle, weather):
        assert api.post("/api/selection", json={"broker_id": qid, "pattern": mu}).status_code == 201
    time.sleep(1.5)
    attrs = {"friendly_name": t["info"]["name"], "unit_of_measurement": "°C", "device_class": "temperature",
             "state_class": "measurement"}
    z_eid = z["info"]["entity_id"]
    z_attrs = {"friendly_name": z["info"]["name"], "unit_of_measurement": z["info"].get("unit", ""),
               "state_class": z["info"]["state_class"], "device_class": z["info"].get("device_class", "energy")}
    z0 = float(z["value"])
    set(token, "sensor.outside_temperature", "15.5", attrs)
    set(token, z_eid, str(z0 + 1), z_attrs)
    set(token, z_eid, str(z0 + 3), z_attrs)
    set(token, toggle.replace("/", ".", 1), "on", {"friendly_name": "Schalter"})
    set(token, toggle.replace("/", ".", 1), "off", {"friendly_name": "Schalter"})
    set(token, weather.replace("/", ".", 1), "sunny", {"friendly_name": "Weather"})

    def values(topic):
        return sql("SELECT m.value, m.delta FROM reading m JOIN series r ON r.id=m.series_id WHERE r.broker_id=%s AND r.topic=%s "
                   "ORDER BY m.time", (qid, topic))
    wait(lambda: values("sensor/outside_temperature") == [(15.5, None)], 15, 0.5, "temperature stored")
    wait(lambda: values(z["topic"]) == [(z0 + 1, None), (z0 + 3, 2.0)], 15, 0.5, "counter with increment")
    wait(lambda: [w for w, _ in values(toggle)] == [1.0, 0.0], 15, 0.5, "switch 1/0")
    assert values(weather) == []
    wait(lambda: sql("SELECT room FROM series WHERE broker_id=%s AND topic='sensor/outside_temperature'", (qid,))[0][0]
          == "METR Testraum", 15, 0.5, "room from HA")
    n, e, kind, mq = sql("SELECT name, unit, kind, meta_source FROM series WHERE broker_id=%s AND topic='sensor/outside_temperature'", (qid,))[0]
    assert (e, kind, mq) == ("°C", "gauge", "homeassistant") and n == t["info"]["name"]
    assert sql("SELECT kind FROM series WHERE broker_id=%s AND topic=%s", (qid, z["topic"]))[0][0] == "counter"
    # HA restart: disconnected, then connected again, values keep arriving
    stack("restart", "homeassistant")
    wait(lambda: api.get(f"/api/broker/{qid}").json()["status"] == "disconnected", 30, 0.5, "disconnected on restart")
    wait(lambda: api.get(f"/api/broker/{qid}").json()["status"] == "connected", 180, 1, "reconnected")
    wait(lambda: httpx.get(f"{URL}/api/config", headers={"Authorization": f"Bearer {token}"}, timeout=5).json()
          .get("state") == "RUNNING", 120, 1, "HA finished starting")
    time.sleep(2)
    set(token, "sensor.outside_temperature", "16.25", attrs)
    wait(lambda: values("sensor/outside_temperature")[-1] == (16.25, None), 20, 0.5, "value after restart")
    assert token not in api.get("/api/broker").text and token not in api.get(f"/api/broker/{qid}/tree").text
