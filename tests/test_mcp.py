"""Tests: MCP tools, analysis, read-only role. Known test data, no broker needed."""
import json
import random
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from conftest import DB_URL, sql

READER_PW = "reader-secret-4711"
BROKER_PW = "broker-secret-9999"
HEADER = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def mcp(fresh, monkeypatch):
    from fastapi.testclient import TestClient
    from app import db
    from app.api.main import app
    monkeypatch.setenv("METR_READER_PASSWORD", READER_PW)
    monkeypatch.setenv("METR_MCP_EXTRA_HOSTS", "testserver")
    db.apply(READER_PW)
    # METR_READER_DB_URL: the test container listens on 127.0.0.1 with user test; the role leser replaces user/password
    with TestClient(app) as cl:
        n = [0]

        def rpc(method, params=None):
            n[0] += 1
            r = cl.post("/mcp", headers=HEADER, json={"jsonrpc": "2.0", "id": n[0], "method": method,
                                                      "params": params or {}})
            assert r.status_code == 200, r.text
            return r.json()

        def tool(name, **args):
            response = rpc("tools/call", {"name": name, "arguments": args})
            raw = json.dumps(response, ensure_ascii=False)
            assert READER_PW not in raw and BROKER_PW not in raw and "password_enc" not in raw
            res = response["result"]
            assert not res.get("isError"), raw
            return res.get("structuredContent") or json.loads(res["content"][0]["text"])

        cl.rpc, cl.tool = rpc, tool
        yield cl


def broker_series(name, unit="°C", room="", tags=(), description="", kind="gauge", topic=None):
    bid = sql("SELECT id FROM broker LIMIT 1")
    if not bid:
        bid = sql("INSERT INTO broker (name, host, username, password_enc) VALUES ('Testbroker','192.0.2.18','user',%s) "
                  "RETURNING id", (BROKER_PW.encode(),))
    bid = bid[0][0]
    return sql("INSERT INTO series (broker_id, topic, field, name, unit, room, tags, description, kind) "
               "VALUES (%s,%s,'',%s,%s,%s,%s,%s,%s) RETURNING id",
               (bid, topic or f"test/{name}", name, unit, room, list(tags), description, kind))[0][0]


def fill(series, points):
    with psycopg.connect(DB_URL, autocommit=True) as c:
        with c.cursor() as cur:
            cur.executemany("INSERT INTO reading (series_id, time, value, delta) VALUES (%s,%s,%s,%s)",
                            [(series, t, w, d) for t, w, d in points])


def update():
    import time
    with psycopg.connect(DB_URL, autocommit=True) as c:
        for v in ("metrics_hourly", "metrics_daily"):
            for attempt in range(5):  # a Timescale background job may hold a lock at the same time
                try:
                    c.execute(f"CALL refresh_continuous_aggregate('{v}', NULL, NULL)")
                    break
                except (psycopg.errors.LockNotAvailable, psycopg.errors.InternalError_):
                    if attempt == 4:
                        raise
                    time.sleep(1)


def hour_now():
    # METR_TEST_HOUR_SHIFT=k: pretend it is k hours earlier (the data lies further in the past). Lets you run the suite as if it
    # were every hour of the day (for k in 0..23) and so find tests whose result depends on the time of day.
    shift = int(__import__("os").environ.get("METR_TEST_HOUR_SHIFT", "0"))
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(hours=shift)


def test_tool_list(mcp):
    names = {t["name"] for t in mcp.rpc("tools/list")["result"]["tools"]}
    # plus six agent tools (tests/test_mcp_write.py), none deletes
    assert names == {"search_series", "query_values", "correlate", "compare_periods",
                     "find_anomalies", "browse_topics", "start_recording", "stop_recording",
                     "set_metadata", "create_chart", "wait_for_topic", "calculate_cost"}


def test_search_series(mcp):
    broker_series("Flow", room="BoilerRoom", tags=["heating"], description="Vorlauftemperatur Kessel")
    broker_series("Wohnzimmer Temperatur", room="LivingRoom")
    r = mcp.tool("search_series", text="flow")
    assert r["count"] == 1 and r["seriesList"][0]["room"] == "BoilerRoom" and r["seriesList"][0]["tags"] == ["heating"]
    assert r["seriesList"][0]["broker"] == "Testbroker" and r["timezone"] == "Europe/Berlin"
    assert mcp.tool("search_series", room="livingroom")["count"] == 1
    assert mcp.tool("search_series", tag="heating")["count"] == 1


def test_search_series_finds_via_the_alias(mcp):
    rid = broker_series("Kesselvorlauf", topic="heating/mixer_data")
    sql("UPDATE series SET field='flowtemphc' WHERE id=%s", (rid,))
    r = mcp.tool("search_series", text="kesselvorl")
    assert r["count"] == 1 and r["seriesList"][0]["id"] == rid
    assert r["seriesList"][0]["alias"] == "Kesselvorlauf" == r["seriesList"][0]["name"] and r["seriesList"][0]["topic"] == "heating/mixer_data"
    assert mcp.tool("search_series", text="flowtemphc")["count"] == 1   # field and topic stay searchable


def test_query_values(mcp):
    rid = broker_series("Temp", unit="°C", description="Testwerte")
    t0 = hour_now() - timedelta(hours=5)
    fill(rid, [(t0 + timedelta(minutes=30 * i), 10.0 + i, None) for i in range(10)])
    update()
    raw = mcp.tool("query_values", series_id=rid, start=t0.isoformat(), end=(t0 + timedelta(hours=5)).isoformat())
    assert raw["count"] == 10 and raw["series"]["unit"] == "°C" and raw["series"]["description"] == "Testwerte"
    # times in Berlin time: offset +01:00 or +02:00, never Z/+00:00
    assert raw["values"][0]["time"].endswith(("+01:00", "+02:00")) and raw["start"].endswith(("+01:00", "+02:00"))
    defaults = mcp.tool("query_values", series_id=rid, start=t0.isoformat(), end=(t0 + timedelta(hours=5)).isoformat(),
                       resolution="hour")
    assert defaults["count"] == 5 and defaults["values"][0]["mean"] == pytest.approx(10.5)
    assert defaults["values"][0]["minimum"] == 10.0 and defaults["values"][0]["maximum"] == 11.0 and defaults["values"][0]["count"] == 2
    assert "error" in mcp.tool("query_values", series_id=rid, resolution="minute")
    assert "error" in mcp.tool("query_values", series_id=99999)


def test_calendar_shift_month_end_leap_year_time_change():
    """Comparison in the same calendar position as in the chart (web/src/window.ts): wall-clock time in Berlin time stays."""
    from app.analysis import shift_calendar as kv
    z = lambda s: datetime.fromisoformat(s)
    # DST change: same clock time, distance 23 or 25 hours
    assert kv(z("2026-03-29T12:00:00+02:00"), "day", -1) == z("2026-03-28T12:00:00+01:00")
    assert kv(z("2026-10-25T12:00:00+01:00"), "day", -1) == z("2026-10-24T12:00:00+02:00")
    assert kv(z("2026-04-01T12:00:00+02:00"), "week", -1) == z("2026-03-25T12:00:00+01:00")
    # End of month: clamped when going back (Mar 31 minus one month = Feb 28), None going forward without a counterpart
    assert kv(z("2027-03-31T10:00:00+02:00"), "month", -1) == z("2027-02-28T10:00:00+01:00")
    assert kv(z("2027-01-31T10:00:00+01:00"), "month", 1, clamp=False) is None
    assert kv(z("2027-01-30T10:00:00+01:00"), "month", 1, clamp=False) is None
    assert kv(z("2027-01-28T10:00:00+01:00"), "month", 1, clamp=False) == z("2027-02-28T10:00:00+01:00")
    assert kv(z("2026-12-15T10:00:00+01:00"), "month", 1) == z("2027-01-15T10:00:00+01:00")   # across the year boundary
    assert kv(z("2027-01-15T10:00:00+01:00"), "month", -1) == z("2026-12-15T10:00:00+01:00")
    # Leap year: Feb 29 has no counterpart in the next year; clamped back to Feb 28
    assert kv(z("2028-02-29T12:00:00+01:00"), "year", 1, clamp=False) is None
    assert kv(z("2028-02-29T12:00:00+01:00"), "year", -1) == z("2027-02-28T12:00:00+01:00")
    assert kv(z("2028-03-01T00:00:00+01:00"), "year", -1) == z("2027-03-01T00:00:00+01:00")


def test_query_values_with_comparison_previous_day_and_previous_month(mcp):
    """vergleich returns the same period in the same calendar position before it, same resolution, with real time and position in the period."""
    rid = broker_series("Vergleich", unit="°C")
    t0 = hour_now() - timedelta(hours=4)
    fill(rid, [(t0 - timedelta(days=1) + timedelta(minutes=30 * i), 5.0 + i, None) for i in range(6)]
           + [(t0 + timedelta(minutes=30 * i), 10.0 + i, None) for i in range(6)])
    update()
    start, end = t0.isoformat(), (t0 + timedelta(hours=3)).isoformat()
    r = mcp.tool("query_values", series_id=rid, start=start, end=end, comparison="previous_day")
    assert r["count"] == 6 and "comparison" not in r["values"][0]
    v = r["comparison"]
    assert v["kind"] == "previous_day" and v["count"] == 6 and [w["value"] for w in v["values"]] == [5.0 + i for i in range(6)]
    assert v["values"][0]["time_in_range"] == r["values"][0]["time"] and v["values"][0]["time"] != r["values"][0]["time"]
    assert v["start"].endswith(("+01:00", "+02:00")) and "rule" in v
    defaults = mcp.tool("query_values", series_id=rid, start=start, end=end, resolution="hour", comparison="previous_day")
    assert defaults["comparison"]["count"] == 3 and defaults["comparison"]["values"][0]["mean"] == pytest.approx(5.5)
    # Previous period without data: empty, no error; raw values further back than the retention: note
    previous = mcp.tool("query_values", series_id=rid, start=start, end=end, comparison="previous_year")
    assert previous["comparison"]["count"] == 0 and "hint" in previous["comparison"]
    assert "error" in mcp.tool("query_values", series_id=rid, comparison="yesterday")
    assert "comparison" not in mcp.tool("query_values", series_id=rid, start=start, end=end)


def test_correlate_offset_30min(mcp):
    a = broker_series("A", unit="°C", room="BoilerRoom")
    b = broker_series("B", unit="%", room="Basement")
    rng = random.Random(7)
    t0 = hour_now() - timedelta(hours=60)
    x, series = 0.0, []
    for i in range(12 * 48 + 6):  # 48 h at 5-minute steps (plus 30 min overhang)
        x += rng.gauss(0, 1)
        series.append(x)
    n = 12 * 48
    fill(a, [(t0 + timedelta(minutes=5 * i), series[i], None) for i in range(n)])
    # B is a copy of A delayed by 30 minutes
    fill(b, [(t0 + timedelta(minutes=5 * (i + 6)), series[i] * 2 + 3, None) for i in range(n)])
    update()
    r = mcp.tool("correlate", series_a=a, series_b=b, start=t0.isoformat(), end=(t0 + timedelta(hours=49)).isoformat())
    assert r["best_offset"]["offset_minutes"] == 30
    assert r["best_offset"]["correlation"] > 0.99
    assert r["correlation_offset_0"] is not None and r["correlation_offset_0"] < r["best_offset"]["correlation"]
    assert r["points_offset_0"] > 400 and r["max_offset_minutes"] == 360
    assert r["series_a"]["room"] == "BoilerRoom" and r["series_b"]["unit"] == "%"
    assert r["start"].endswith(("+01:00", "+02:00")) and r["best_offset"]["points"] > 400
    assert len(r["offsets"]) == 145


def test_correlate_hourly_cadence(mcp):
    a, b = broker_series("A1"), broker_series("B1")
    rng = random.Random(3)
    t0 = hour_now() - timedelta(hours=100)
    s = [rng.gauss(0, 1) for _ in range(80)]
    fill(a, [(t0 + timedelta(hours=i, minutes=10), s[i], None) for i in range(80)])
    fill(b, [(t0 + timedelta(hours=i + 2, minutes=10), -s[i], None) for i in range(78)])  # 2 h later, mirrored
    update()
    r = mcp.tool("correlate", series_a=a, series_b=b, cadence="1h", start=t0.isoformat(),
                     end=(t0 + timedelta(hours=95)).isoformat())
    assert r["best_offset"]["offset_minutes"] == 120 and r["best_offset"]["correlation"] < -0.99
    assert "error" in mcp.tool("correlate", series_a=a, series_b=b, cadence="2h")


def test_compare_periods(mcp):
    rid = broker_series("Gas", kind="counter", unit="m³")
    end_at = hour_now()
    p = []
    for i in range(48):  # period 1: 48 h up to -48 h, period 2: last 48 h
        p.append((end_at - timedelta(hours=96) + timedelta(hours=i, minutes=5), 10.0, 1.0))
        p.append((end_at - timedelta(hours=48) + timedelta(hours=i, minutes=5), 12.0, 1.5))
    fill(rid, p)
    update()
    r = mcp.tool("compare_periods", series_id=rid, start1=(end_at - timedelta(hours=96)).isoformat(),
                     end1=(end_at - timedelta(hours=48)).isoformat(), start2=(end_at - timedelta(hours=48)).isoformat(),
                     end2=end_at.isoformat())
    # time-weighted mean: in period 2 the last value 10 still holds until the first value (5 min)
    m2 = (10.0 * 5 + 12.0 * (48 * 60 - 5)) / (48 * 60)
    assert r["range_1"]["mean"] == pytest.approx(10.0) and r["range_2"]["mean"] == pytest.approx(m2)
    d = r["difference_2_minus_1"]
    assert d["mean"]["difference"] == pytest.approx(m2 - 10) and d["mean"]["percent"] == pytest.approx((m2 - 10) * 10, abs=0.01)
    assert d["consumption"]["difference"] == pytest.approx(24.0)
    assert r["series"]["kind"] == "counter" and r["range_1"]["start"].endswith(("+01:00", "+02:00"))
    notEqual = mcp.tool("compare_periods", series_id=rid, start1=(end_at - timedelta(hours=96)).isoformat(),
                            end1=(end_at - timedelta(hours=48)).isoformat(), start2=(end_at - timedelta(hours=10)).isoformat(),
                            end2=end_at.isoformat())
    assert "gleich lang" in notEqual["error"]


def test_anomalies(mcp):
    rid = broker_series("Raum")
    rng = random.Random(11)
    end_at = hour_now()
    start = end_at - timedelta(days=35)
    peak = end_at - timedelta(hours=30)
    gap = (end_at - timedelta(hours=80), end_at - timedelta(hours=75))  # 5 hours missing
    p, t = [], start
    while t < end_at:
        h = t.astimezone(__import__("zoneinfo").ZoneInfo("Europe/Berlin")).hour
        if not (gap[0] <= t < gap[1]):
            # Bounded noise: with Gaussian noise the number of chance outliers (robust z >= 3.5 against 28 values of the same hour)
            # depends on which noise values fall on which hour of the day, i.e. on the time of day the test runs. Uniform noise
            # stays below z = 1.4 whatever the time of day; only the real peak may stand out.
            w = 10 + 0.5 * h + rng.uniform(-0.3, 0.3) + (30 if t == peak else 0)
            p.append((t + timedelta(minutes=10), w, None))
        t += timedelta(hours=1)
    fill(rid, p)
    update()
    r = mcp.tool("find_anomalies", series_id=rid, start=(end_at - timedelta(days=7)).isoformat(),
                     end=end_at.isoformat())
    times = [x["time"] for x in r["deviations"]]
    from app.timeutil import berlin
    assert berlin(peak) in times and len(times) <= 3
    assert len(r["gaps"]) == 1 and r["gaps"][0]["missing_hours"] == 5
    assert any(s["time"] == berlin(peak) for s in r["jumps"])
    assert r["deviations"][0]["comparison_median"] < 30


def test_reader_does_not_write(mcp):
    from app import mcp_server
    rid = broker_series("W")
    with psycopg.connect(mcp_server.reader_url(), autocommit=True) as c:
        assert c.execute("SELECT count(*) FROM series").fetchone()[0] == 1
        for stmt in ("INSERT INTO reading (series_id, time, value) VALUES (1, now(), 1)",
                     "UPDATE series SET name='x'", "DELETE FROM series", "DROP TABLE series",
                     "SELECT password_enc FROM broker", "SELECT username FROM broker",
                     "CREATE TABLE evil (a int)"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt)
    assert sql("SELECT count(*) FROM series")[0][0] == 1 and rid


def test_error_without_connection_data(mcp, monkeypatch):
    monkeypatch.setenv("METR_READER_PASSWORD", "wrong")
    monkeypatch.delenv("METR_READER_DB_URL", raising=False)
    r = mcp.tool("search_series")
    raw = json.dumps(r)
    assert "error" in r and "wrong" not in raw and READER_PW not in raw and DB_URL not in raw


def test_http_ingest_series_in_mcp_with_source(mcp, monkeypatch):
    """Values from the HTTP input are normal series; search_series and query_values show the source."""
    from app.api import ingest
    monkeypatch.setenv("METR_INGEST_PROXIES", "testclient")
    ingest.bucket.buckets.clear()
    broker_series("MQTT-Reihe", topic="mqtt/x")
    q = mcp.post("/api/ingest/sources", json={"name": "Miniserver", "direct": True}).json()
    s = q["key"]
    for v in ("20,5", "21.5°"):
        assert mcp.get(f"/ingest/{s}/basement/temperature?value={v}", headers={"X-Forwarded-For": "192.0.2.7"}).status_code == 200
    r = mcp.tool("search_series", text="basement")
    assert r["count"] == 1
    m = r["seriesList"][0]
    assert (m["source"], m["source_type"], m["topic"], m["unit"]) == ("Miniserver", "http", "basement/temperature", "°C")
    raw = json.dumps(mcp.tool("search_series"), ensure_ascii=False)
    assert s not in raw and '"source_type": "mqtt"' in raw
    w = mcp.tool("query_values", series_id=m["id"])
    assert [x["value"] for x in w["values"]] == [20.5, 21.5], w


# ---------- Data quality ----------
def test_gap_at_the_edge_silent_series_and_start(mcp):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    # went silent: every 10 min until 5 hours ago, nothing after that
    mute = broker_series("Verstummt")
    fill(mute, [(now - timedelta(days=2) + timedelta(minutes=10 * i), 20.0, None)
                   for i in range(int((timedelta(days=2) - timedelta(hours=5)) / timedelta(minutes=10)) + 1)])
    # start: values until 30 h ago, pause until 20 h ago, then values again until now
    begin = broker_series("Pause")
    p = [(now - timedelta(days=2) + timedelta(minutes=10 * i), 5.0, None) for i in range(6 * 18)]
    p += [(now - timedelta(hours=20) + timedelta(minutes=10 * i), 6.0, None) for i in range(6 * 20)]
    fill(begin, p)
    # new in the period (nothing before): no start gap
    new_value = broker_series("Neu")
    fill(new_value, [(now - timedelta(hours=10) + timedelta(minutes=10 * i), 1.0, None) for i in range(6 * 10)])
    update()
    start = (now - timedelta(hours=24)).isoformat()
    r = mcp.tool("find_anomalies", series_id=mute, start=start)
    end_at = [x for x in r["gaps"] if x.get("kind") == "end"]
    assert len(end_at) == 1 and end_at[0]["open"] is True and end_at[0]["missing_hours"] in (4, 5), r["gaps"]
    r = mcp.tool("find_anomalies", series_id=begin, start=start)
    assert [x["kind"] for x in r["gaps"]] == ["start"] and r["gaps"][0]["missing_hours"] == 4, r["gaps"]
    assert r["gaps"][0]["start"] == mcp.tool("query_values", series_id=begin, start=start)["start"]
    r = mcp.tool("find_anomalies", series_id=new_value, start=start)
    assert r["gaps"] == [] and r["gap_from_hours"] == 2


def test_gap_not_for_series_that_sends_only_on_change(mcp):
    """Series with values about every 3 hours: no false gaps (before, every pause reported a gap)."""
    rid = broker_series("Schalter")
    rng = random.Random(3)
    end_at = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
    t, p = end_at - timedelta(days=10), []
    while t <= end_at:
        p.append((t, float(len(p) % 2), None))
        t += timedelta(minutes=rng.randint(150, 200))
    fill(rid, p)
    update()
    r = mcp.tool("find_anomalies", series_id=rid, start=(end_at - timedelta(days=7)).isoformat())
    assert r["gaps"] == [] and r["gap_from_hours"] >= 7.5, (r["gaps"][:3], r["gap_from_hours"])


def test_mean_time_weighted(mcp):
    """The last value holds until the next: 0 for 50 min, 100 for 10 min gives 16.67 (arithmetic 50).
    State 1 for 15 min of 60: time share on 0.25."""
    h = hour_now() - timedelta(hours=3)
    number = broker_series("Leistung", unit="W")
    fill(number, [(h, 0.0, None), (h + timedelta(minutes=50), 100.0, None), (h + timedelta(minutes=60), 0.0, None)])
    state_series = broker_series("Pump", unit="")
    sql("UPDATE series SET type='state' WHERE id=%s", (state_series,), fetch=False)
    fill(state_series, [(h, 1.0, None), (h + timedelta(minutes=15), 0.0, None), (h + timedelta(minutes=60), 0.0, None)])
    update()
    zr = dict(start=h.isoformat(), end=(h + timedelta(hours=1)).isoformat())
    s = mcp.tool("query_values", series_id=number, resolution="hour", **zr)["values"][0]
    assert s["mean"] == pytest.approx(100 / 6) and s["mean_raw"] == pytest.approx(50.0)
    assert mcp.tool("query_values", series_id=state_series, resolution="hour", **zr)["values"][0]["mean"] == pytest.approx(0.25)
    v = mcp.tool("query_values", series_id=number, resolution="15min", **zr)["values"]
    assert [round(x["mean"], 2) for x in v] == [0.0, 66.67]   # windows without a value are missing; :45 to :60 at 2/3 on 100
    tag = sql("SELECT sum(integral)/sum(coverage) FROM metrics_hourly WHERE series_id=%s AND bucket=%s", (state_series, h))[0][0]
    assert tag == pytest.approx(0.25)
    cmp = mcp.tool("compare_periods", series_id=state_series, start1=h.isoformat(), end1=(h + timedelta(hours=1)).isoformat(),
                       start2=(h + timedelta(hours=1)).isoformat(), end2=(h + timedelta(hours=2)).isoformat())
    assert cmp["range_1"]["mean"] == pytest.approx(0.25) and cmp["range_2"]["mean"] == pytest.approx(0.0)


def test_query_values_more_than_5000_returns_the_newest(mcp):
    rid = broker_series("Dense")
    now = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=1)
    fill(rid, [(now - timedelta(seconds=10 * n), float(n), None) for n in range(6000)])
    start = (now - timedelta(hours=17)).isoformat()
    raw = mcp.tool("query_values", series_id=rid, start=start)
    from app.timeutil import berlin
    assert raw["count"] == 5000 and raw["count_total"] == 6000 and raw["truncated"] is True
    assert raw["values"][-1] == {"time": berlin(now), "value": 0.0}            # the newest value is included
    assert "neuesten 5000" in raw["hint"] and "points" in raw["hint"]
    f = mcp.tool("query_values", series_id=rid, start=start, resolution="5min")
    assert not f["truncated"] and 160 <= f["count"] <= 202 and f["values"][-1]["count"] >= 1
    p = mcp.tool("query_values", series_id=rid, start=start, points=50)
    assert p["resolution"] == "points" and 40 <= p["count"] <= 51 and p["values"][-1]["minimum"] == 0.0
    lang = mcp.tool("query_values", series_id=rid, start=(now - timedelta(days=30)).isoformat(), resolution="5min")
    assert lang["truncated"] is True and lang["count"] <= 5000 and "5min-Fenster" in lang["hint"]
    assert "error" in mcp.tool("query_values", series_id=rid, points=5)


# ---------- calculate_cost (read-only) ----------
def test_calculate_cost(mcp):
    from zoneinfo import ZoneInfo
    b = ZoneInfo("Europe/Berlin")
    electricity = broker_series("Strom", unit="kWh", kind="counter", topic="z/electricity")
    pv = broker_series("PV", unit="kWh", kind="counter", topic="z/pv")
    price = broker_series("Preis", unit="ct/kWh", topic="z/price")
    temp = broker_series("Temp")
    sql("UPDATE series SET price_kind='series', price_series=%s, price_unit='ct' WHERE id=%s", (price, electricity), fetch=False)
    sql("UPDATE series SET price_kind='fixed', price_fixed=0.08, direction='generation' WHERE id=%s", (pv,), fetch=False)
    t = datetime(2026, 11, 16, 10, tzinfo=b)
    fill(price, [(t + timedelta(minutes=1), 40.0, None), (t + timedelta(hours=1, minutes=1), 20.0, None)])
    fill(electricity, [(t - timedelta(minutes=10), 5.0, None), (t + timedelta(minutes=30), 7.0, 2.0), (t + timedelta(hours=1, minutes=30), 8.0, 1.0)])
    fill(pv, [(t - timedelta(minutes=10), 1.0, None), (t + timedelta(minutes=40), 4.0, 3.0)])
    update()
    r = mcp.tool("calculate_cost", series_list=[electricity, pv], start="2026-11-16T00:00", end="2026-11-17T00:00", interval="hour")
    assert r["timezone"] == "Europe/Berlin" and r["currency"] == "EUR" and r["interval"] == "hour"
    s, p = r["seriesList"]
    assert [(z["time"][11:16], z["consumption"], round(z["cost"], 4)) for z in s["table_rows"] if z["consumption"]] == [("10:00", 2.0, 0.8), ("11:00", 1.0, 0.2)]
    assert p["direction"] == "generation" and p["total"]["earnings"] == pytest.approx(0.24)
    assert r["total"]["cost"] == pytest.approx(1.0) and r["total"]["net"] == pytest.approx(0.76)
    assert r["total"]["display"]["net"] == "0,76 €" and "Vorschau" in r["rule"]
    all_items = mcp.tool("calculate_cost", start="2026-11-16T00:00", end="2026-11-17T00:00", interval="day", comparison="previous_month")
    assert [x["series"]["id"] for x in all_items["seriesList"]] == [electricity, pv] and [k["period"] for k in all_items["metrics"]] == ["today", "week", "month", "year"]
    assert all_items["metrics"][2]["comparison"]["back"] == "1 month"
    assert "error" in mcp.tool("calculate_cost", series_list=[temp], interval="quarter")
    assert "error" in mcp.tool("calculate_cost", series_list=[99999])
