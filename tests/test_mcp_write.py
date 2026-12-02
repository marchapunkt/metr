"""Writing MCP tools: one case per tool plus the counter-checks
(user metadata stays, foreign selection stays, no delete tool, rights of the role agent_writer)."""
import json
import threading
import time
from datetime import datetime, timezone

import psycopg
import pytest

from conftest import MQTT_HOST, MQTT_PORT, sql, wait
from test_mcp import BROKER_PW, READER_PW, mcp  # noqa: F401 (fixture)

AGENT_PW = "agent-secret-2468"
PURPOSE = "Testanalyse Heizkurve"
WRITING = {"browse_topics", "start_recording", "stop_recording", "set_metadata",
              "create_chart", "wait_for_topic"}
READING = {"search_series", "query_values", "correlate", "compare_periods", "find_anomalies", "calculate_cost"}


@pytest.fixture
def m(mcp, monkeypatch):  # noqa: F811
    from app import db
    monkeypatch.setenv("METR_AGENT_PASSWORD", AGENT_PW)
    db.apply(READER_PW, AGENT_PW)
    def tool(_tool, **args):   # own parameter name: tools themselves have an argument "name"
        response = mcp.rpc("tools/call", {"name": _tool, "arguments": args})
        raw = json.dumps(response, ensure_ascii=False)
        assert AGENT_PW not in raw and READER_PW not in raw and BROKER_PW not in raw and "password_enc" not in raw
        res = response["result"]
        assert not res.get("isError"), raw
        return res.get("structuredContent") or json.loads(res["content"][0]["text"])
    mcp.w = tool
    return mcp


@pytest.fixture
def broker():
    return sql("INSERT INTO broker (name, host, port) VALUES ('Test', %s, %s) RETURNING id", (MQTT_HOST, MQTT_PORT))[0][0]


@pytest.fixture
def live(m, broker, collector, pub):
    """MCP with a running collector on the test broker; waits until the subscription is in place."""
    def da():
        pub("sync/probe", "1")
        return any(t["topic"] == "sync/probe" for t in m.w("browse_topics", prefix="sync/").get("topics", []))
    wait(da, 25, 0.5, "collector subscription")
    return m


def as_agent():
    from app import mcp_write
    return psycopg.connect(mcp_write.agent_url(), autocommit=True)


# ---------- Tool list ----------
def test_tool_list_without_delete(m):
    tools = m.rpc("tools/list")["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == READING | WRITING
    assert not [n for n in names if any(x in n for x in ("loesch", "lösch", "delete", "entfern", "drop"))]
    desc = {t["name"]: t["description"] for t in tools}
    assert "loxone/agent/<purpose>/<quantity>" in desc["start_recording"]
    assert "only the user can delete" in desc["stop_recording"]
    assert "user" in desc["set_metadata"] and "link" in desc["create_chart"]
    instructions = m.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "t", "version": "1"}})["result"]["instructions"]
    assert "start_recording" in instructions and "There is no delete" in instructions


def test_without_agent_password_clear_message(m, monkeypatch, broker):
    monkeypatch.delenv("METR_AGENT_PASSWORD")
    r = m.w("start_recording", agent="testagent", topic="a/b", purpose=PURPOSE)
    assert "nicht eingerichtet" in r["error"]


# ---------- browse_topics, wait_for_topic ----------
def test_browse_topics(live, pub):
    pub("loxone/agent/heizkurve/flow", "41.5")
    pub("ems/boiler", json.dumps({"curflowtemp": 48.2, "mode": "auto"}))
    pub("text/notice", "Hello")
    wait(lambda: live.w("browse_topics", prefix="text/")["count"] == 1, 10, 0.3, "topics in the tree")
    r = live.w("browse_topics", prefix="loxone/agent/")
    assert r["count"] == 1 and r["source"] == "collector" and r["timezone"] == "Europe/Berlin"
    t = r["topics"][0]
    assert (t["topic"], t["last_value"], t["type"]) == ("loxone/agent/heizkurve/flow", "41.5", "number")
    assert t["first_seen"].endswith(("+01:00", "+02:00")) and t["recording"] == []
    j = live.w("browse_topics", text="curflowtemp")["topics"]
    assert len(j) == 1 and j[0]["type"] == "json" and j[0]["json_fields"]["curflowtemp"] == "48.2"
    assert "loxone/agent/<purpose>/<größe>" in r["hint"]
    future = datetime.now(timezone.utc).replace(year=2099).isoformat()
    assert live.w("browse_topics", only_new_since=future)["count"] == 0
    assert "error" in live.w("browse_topics", broker_id=9999)


def test_wait_for_topic(live, pub):
    t0 = time.monotonic()
    nothing = live.w("wait_for_topic", topic="loxone/agent/test/gibtsnicht", seconds=2)
    assert nothing["found"] is False and nothing["waited_seconds"] >= 2 and time.monotonic() - t0 < 8
    pub("loxone/agent/test/alt", "1")
    wait(lambda: live.w("browse_topics", prefix="loxone/agent/test/")["count"] == 1, 10, 0.3, "old topic")
    time.sleep(1.0)
    threading.Timer(2.0, lambda: pub("loxone/agent/test/newValue", "7.25")).start()
    r = live.w("wait_for_topic", prefix="loxone/agent/test/", seconds=20)
    # only the new topic counts (first seen after the call began), the old one does not
    assert r["found"] is True and [t["topic"] for t in r["topics"]] == ["loxone/agent/test/newValue"]
    assert 1 <= r["waited_seconds"] < 20 and r["topics"][0]["last_value"] == "7.25"
    immediate = live.w("wait_for_topic", topic="loxone/agent/test/alt", seconds=20)
    assert immediate["found"] is True and immediate["waited_seconds"] < 2
    assert "error" in live.w("wait_for_topic", topic="a", prefix="b")


# ---------- start_recording ----------
def test_start_recording_idempotent_labelled_and_records(live, pub):
    pub("loxone/agent/heizkurve/flow", "40.0")
    wait(lambda: live.w("browse_topics", prefix="loxone/agent/")["count"] == 1, 10, 0.3, "topic")
    r = live.w("start_recording", agent="TestAgent", topic="loxone/agent/heizkurve/flow", purpose=PURPOSE,
               unit="°C", room="BoilerRoom")
    assert r["new_value"] is True and r["created_by"] == "agent/testagent" and r["metadata"]["applied"] == {"unit": "°C", "room": "BoilerRoom"}
    assert sql("SELECT created_by, purpose FROM selection WHERE id=%s", (r["selection_id"],))[0] == ("agent/testagent", PURPOSE)
    assert sql("SELECT created_by, purpose, unit, meta_agent FROM series WHERE id=%s", (r["series_id"],))[0] == \
        ("agent/testagent", PURPOSE, "°C", ["room", "unit"])
    noch = live.w("start_recording", agent="testagent", topic="loxone/agent/heizkurve/flow", purpose=PURPOSE)
    assert (noch["new_value"], noch["selection_id"], noch["series_id"]) == (False, r["selection_id"], r["series_id"])
    assert sql("SELECT count(*) FROM selection")[0][0] == 1
    # the collector records the new values
    wait(lambda: (pub("loxone/agent/heizkurve/flow", "41.25") or True) and
          sql("SELECT count(*) FROM reading WHERE series_id=%s", (r["series_id"],))[0][0] >= 1, 15, 0.5, "values stored")
    assert sql("SELECT kind FROM event WHERE kind='agent_recording'")
    # read tools show the marking
    s = live.w("search_series", text="flow")["seriesList"][0]
    assert (s["created_by"], s["purpose"], s["unit"]) == ("agent/testagent", PURPOSE, "°C")


def test_start_recording_checks_inputs(live, pub):
    pub("ems/boiler", json.dumps({"curflowtemp": 48.2}))
    pub("text/notice", "Hello")
    wait(lambda: live.w("browse_topics", text="boiler")["count"] == 1 and
          live.w("browse_topics", text="notice")["count"] == 1, 10, 0.3, "topics")
    f = lambda **kw: live.w("start_recording", **{"agent": "testagent", "purpose": PURPOSE, **kw}).get("error", "")  # noqa: E731
    assert "curflowtemp" in f(topic="ems/boiler")                     # JSON without a field: the fields are named
    assert "Text" in f(topic="text/notice")
    assert "Muster" in f(topic="loxone/+/flow") and "Muster" in f(topic="loxone/#")
    assert "agent" in f(topic="a/b", agent="Böser Name!")
    assert "purpose" in live.w("start_recording", agent="testagent", topic="a/b", purpose="")["error"]
    ok = live.w("start_recording", agent="testagent", topic="ems/boiler", field="curflowtemp", purpose=PURPOSE)
    assert ok["new_value"] is True and not ok["hints"]
    later = live.w("start_recording", agent="testagent", topic="loxone/agent/kommt/noch", purpose=PURPOSE)
    assert later["new_value"] is True and "noch nicht gesehen" in later["hints"][0]


# ---------- stop_recording ----------
def test_stop_only_own_values_stay(m, broker):
    user = m.post("/api/selection", json={"broker_id": broker, "pattern": "user/topic"}).json()
    another = m.w("start_recording", agent="another", topic="x/another", purpose=PURPOSE)
    custom = m.w("start_recording", agent="testagent", topic="x/custom", purpose=PURPOSE)
    sql("INSERT INTO reading (series_id, time, value) VALUES (%s, now(), 1.5)", (custom["series_id"],), fetch=False)
    assert "user angelegt" in m.w("stop_recording", agent="testagent", selection_id=user["id"])["error"]
    assert "agent/another" in m.w("stop_recording", agent="testagent", topic="x/another")["error"]
    assert sql("SELECT count(*) FROM selection")[0][0] == 3                     # nothing ended
    r = m.w("stop_recording", agent="testagent", selection_id=custom["selection_id"])
    assert r["ended"] is True and r["series_ids"] == [custom["series_id"]]
    assert sql("SELECT count(*) FROM selection")[0][0] == 2
    assert sql("SELECT count(*) FROM reading WHERE series_id=%s", (custom["series_id"],))[0][0] == 1   # values stay
    assert m.get(f"/api/series/{custom['series_id']}").json()["ended"] is True
    assert "Keine solche" in m.w("stop_recording", agent="testagent", selection_id=custom["selection_id"])["error"]
    assert another["new_value"]


# ---------- set_metadata ----------
def test_user_metadata_stays(m, broker):
    rid = m.w("start_recording", agent="testagent", topic="house/bad/temp", purpose=PURPOSE)["series_id"]
    # the user sets unit and room in the UI
    assert m.patch(f"/api/series/{rid}", json={"unit": "K", "room": "Basement"}).status_code == 200
    r = m.w("set_metadata", agent="testagent", series_id=rid, unit="°C", room="Bad", description="Badtemperatur",
            tags=["climate"])
    assert r["applied"] == {"description": "Badtemperatur", "tags": ["climate"]}
    assert set(r["rejected"]) == {"unit", "room"} and "Nutzer" in r["rejected"]["unit"]
    assert sql("SELECT unit, room, description, meta_agent, meta_manual FROM series WHERE id=%s", (rid,))[0] == \
        ("K", "Basement", "Badtemperatur", ["description", "tags"], ["room", "unit"])
    # an agent field may be corrected by the same or another agent ...
    assert m.w("set_metadata", agent="zweiter", series_id=rid, description="Bad, Decke")["applied"] == {"description": "Bad, Decke"}
    # ... until the user changes it: then it belongs to the user
    m.patch(f"/api/series/{rid}", json={"description": "Bad (Nutzer)"})
    to = m.get(f"/api/series/{rid}").json()
    assert "description" not in to["meta_agent"] and to["meta_agent"] == ["tags"]
    assert "description" in m.w("set_metadata", agent="testagent", series_id=rid, description="x")["rejected"]
    # A field that was already set before the marking (not automatic, not by the agent) stays as well
    sql("UPDATE series SET name='Bad alt' WHERE id=%s", (rid,), fetch=False)
    assert "schon belegt" in m.w("set_metadata", agent="testagent", series_id=rid, name="Neu")["rejected"]["name"]
    assert "error" in m.w("set_metadata", agent="testagent", series_id=rid)
    assert "error" in m.w("set_metadata", agent="testagent", series_id=99999, unit="W")


def test_database_locks_users_fields_even_without_tool(m, broker):
    rid = m.w("start_recording", agent="testagent", topic="house/hallway/temp", purpose=PURPOSE)["series_id"]
    m.patch(f"/api/series/{rid}", json={"unit": "K"})
    with as_agent() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="set by the user"):
            c.execute("UPDATE series SET unit='°C' WHERE id=%s", (rid,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE series SET meta_manual='{}' WHERE id=%s", (rid,))
        c.execute("UPDATE series SET description='allowed' WHERE id=%s", (rid,))
    assert sql("SELECT unit, description FROM series WHERE id=%s", (rid,))[0] == ("K", "allowed")


# ---------- Rights of the role ----------
def test_role_agent_writer_has_only_the_needed_rights(m, broker):
    user = m.post("/api/selection", json={"broker_id": broker, "pattern": "user/x"}).json()
    sql("INSERT INTO reading (series_id, time, value) VALUES (%s, now(), 2)", (user["series_id"],), fetch=False)
    m.post("/api/dashboards", json={"name": "Nutzer", "layout": {"tiles": []}})
    with as_agent() as c:
        for stmt in ("DELETE FROM reading", "DELETE FROM series", "DELETE FROM dashboard", "DELETE FROM broker",
                     "INSERT INTO reading (series_id, time, value) VALUES (1, now(), 1)", "TRUNCATE selection",
                     "SELECT password_enc FROM broker", "SELECT host FROM broker", "SELECT * FROM event",
                     "UPDATE selection SET active=false", "UPDATE dashboard SET name='x'", "CREATE TABLE evil (a int)",
                     "INSERT INTO selection (broker_id, pattern, created_by) VALUES (1, 'y', 'user')"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt)
        # Row rule: the user's selection cannot be deleted by the role (0 rows), it stays
        assert c.execute("DELETE FROM selection WHERE id=%s", (user["id"],)).rowcount == 0
    assert sql("SELECT count(*) FROM selection WHERE id=%s", (user["id"],))[0][0] == 1
    assert sql("SELECT count(*) FROM reading")[0][0] == 1


def test_schema_and_roles_idempotent(m):
    from app import db
    for _ in range(2):
        db.apply(READER_PW, AGENT_PW)
    assert sql("SELECT count(*) FROM pg_policies WHERE tablename='selection'")[0][0] == 3
    assert sql("SELECT rolcanlogin FROM pg_roles WHERE rolname='agent_writer'")[0][0] is True


# ---------- create_chart ----------
def test_create_chart_axes_link_idempotent(m, broker):
    rid = {}
    for n, (topic, unit) in enumerate((("t/flow", "°C"), ("t/return_flow", "°C"), ("t/valve", "%"), ("t/power", "W"))):
        rid[topic] = m.w("start_recording", agent="testagent", topic=topic, purpose=PURPOSE, unit=unit)["series_id"]
    d = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Heizkurve",
            series_list=[rid["t/flow"], rid["t/valve"], rid["t/return_flow"]], range="7d")
    assert d["new_value"] is True and d["dashboard"] == "Agent testagent"
    assert d["link"] == f"https://statistics.example:3563/#/dashboard/{d['dashboard_id']}?range=7d"
    assert d["axes"] == {"°C": "left", "%": "right"}
    assert [x["series_id"] for x in d["seriesList"]] == [rid["t/flow"], rid["t/valve"], rid["t/return_flow"]] and all(x["alias"] for x in d["seriesList"])
    dash = next(x for x in m.get("/api/dashboards").json() if x["id"] == d["dashboard_id"])
    assert (dash["created_by"], dash["purpose"]) == ("agent/testagent", PURPOSE)
    k = dash["layout"]["tiles"][0]
    assert [(r["seriesId"], r["axis"]) for r in k["seriesList"]] == [(str(rid["t/flow"]), "left"), (str(rid["t/valve"]), "right"),
                                                                 (str(rid["t/return_flow"]), "left")]
    assert k["createdBy"] == "agent/testagent" and k["purpose"] == PURPOSE and k["wide"] is True
    # same request: nothing new; second chart: same agent dashboard
    equal = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Heizkurve",
                 series_list=[rid["t/return_flow"], rid["t/flow"], rid["t/valve"]])
    assert equal["new_value"] is False and equal["tile_id"] == d["tile_id"]
    two = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Leistung", series_list=[rid["t/power"]])
    assert two["dashboard_id"] == d["dashboard_id"]
    assert len(m.get("/api/dashboards").json()) == 1
    # Checks: three units, unknown series, period, empty list
    assert "Einheiten" in m.w("create_chart", agent="testagent", purpose=PURPOSE, title="x",
                              series_list=[rid["t/flow"], rid["t/valve"], rid["t/power"]])["error"]
    assert "nicht gefunden" in m.w("create_chart", agent="testagent", purpose=PURPOSE, title="x", series_list=[99999])["error"]
    assert "range" in m.w("create_chart", agent="testagent", purpose=PURPOSE, title="x", series_list=[rid["t/flow"]], range="3d")["error"]
    tag = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Heute", series_list=[rid["t/flow"]], range="day")
    assert tag["new_value"] is True and tag["link"].endswith(f"/#/dashboard/{tag['dashboard_id']}?range=day")
    assert "error" in m.w("create_chart", agent="testagent", purpose=PURPOSE, title="x", series_list=[])


def test_create_chart_long_ranges_free_and_comparison(m, broker):
    """Period extension: woche, monat, jahr, 30d, 365d, frei with von/bis, comparison fixed or as in the dashboard."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Europe/Berlin")).date()
    rid = m.w("start_recording", agent="testagent", topic="z/one", purpose=PURPOSE, unit="°C")["series_id"]
    basis = "https://statistics.example:3563/#/dashboard/"
    for z in ("week", "month", "year", "30d", "365d"):
        d = m.w("create_chart", agent="testagent", purpose=PURPOSE, title=f"Zeitraum {z}", series_list=[rid], range=z)
        assert d["new_value"] is True and d["link"] == f"{basis}{d['dashboard_id']}?range={z}", d
    f = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Frei", series_list=[rid], range="free",
            start="2026-11-01", end="2026-11-15", comparison="previous_week")
    assert f["link"] == f"{basis}{f['dashboard_id']}?range=free&start=2026-11-01&end=2026-11-15&comparison=previous_week", f
    k = next(x for x in m.get("/api/dashboards").json()[0]["layout"]["tiles"] if x["title"] == "Frei")
    assert k["comparison"] == "previous_week"                       # stored fixed for this tile
    mo = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="October", series_list=[rid], range="month", start="2026-10-15", comparison=True)
    assert mo["link"].endswith("?range=month&start=2026-10-15")   # true: as chosen in the dashboard (default previous day, omitted)
    assert next(x for x in m.get("/api/dashboards").json()[0]["layout"]["tiles"] if x["title"] == "October")["comparison"] is True
    vj = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Jahr gegen Vorjahr", series_list=[rid], range="year", comparison="previous_year")
    assert vj["link"].endswith("?range=year&comparison=previous_year")
    # Checks
    error = lambda **kw: m.w("create_chart", agent="testagent", purpose=PURPOSE, title="x", series_list=[rid], **kw)["error"]
    assert "start und end" in error(range="free", start="2026-11-01")
    assert "JJJJ-MM-TT" in error(range="free", start="01.11.2026", end="2026-11-15")
    assert "nach end" in error(range="free", start="2026-11-15", end="2026-11-01")
    assert "Zukunft" in error(range="free", start=str(today), end=str(today.replace(year=today.year + 1)))
    assert "nur mit range free" in error(range="30d", start="2026-11-01")
    assert "nur mit range free" in error(range="month", end="2026-11-30")
    assert "comparison" in error(range="month", comparison="yesterday")
    assert "JJJJ-MM-TT" in error(range="free", start="2027-02-29", end="2027-03-01")   # not a leap year
    # the description names the new values
    tool = next(t for t in m.rpc("tools/list")["result"]["tools"] if t["name"] == "create_chart")
    assert "365d" in tool["description"] and "previous_year" in tool["description"] and {"start", "end"} <= set(tool["inputSchema"]["properties"])


def test_chart_in_users_dashboard_keeps_its_tiles(m, broker):
    rid = m.w("start_recording", agent="testagent", topic="t/a", purpose=PURPOSE)["series_id"]
    user = {"tiles": [{"id": "k1", "title": "Nutzer", "seriesList": [], "comparison": False, "wide": False}], "custom": 1}
    did = m.post("/api/dashboards", json={"name": "Nutzers", "layout": user}).json()["id"]
    d = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Agent", series_list=[rid], dashboard_id=did)
    dash = next(x for x in m.get("/api/dashboards").json() if x["id"] == did)
    assert d["dashboard_id"] == did and dash["created_by"] == "user"
    assert dash["layout"]["tiles"][0] == user["tiles"][0] and dash["layout"]["custom"] == 1
    assert [k["title"] for k in dash["layout"]["tiles"]] == ["Nutzer", "Agent"]
    assert "nicht gefunden" in m.w("create_chart", agent="testagent", purpose=PURPOSE, title="x", series_list=[rid],
                                   dashboard_id=9999)["error"]


# ---------- Line color per series (palette, not theme) ----------
def test_color_of_the_series_user_before_agent(m, broker):
    rid = m.w("start_recording", agent="testagent", topic="house/kitchen/temp", purpose=PURPOSE)["series_id"]
    assert m.get(f"/api/series/{rid}").json()["color"] is None                      # automatic
    # The agent may set a palette color (name or hex), no foreign one
    assert m.w("set_metadata", agent="testagent", series_id=rid, color="green")["applied"] == {"color": "#4fe39a"}
    assert "Palette" in m.w("set_metadata", agent="testagent", series_id=rid, color="#123456")["error"]
    # The user picks a color: it belongs to the user, the agent no longer changes it (tool and database)
    assert m.patch(f"/api/series/{rid}", json={"color": "pink"}).json()["color"] == "#ff7a93"
    assert m.patch(f"/api/series/{rid}", json={"color": "purple"}).status_code == 422
    assert "color" in m.w("set_metadata", agent="testagent", series_id=rid, color="blue")["rejected"]
    with as_agent() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE series SET color='#7db4ff' WHERE id=%s", (rid,))
    assert sql("SELECT color, meta_manual FROM series WHERE id=%s", (rid,))[0] == ("#ff7a93", ["color"])
    # Automatic: color removed and free again
    assert m.patch(f"/api/series/{rid}", json={"color": "auto"}).json()["color"] is None
    assert sql("SELECT meta_manual FROM series WHERE id=%s", (rid,))[0][0] == []
    d = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Küche", series_list=[rid], colors=["darkblue"])
    assert d["colors"] == {str(rid): "applied"} and m.get(f"/api/series/{rid}").json()["color"] == "#1d4ed8"
    assert "error" in m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Küche 2", series_list=[rid], colors=["neon"])


def test_palette_same_in_python_and_ui():
    import pathlib
    import re
    from app import colors
    ts = (pathlib.Path(__file__).resolve().parents[1] / "web" / "src" / "color.ts").read_text()
    pairs = re.findall(r'\{ id: "(\w+)", hex: "(#[0-9a-f]{6})"', ts)
    assert dict(pairs) == colors.PALETTE and len(pairs) == 12
    themes = (pathlib.Path(__file__).resolve().parents[1] / "web" / "dev" / "themes-mqtt.mjs").read_text()
    assert all(f'{k}: "{v}"' in themes for k, v in colors.PALETTE.items())


# ---------- Metrics (optional for create_chart and set_metadata) ----------
def test_set_metrics_by_agent(m, broker):
    rid = [m.w("start_recording", agent="testagent", topic=f"k/{n}", purpose=PURPOSE, unit="°C")["series_id"] for n in range(3)]
    d = m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Mit Kennzahlen", series_list=[rid[0]], metrics=[rid[0], rid[1]])
    dash = next(x for x in m.get("/api/dashboards").json() if x["id"] == d["dashboard_id"])
    assert dash["layout"]["metrics"] == [str(rid[0]), str(rid[1])]
    # set_metadata adds to the agent dashboard; existing entries and order stay, no duplicates
    e = m.w("set_metadata", agent="testagent", series_id=rid[2], metrics=[rid[2], rid[0]])
    assert e["metrics"]["dashboard_id"] == d["dashboard_id"] and e["metrics"]["seriesList"] == [str(rid[0]), str(rid[1]), str(rid[2])]
    assert "nicht gefunden" in m.w("set_metadata", agent="testagent", series_id=rid[2], metrics=[99999])["error"]
    assert "höchstens" in m.w("create_chart", agent="testagent", purpose=PURPOSE, title="Zu viele", series_list=[rid[0]], metrics=list(range(1, 10)))["error"]
    assert "Mindestens ein Feld" in m.w("set_metadata", agent="testagent", series_id=rid[2])["error"]


# ---------- Kind via agent: set counter, existing values re-evaluated, user takes precedence ----------
def test_set_kind_by_agent_rates_values_again(m, broker):
    from datetime import timedelta
    r = m.w("start_recording", agent="testagent", topic="pv/yieldday", purpose=PURPOSE)
    rid = r["series_id"]
    t = datetime(2026, 11, 20, 20, tzinfo=timezone.utc)
    with psycopg.connect(__import__("conftest").DB_URL, autocommit=True) as c:
        c.cursor().executemany("INSERT INTO reading (series_id, time, value) VALUES (%s,%s,%s)",
                               [(rid, t + timedelta(hours=h), v) for h, v in ((0, 3.0), (1, 3.3), (5, 0.0), (6, 0.0), (12, 1.2))])
    erg = m.w("set_metadata", agent="testagent", series_id=rid, kind="counter")
    assert erg["applied"] == {"kind": "counter"} and m.get(f"/api/series/{rid}").json()["kind"] == "counter"
    assert [d for (d,) in sql("SELECT delta FROM reading WHERE series_id=%s ORDER BY time", (rid,))] == [None, pytest.approx(0.3), 0.0, 0.0, pytest.approx(1.2)]
    assert "kind" in sql("SELECT meta_agent FROM series WHERE id=%s", (rid,))[0][0]
    assert "error" in m.w("set_metadata", agent="testagent", series_id=rid, kind="total")
    # The user picks gauge: the agent can no longer change the kind afterward (tool and database)
    m.patch(f"/api/series/{rid}", params={"wait": "true"}, json={"kind": "gauge"})
    assert "kind" in m.w("set_metadata", agent="testagent", series_id=rid, kind="counter")["rejected"]
    second = m.w("start_recording", agent="testagent", topic="pv/yieldday", purpose=PURPOSE, kind="counter")
    assert any("Nutzer gewählt" in h for h in second["hints"]) and m.get(f"/api/series/{rid}").json()["kind"] == "gauge"
    with as_agent() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="set by the user"):
            c.execute("UPDATE series SET kind='counter' WHERE id=%s", (rid,))
        for stmt in ("UPDATE series SET price_kind='fixed' WHERE id=%s", "UPDATE series SET direction='generation' WHERE id=%s",
                     "UPDATE reading SET delta=1 WHERE series_id=%s"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt, (rid,))
    # start_recording with kind on a series whose kind nobody chose: it is set
    new_value = m.w("start_recording", agent="testagent", topic="ems/burnstarts", purpose=PURPOSE)
    noch = m.w("start_recording", agent="testagent", topic="ems/burnstarts", purpose=PURPOSE, kind="counter")
    assert noch["series_id"] == new_value["series_id"] and noch["metadata"]["applied"] == {"kind": "counter"}
    assert m.get(f"/api/series/{new_value['series_id']}").json()["kind"] == "counter"
