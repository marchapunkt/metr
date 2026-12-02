"""HTTP input (Loxone virtual output): values via GET/POST, key, sender, rate limit, candidate/recording,
key never in the log. Runs in the collector suite (tests/run.sh collector)."""
import os
import subprocess
import sys
import time

import httpx
import pytest

from conftest import DB_URL, PROJECT, free_port, sql, wait

LOX = {"X-Forwarded-For": "192.0.2.7"}      # as set by a reverse proxy


@pytest.fixture
def ein(api, monkeypatch):
    """TestClient counts as proxy (like the tunnel 127.0.0.1); the sender comes from X-Forwarded-For."""
    from app.api import ingest
    monkeypatch.setenv("METR_INGEST_PROXIES", "testclient")
    ingest.bucket.buckets.clear()
    ingest._counter_suspicion.clear()   # series IDs start at 1 again after the reset
    return api


def source(api, **kw):
    r = api.post("/api/ingest/sources", json={"name": "Miniserver", **kw})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["type"] == "http" and d["key_set"] and len(d["key"]) >= 32
    assert d["example"]["command_get"] == f"/ingest/{d['key']}/<name>?value=<v>"
    return d


def values(name):
    return [w for (w,) in sql("SELECT m.value FROM reading m JOIN series r ON r.id=m.series_id WHERE r.topic=%s ORDER BY m.time", (name,))]


def test_get_candidate_recorded_only_after_selection(ein):
    q = source(ein)
    s = q["key"]
    r = ein.get(f"/ingest/{s}/heating/flow?value=21.5", headers=LOX)
    assert r.status_code == 202 and r.text == "OK candidate"
    assert sql("SELECT count(*) FROM series")[0][0] == 0, "candidate must not create a series"
    tree = ein.get(f"/api/broker/{q['id']}/tree").json()["topics"]
    assert [(t["topic"], t["value"], t["type"], t["count"]) for t in tree] == [("heating/flow", "21.5", "number", 1)]
    st = ein.get(f"/api/broker/{q['id']}").json()
    assert st["status"] == "ready" and st["topics"] == 1 and st["last_message"].endswith(("+01:00", "+02:00"))
    # selection like for a topic: series is created, recording starts from now (decimal comma)
    aw = ein.post("/api/selection", json={"broker_id": q["id"], "pattern": "heating/flow"}).json()
    assert aw["series_id"]
    r = ein.get(f"/ingest/{s}/heating/flow?value=22,75", headers=LOX)
    assert r.status_code == 200 and r.text == "OK recorded"
    assert values("heating/flow") == [22.75]
    series = ein.get(f"/api/series/{aw['series_id']}").json()
    assert series["unit"] == "" and series["description"] == "heating / flow" and "description" in series["meta_auto"]


def test_post_body_unit_in_value_and_direct(ein):
    q = source(ein, direct=True)
    s = q["key"]
    # depending on the version, Loxone sends text/xml; the body is the bare value
    r = ein.post(f"/ingest/{s}/living/temperature", content="21.5°", headers={**LOX, "Content-Type": "text/xml"})
    assert r.status_code == 200, r.text
    r = ein.post(f"/ingest/{s}/living/temperature", content="value=22,0", headers={**LOX, "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 200, r.text
    assert values("living/temperature") == [21.5, 22.0]
    rid, unit, source_meta, auto = sql("SELECT id, unit, meta_source, meta_auto FROM series WHERE topic='living/temperature'")[0]
    assert unit == "°C" and source_meta == "ingest" and "unit" in auto
    # unit and description as query parameters; afterwards a user change takes precedence
    r = ein.get(f"/ingest/{s}/pv/power?value=1500%20W&unit=kW&description=PV%20total", headers=LOX)
    assert r.status_code == 200
    assert sql("SELECT unit, description FROM series WHERE topic='pv/power'")[0] == ("kW", "PV total")
    ein.patch(f"/api/series/{rid}", json={"unit": "K"})
    ein.get(f"/ingest/{s}/living/temperature?value=23&unit=°F", headers=LOX)
    assert sql("SELECT unit FROM series WHERE id=%s", (rid,))[0][0] == "K"
    # states
    assert ein.get(f"/ingest/{s}/light/hallway?value=on", headers=LOX).status_code == 200
    assert ein.get(f"/ingest/{s}/light/hallway?value=0", headers=LOX).status_code == 200
    assert values("light/hallway") == [1.0, 0.0]
    assert sql("SELECT type FROM series WHERE topic='light/hallway'")[0][0] == "state"


def test_only_numbers_and_states_length_limited(ein):
    s = source(ein, direct=True)["key"]
    for value in ("abc", "", "1e999", "1" * 65, "12 Grad und mehr Text"):
        r = ein.get(f"/ingest/{s}/a/b", params={"value": value}, headers=LOX)
        assert r.status_code == 422, (value, r.status_code)
    for name in ("a/%2B", "a/%23", "a//b", "x" * 65, "a/" * 9 + "a", "$SYS/a", "a b"):
        r = ein.get(f"/ingest/{s}/{name}?value=1", headers=LOX)
        assert r.status_code in (404, 422), (name, r.status_code)
    assert sql("SELECT count(*) FROM reading")[0][0] == 0
    prot = ein.get(f"/api/ingest/sources/{sql('SELECT id FROM broker')[0][0]}/log").json()
    assert prot and all(p["result"].startswith("rejected") for p in prot)


def test_key_wrong_renewed_never_delivered(ein):
    q = source(ein, direct=True)
    s = q["key"]
    assert ein.get("/ingest/wrong-wrong-wrong-wrong-1234/a?value=1", headers=LOX).status_code == 401
    assert ein.get("/ingest/short/a?value=1", headers=LOX).status_code == 401
    assert ein.get(f"/ingest/{s}/a?value=1", headers=LOX).status_code == 200
    new_value = ein.post(f"/api/ingest/sources/{q['id']}/key").json()["key"]
    assert new_value != s
    assert ein.get(f"/ingest/{s}/a?value=2", headers=LOX).status_code == 401, "old key must be invalid immediately"
    assert ein.get(f"/ingest/{new_value}/a?value=3", headers=LOX).status_code == 200
    raw = ein.get("/api/broker").text + ein.get(f"/api/broker/{q['id']}").text + ein.get("/api/status").text
    saved = sql("SELECT key_hash FROM broker")[0][0]
    assert s not in raw and new_value not in raw and saved not in raw and "key_hash" not in raw
    assert new_value not in saved and len(saved) == 64


def test_foreign_sender_rejected(ein, monkeypatch):
    from app.api import ingest
    q = source(ein, direct=True)
    s = q["key"]
    assert ein.get(f"/ingest/{s}/a?value=1", headers={"X-Forwarded-For": "192.0.2.50"}).status_code == 403
    assert ein.get(f"/ingest/{s}/a?value=1", headers={"X-Forwarded-For": "192.0.2.7, 198.51.100.9"}).status_code == 403
    # without a trusted proxy X-Forwarded-For does not count (forgery)
    monkeypatch.setenv("METR_INGEST_PROXIES", "")
    assert ein.get(f"/ingest/{s}/a?value=1", headers=LOX).status_code == 403
    monkeypatch.setenv("METR_INGEST_PROXIES", "testclient")
    # network instead of a single address; disabled source
    ein.patch(f"/api/ingest/sources/{q['id']}", json={"allowed_ips": ["192.0.2.0/24"]})
    assert ein.get(f"/ingest/{s}/a?value=1", headers={"X-Forwarded-For": "192.0.2.50"}).status_code == 200
    ein.patch(f"/api/ingest/sources/{q['id']}", json={"active": False})
    assert ein.get(f"/ingest/{s}/a?value=2", headers=LOX).status_code == 403
    assert ein.patch(f"/api/ingest/sources/{q['id']}", json={"allowed_ips": ["kein-network"]}).status_code == 422
    assert values("a") == [1.0]


def test_rate_limit_per_source(ein):
    a = source(ein, direct=True, rate_per_minute=3)["key"]
    b = source(ein, direct=True, rate_per_minute=3)["key"]
    codes = [ein.get(f"/ingest/{a}/x?value={i}", headers=LOX).status_code for i in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    assert ein.get(f"/ingest/{b}/y?value=1", headers=LOX).status_code == 200, "limit applies per source"


def test_pause_pattern_and_counter(ein):
    q = source(ein)
    s = q["key"]
    ein.post("/api/selection", json={"broker_id": q["id"], "pattern": "counter/#"})
    assert ein.get(f"/ingest/{s}/counter/electricity?value=10", headers=LOX).status_code == 200
    rid = sql("SELECT id FROM series WHERE topic='counter/electricity'")[0][0]
    ein.patch(f"/api/series/{rid}", json={"kind": "counter"})
    for v in (12, 5, 6):   # reset to 5 is only confirmed as a reset by the following value 6 (like the collector)
        ein.get(f"/ingest/{s}/counter/electricity?value={v}", headers=LOX)
    assert sql("SELECT value, delta FROM reading WHERE series_id=%s ORDER BY time", (rid,)) == [(10.0, None), (12.0, 2.0), (5.0, 5.0), (6.0, 1.0)]
    # directly: new names record immediately; a paused selection stays paused and is not created again
    ein.patch(f"/api/ingest/sources/{q['id']}", json={"direct": True})
    assert ein.get(f"/ingest/{s}/newValue/value?value=1", headers=LOX).status_code == 200
    aid = [a for a in ein.get("/api/selection").json() if a["pattern"] == "newValue/value"][0]["id"]
    ein.patch(f"/api/selection/{aid}", json={"active": False})
    r = ein.get(f"/ingest/{s}/newValue/value?value=2", headers=LOX)
    assert r.status_code == 202 and r.text == "OK paused"
    assert values("newValue/value") == [1.0]
    assert sum(1 for a in ein.get("/api/selection").json() if a["pattern"] == "newValue/value") == 1


def test_http_source_has_no_mqtt_fields(ein):
    q = source(ein)
    assert ein.patch(f"/api/broker/{q['id']}", json={"host": "1.2.3.4"}).status_code == 422
    assert ein.patch(f"/api/broker/{q['id']}", json={"name": "Lox"}).json()["name"] == "Lox"
    assert ein.delete(f"/api/broker/{q['id']}").status_code == 204
    assert sql("SELECT count(*) FROM ingest_name")[0][0] == 0


def test_collector_does_not_connect_http_source(collector, api):
    import json
    import urllib.request
    q = source(api)
    time.sleep(3)
    st = json.loads(urllib.request.urlopen(os.environ["METR_COLLECTOR_URL"] + "/status", timeout=3).read())
    assert str(q["id"]) not in st["brokers"]
    assert api.get(f"/api/broker/{q['id']}").json()["status"] == "ready"


def test_key_never_in_access_log(fresh, tmp_path):
    """Real uvicorn with access log: path with key appears only masked."""
    port = free_port()
    env = dict(os.environ, METR_DB_URL=DB_URL, METR_APPLY_SCHEMA="0", METR_COLLECTOR_URL="http://127.0.0.1:9",
               METR_INGEST_PROXIES="127.0.0.1")
    log_file = tmp_path / "api.log"
    with open(log_file, "ab") as log:
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", str(port)],
                             cwd=PROJECT, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            url = f"http://127.0.0.1:{port}"
            wait(lambda: httpx.get(url + "/api/broker", timeout=3).status_code == 200, 30, 0.3, "API started")
            s = httpx.post(url + "/api/ingest/sources", json={"name": "Lox", "direct": True}).json()["key"]
            assert httpx.get(f"{url}/ingest/{s}/a/b?value=1", headers=LOX).status_code == 200
            assert httpx.post(f"{url}/ingest/{s}/a/b", content="2", headers=LOX).status_code == 200
            assert httpx.get(f"{url}/ingest/{s}/a/b?value=1", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 403
            assert httpx.get(f"{url}/ingest/{s[::-1]}/a/b?value=1").status_code == 401
            time.sleep(0.5)
        finally:
            p.terminate()
            p.wait(10)
    text = log_file.read_text()
    print(text[-800:])
    assert text.count("/ingest/***/a/b") >= 4, text
    assert s not in text and s[::-1] not in text
    assert '"POST /api/ingest/sources HTTP' in text, "management path stays readable"


def test_proxy_as_network_docker_gateway():
    """In the container the tunnel arrives via the Docker gateway: proxy list takes networks, X-Forwarded-For only from there."""
    from types import SimpleNamespace
    from app.api import ingest
    previous = os.environ.get("METR_INGEST_PROXIES")
    try:
        os.environ["METR_INGEST_PROXIES"] = "172.16.0.0/12"
        request = lambda peer, xff: SimpleNamespace(client=SimpleNamespace(host=peer), headers={"x-forwarded-for": xff})
        assert ingest.sender(request("172.18.0.1", "192.0.2.7")) == "192.0.2.7"
        assert ingest.sender(request("198.51.100.5", "192.0.2.7")) == "198.51.100.5"
        assert ingest.sender(request("172.18.0.1", "1.2.3.4, 192.0.2.7")) == "192.0.2.7"   # rightmost entry counts
    finally:
        if previous is None:
            os.environ.pop("METR_INGEST_PROXIES", None)
        else:
            os.environ["METR_INGEST_PROXIES"] = previous
    assert ingest.read_value("1e999") is None and ingest.read_value("21.5 °C") == ("number", 21.5, "°C")
    assert ingest.read_value("-3,25") == ("number", -3.25, "") and ingest.read_value("aus") == ("state", 0.0, "")


def test_counter_outlier_via_http_no_phantom_consumption(ein):
    """Sequence 1000 -> 0 -> 1000: the dip is an outlier (discarded, counted), not a consumption of 1000."""
    from app.api import ingest
    q = source(ein)
    s = q["key"]
    ein.post("/api/selection", json={"broker_id": q["id"], "pattern": "z/http", "kind": "counter"})
    before = ingest.discarded
    for v in (1000, 0, 1000, 1003):
        assert ein.get(f"/ingest/{s}/z/http?value={v}", headers=LOX).status_code == 200
    rid = sql("SELECT id FROM series WHERE topic='z/http'")[0][0]
    assert sql("SELECT value, delta FROM reading WHERE series_id=%s ORDER BY time", (rid,)) == [(1000.0, None), (1000.0, 0.0), (1003.0, 3.0)]
    assert ingest.discarded == before + 1
