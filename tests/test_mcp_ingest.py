"""Agent tools and HTTP input together: an agent finds the names of an
HTTP source, records them, waits for new names and ends only its own recordings. The role
agent_writer sees only id, name, aktiv, typ on the source – never the key hash or allowed addresses."""
import json
import threading

import psycopg
import pytest

from conftest import sql, wait
from test_mcp import mcp  # noqa: F401 (fixture)
from test_mcp_write import PURPOSE, as_agent, m  # noqa: F401 (fixture)

LOX = {"X-Forwarded-For": "192.0.2.7"}      # as set by a reverse proxy


@pytest.fixture
def ein(m, monkeypatch):  # noqa: F811
    """MCP plus HTTP input; the TestClient counts as a proxy, the sender comes from X-Forwarded-For."""
    from app.api import ingest
    monkeypatch.setenv("METR_INGEST_PROXIES", "testclient")
    ingest.bucket.buckets.clear()
    r = m.post("/api/ingest/sources", json={"name": "Miniserver"})
    assert r.status_code == 201, r.text
    q = r.json()
    m.source, m.key = q, q["key"]
    m.hash = ingest.hash_of(q["key"])
    alt = m.w

    def tool(_tool, **args):        # in addition: neither key nor hash in any response
        res = alt(_tool, **args)
        raw = json.dumps(res, ensure_ascii=False)
        assert m.key not in raw and m.hash not in raw and "key" not in raw and "allowed_ips" not in raw
        return res
    m.w = tool
    return m


def send(m, name, value):
    r = m.get(f"/ingest/{m.key}/{name}?value={value}", headers=LOX)
    assert r.status_code in (200, 202), r.text
    return r.text


def values(name):
    return [w for (w,) in sql("SELECT m.value FROM reading m JOIN series r ON r.id=m.series_id WHERE r.topic=%s "
                              "ORDER BY m.time", (name,))]


def test_agent_finds_and_records_http_names(ein):
    assert send(ein, "heating/flow", "21.5") == "OK candidate"
    # Source by name; the collector does not know HTTP sources, the names come from ingest_name
    r = ein.w("browse_topics", source="miniserver")
    assert r["broker"] == {"id": ein.source["id"], "name": "Miniserver", "type": "http"} and r["source"] == "http-ingest"
    t = r["topics"][0]
    assert (r["count"], t["topic"], t["last_value"], t["type"]) == (1, "heating/flow", "21.5", "number")
    assert t["first_seen"].endswith(("+01:00", "+02:00")) and t["recording"] == []
    assert "agent/<purpose>/<größe>" in r["hint"]
    # same source via broker_id
    assert ein.w("browse_topics", broker_id=ein.source["id"])["count"] == 1

    s = ein.w("start_recording", agent="heizungsanalyse", topic="heating/flow", purpose=PURPOSE,
              source="Miniserver", unit="°C")
    assert s["new_value"] is True and s["broker"]["type"] == "http" and s["created_by"] == "agent/heizungsanalyse"
    assert s["metadata"]["applied"] == {"unit": "°C"}
    assert send(ein, "heating/flow", "22,75") == "OK recorded"
    assert values("heating/flow") == [22.75]
    assert sql("SELECT created_by, purpose FROM series WHERE id=%s", (s["series_id"],))[0] == ("agent/heizungsanalyse", PURPOSE)
    # Idempotent and visible in the tree
    assert ein.w("start_recording", agent="heizungsanalyse", topic="heating/flow", purpose=PURPOSE,
                 source="Miniserver")["new_value"] is False
    a = ein.w("browse_topics", source="Miniserver", text="flow")["topics"][0]["recording"]
    assert a == [{"series_id": s["series_id"], "field": "", "name": "heating/flow", "created_by": "agent/heizungsanalyse",
                  "running": True}]
    # the read tool sees the series with source_type http
    meta = ein.w("search_series", text="flow")["seriesList"][0]
    assert meta["source_type"] == "http" and meta["created_by"] == "agent/heizungsanalyse"

    # Ending via quelle/topic: afterwards only a candidate again, the stored value stays
    b = ein.w("stop_recording", agent="heizungsanalyse", topic="heating/flow", source="Miniserver")
    assert b["ended"] is True and b["series_ids"] == [s["series_id"]]
    assert send(ein, "heating/flow", "23") == "OK candidate"
    assert values("heating/flow") == [22.75]


def test_http_source_inputs_and_default_source(ein):
    f = ein.w("start_recording", agent="x1", topic="heating/flow", purpose=PURPOSE, source="Miniserver", field="temp")
    assert "kein field" in f["error"]
    f = ein.w("start_recording", agent="x1", topic="a b", purpose=PURPOSE, source="Miniserver")
    assert "HTTP-Quelle: Name" in f["error"]
    assert "nicht gefunden" in ein.w("browse_topics", source="gibtsnicht")["error"]
    # Never sent yet: the recording waits for the first value
    s = ein.w("start_recording", agent="x1", topic="agent/test/newValue", purpose=PURPOSE, source="Miniserver")
    assert s["new_value"] and "Name noch nicht gesendet" in s["hints"][0]
    assert send(ein, "agent/test/newValue", "5") == "OK recorded" and values("agent/test/newValue") == [5.0]
    # Without a source the first active MQTT broker applies, even if the HTTP source has the smaller id
    mqtt = sql("INSERT INTO broker (name, host, port) VALUES ('Test', '127.0.0.1', 1) RETURNING id")[0][0]
    assert mqtt > ein.source["id"]
    assert ein.w("browse_topics")["broker"] == {"id": mqtt, "name": "Test", "type": "mqtt"}
    # Ambiguous name: require broker_id
    sql("INSERT INTO broker (name, host, port) VALUES ('Miniserver', '127.0.0.1', 2)", fetch=False)
    assert "mehrdeutig" in ein.w("browse_topics", source="Miniserver")["error"]


def test_wait_for_topic_http_names(ein):
    from fastapi.testclient import TestClient
    from app.api.main import app
    send(ein, "agent/test/alt", "1")
    nothing = ein.w("wait_for_topic", topic="agent/test/gibtsnicht", seconds=1, source="Miniserver")
    assert nothing["found"] is False and nothing["broker"]["type"] == "http"

    def later():   # second client in its own thread, like the Miniserver from outside
        TestClient(app).get(f"/ingest/{ein.key}/agent/test/newValue?value=7.25", headers=LOX)
    threading.Timer(2.0, later).start()
    r = ein.w("wait_for_topic", prefix="agent/test/", seconds=20, source="Miniserver")
    assert r["found"] is True and [t["topic"] for t in r["topics"]] == ["agent/test/newValue"]
    assert r["topics"][0]["last_value"] == "7.25" and 1 <= r["waited_seconds"] < 20 and r["source"] == "http-ingest"
    immediate = ein.w("wait_for_topic", topic="agent/test/alt", seconds=20, source="Miniserver")
    assert immediate["found"] is True and immediate["waited_seconds"] < 2


def test_role_sees_no_key_hash(ein):
    send(ein, "heating/flow", "21.5")
    with as_agent() as c:
        assert c.execute("SELECT id, name, active, type FROM broker").fetchall() == [(ein.source["id"], "Miniserver", True, "http")]
        assert c.execute("SELECT broker_id, name, last_value FROM ingest_name").fetchall() == \
            [(ein.source["id"], "heating/flow", "21.5")]
        for stmt in ("SELECT key_hash FROM broker", "SELECT * FROM broker", "SELECT allowed_ips FROM broker",
                     "SELECT key_renewed FROM broker", "SELECT host FROM broker",
                     "UPDATE broker SET key_hash='x'", "UPDATE broker SET direct=true",
                     "INSERT INTO ingest_name (broker_id, name) VALUES (1, 'x')", "UPDATE ingest_name SET last_value='9'",
                     "DELETE FROM ingest_name"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt)
    assert sql("SELECT key_hash FROM broker WHERE id=%s", (ein.source["id"],))[0][0] == ein.hash
    assert sql("SELECT count(*) FROM ingest_name")[0][0] == 1
    # Column rights are stored this way in the catalog: on broker exactly id, name, active, type
    columns = {r[0] for r in sql("SELECT column_name FROM information_schema.column_privileges WHERE grantee='agent_writer' "
                                 "AND table_name='broker' AND privilege_type='SELECT'")}
    assert columns == {"id", "name", "active", "type"}
