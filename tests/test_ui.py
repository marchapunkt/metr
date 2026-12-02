"""UI API (dashboards, live power, CSV, overview, retention) and the interaction patterns in the browser
against a real stack (test database, test broker, collector, API with the UI served)."""
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx
import paho.mqtt.client as mqtt
import psycopg
import pytest

from conftest import (DB_URL, MQTT, MQTT_HOST, MQTT_PORT, PROJECT, WRAPPER, ready, create_broker, free_port,
                      sql, connected, wait)

WEB = PROJECT / "web"


# ---------- Helpers ----------
def _series(api, topic="o/one", field="", kind="gauge", name=None):
    b = api.get("/api/broker").json()
    bid = b[0]["id"] if b else create_broker(api)["id"]
    r = api.post("/api/selection", json={"broker_id": bid, "pattern": topic, "field": field, "kind": kind}).json()
    if name:
        api.patch(f"/api/series/{r['series_id']}", json={"name": name})
    return r["series_id"]


def _values(rid, points):
    """points: [(time, value, delta)]"""
    import psycopg
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.cursor().executemany("INSERT INTO reading (series_id, time, value, delta) VALUES (%s,%s,%s,%s)",
                               [(rid, z, w, d) for z, w, d in points])


def _without_retention():
    """The policy "raw values 90 days" (app/schema.sql, add_retention_policy) deletes raw values with fixed dates as soon as they
    are older; its first run hits the test at random. Tests with fixed dates switch it off in their throwaway database.
    The policy itself is tested by test_collector.py (retention)."""
    sql("SELECT remove_retention_policy('reading', if_exists => true)", fetch=False)


# ---------- Dashboards ----------
def test_dashboards_create_read_change_delete(api):
    assert api.get("/api/dashboards").json() == []
    layout = {"tiles": [{"id": "k1", "title": "Ä ö ü", "seriesList": [{"seriesId": "7", "color": "var(--chart-1)"}]}]}
    d = api.post("/api/dashboards", json={"name": "Übersicht", "layout": layout}).json()
    assert d["name"] == "Übersicht" and d["layout"] == layout and d["updated"].endswith(("+01:00", "+02:00"))
    assert api.get("/api/dashboards").json()[0]["layout"] == layout
    d2 = api.put(f"/api/dashboards/{d['id']}", json={"name": "Neu", "layout": {"tiles": []}}).json()
    assert d2["name"] == "Neu" and d2["layout"] == {"tiles": []}
    assert api.put("/api/dashboards/9999", json={"name": "x", "layout": {}}).status_code == 404
    assert api.post("/api/dashboards", json={"name": "", "layout": {}}).status_code == 422
    assert api.post("/api/dashboards", json={"name": "x", "layout": {"a": "x" * 250_000}}).status_code == 413
    assert api.delete(f"/api/dashboards/{d['id']}").status_code == 204
    assert api.delete(f"/api/dashboards/{d['id']}").status_code == 404
    assert api.get("/api/dashboards").json() == []


# ---------- Metrics: comparison with yesterday, anomaly, state ----------
def test_metrics_comparison_yesterday_anomaly_state_and_layout(api):
    now = datetime.now(timezone.utc)
    anomalous, quiet, none, state = (_series(api, topic=f"k/{n}", name=n) for n in ("anomalous", "quiet", "none", "pump"))
    sql("UPDATE series SET type='state' WHERE id=%s", (state,), fetch=False)
    # seven days of history at the same time of day: mean around 20, small spread
    days = [(now - timedelta(days=k), 20.0 + 0.2 * (k % 3), None) for k in range(1, 8)]
    _values(anomalous, days + [(now - timedelta(minutes=2), 25.0, None)])
    _values(quiet, days + [(now - timedelta(minutes=2), 20.1, None)])
    _values(none, [(now - timedelta(minutes=2), 3.0, None)])
    _values(state, [(now - timedelta(hours=3), 0, None), (now - timedelta(hours=2), 1, None), (now - timedelta(hours=1), 1, None)])
    erg = {x["series_id"]: x for x in api.get("/api/metrics", params={"seriesList": f"{anomalous},{quiet},{none},{state},99999"}).json()}
    assert set(erg) == {anomalous, quiet, none, state}                       # unknown series is dropped
    a = erg[anomalous]
    assert a["value"] == 25.0 and abs(a["yesterday"] - 20.2) < 1e-9 and a["yesterday_time"].endswith(("+01:00", "+02:00"))
    assert a["anomalous"] is True and a["z"] > 2 and "Standardabweichungen" in a["base"]
    assert erg[quiet]["anomalous"] is False and erg[quiet]["yesterday"] is not None
    assert erg[none]["yesterday"] is None and erg[none]["anomalous"] is False    # no value from yesterday: no difference
    z = erg[state]
    assert z["value"] == 1 and z["yesterday"] is None and z["anomalous"] is False and z["since"].endswith(("+01:00", "+02:00"))
    assert abs((datetime.fromisoformat(z["since"]) - (now - timedelta(hours=2))).total_seconds()) < 5   # since the last change, not since the last reading
    assert api.get("/api/metrics", params={"seriesList": "a,b"}).status_code == 422
    # selection and order of the metrics are in the dashboard layout (server)
    d = api.post("/api/dashboards", json={"name": "K", "layout": {"tiles": [], "metrics": [str(state), str(anomalous)]}}).json()
    assert api.get("/api/dashboards").json()[0]["layout"]["metrics"] == [str(state), str(anomalous)]
    api.put(f"/api/dashboards/{d['id']}", json={"name": "K", "layout": {"tiles": [], "metrics": [str(anomalous)]}})
    assert api.get("/api/dashboards").json()[0]["layout"]["metrics"] == [str(anomalous)]


def _refresh_metrics():
    """Recompute continuous aggregates over everything (in the installation the policy does this every few minutes)."""
    for v in ("metrics_hourly", "metrics_daily"):
        sql(f"CALL refresh_continuous_aggregate('{v}', NULL, now() - interval '1 hour')", fetch=False)


def _long_history(rids, days, step="1 hour", state=False, basis=10.0, year=8.0, tag=4.0, end_at="2 minutes"):
    """Values at interval `schritt` over `tage` days up to `ende`, directly in the database (fast even for 40 series over one
    year): annual cycle plus daily cycle (number) or alternating 0/1 (state: UTC hours 8 to 13 on)."""
    value = ("CASE WHEN extract(hour FROM t AT TIME ZONE 'UTC') BETWEEN 8 AND 13 THEN 1 ELSE 0 END" if state else
            f"{float(basis)} + r * 0.1 + {float(year)} * sin(extract(epoch FROM t) / 86400 / 365.25 * 2 * pi()) "
            f"+ {float(tag)} * sin(extract(epoch FROM t) / 86400 * 2 * pi())")
    # without the row triggers (predecessor per value, otherwise minutes for a year), then predecessors set-based like the migration in schema.sql
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("SET session_replication_role = replica")
        c.execute(f"INSERT INTO reading (series_id, time, value) SELECT r, t, {value} FROM unnest(%s::int[]) r, "
                  f"generate_series(now() - interval '{int(days)} days', now() - %s::interval, %s::interval) t",
                  (list(rids), end_at, step))
        c.execute("SET session_replication_role = DEFAULT")
        c.execute("UPDATE reading m SET prev_value = x.pw, prev_time = x.pz FROM (SELECT series_id, time, lag(value) OVER w AS pw, "
                  "lag(time) OVER w AS pz FROM reading WHERE series_id = ANY(%s) WINDOW w AS (PARTITION BY series_id ORDER BY time)) x "
                  "WHERE m.series_id = x.series_id AND m.time = x.time AND m.series_id = ANY(%s) AND m.prev_time IS DISTINCT FROM x.pz",
                  (list(rids), list(rids)))


def test_values_of_several_series_daily_metrics_over_a_year_fast(api):
    """Extension periods: 40 series, 400 days hourly; one year of daily metrics in one query under 300 ms."""
    _without_retention()
    rids = [_series(api, topic=f"lang/{n}") for n in range(40)]
    _long_history(rids, 400)
    _refresh_metrics()
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=365)
    q = {"seriesList": ",".join(map(str, rids)), "start": start.isoformat(), "end": end.isoformat(), "level": "day"}
    api.get("/api/values", params=q)   # warm (connection, plans)
    duration = []
    for _ in range(5):
        t0 = time.perf_counter()
        r = api.get("/api/values", params=q)
        duration.append(time.perf_counter() - t0)
        assert r.status_code == 200
    d = r.json()
    assert set(d) == {str(x) for x in rids}
    table_rows = d[str(rids[0])]
    assert 365 <= len(table_rows) <= 367 and all(z[0].endswith(("+01:00", "+02:00")) for z in table_rows)
    assert all(lo <= mi <= hi for _, mi, lo, hi in table_rows[1:-1])
    assert max(hi - lo for _, _, lo, hi in table_rows[1:-1]) > 6          # daily cycle: band shows the peaks
    # day boundary in Berlin time (also across the DST change): every section starts at 0:00 local time
    assert all(datetime.fromisoformat(z[0]).hour == 0 for z in table_rows)
    print(f"/api/values 40 series, 365 daily metrics: median {sorted(duration)[2] * 1000:.0f} ms, max {max(duration) * 1000:.0f} ms")
    assert sorted(duration)[2] < 0.3, duration
    # hourly metrics over 60 days (month with comparison): also one query
    q2 = {**q, "start": (end - timedelta(days=60)).isoformat(), "level": "hour", "seriesList": ",".join(map(str, rids[:8]))}
    t0 = time.perf_counter()
    h = api.get("/api/values", params=q2).json()
    print(f"/api/values 8 series, 60 days of hourly metrics: {(time.perf_counter() - t0) * 1000:.0f} ms")
    assert 60 * 24 - 2 <= len(h[str(rids[0])]) <= 60 * 24 + 2
    # checks: unknown series missing, wrong list, too many series, raw values not here
    assert api.get("/api/values", params={**q, "seriesList": f"{rids[0]},99999"}).json().keys() == {str(rids[0])}
    assert api.get("/api/values", params={**q, "seriesList": "a,b"}).status_code == 422
    assert api.get("/api/values", params={**q, "seriesList": ",".join(str(i) for i in range(101))}).status_code == 422
    assert api.get("/api/values", params={**q, "level": "raw"}).status_code == 422
    assert api.get("/api/values", params={"seriesList": rids[0], "level": "hour"}).status_code == 422   # hours only with bounds
    empty = _series(api, topic="lang/empty")
    assert api.get("/api/values", params={**q, "seriesList": f"{empty}"}).json() == {str(empty): []}         # known series without values


def test_values_state_as_share_on_per_hour(api):
    _without_retention()
    rid = _series(api, topic="lang/pump")
    sql("UPDATE series SET type='state' WHERE id=%s", (rid,), fetch=False)
    _long_history([rid], 5, step="1 hour", state=True)
    _refresh_metrics()
    end = datetime.now(timezone.utc)
    d = api.get("/api/values", params={"seriesList": rid, "start": (end - timedelta(days=4)).isoformat(), "end": end.isoformat(), "level": "day"}).json()[str(rid)]
    shares = [mi for _, mi, _, _ in d[1:-1]]
    assert shares and all(0 < a < 1 for a in shares)   # share of "on" per day (time-weighted), not 0/1
    assert all(abs(a - 6 / 24) < 0.06 for a in shares), shares   # 6 of 24 hours on (UTC hours 8 to 13)


def test_metrics_comparison_previous_week_month_year_same_calendar_position(api):
    """Metrics adapt to the selected comparison: value at the same wall-clock time (Berlin time) one week, one month,
    one year ago; without a raw value (deleted after 90 days) the hourly mean of that hour."""
    from zoneinfo import ZoneInfo
    _without_retention()
    b = ZoneInfo("Europe/Berlin")
    now = datetime.now(b)
    rid = _series(api, topic="v/one")

    def back(**kw):
        # same wall-clock time: calendar arithmetic in local time, then in UTC (like the database)
        if "months" in kw:
            m = now.month - kw["months"]
            j, m = now.year + (m - 1) // 12, (m - 1) % 12 + 1
            import calendar
            t = now.replace(year=j, month=m, day=min(now.day, calendar.monthrange(j, m)[1]))
        elif "years" in kw:
            t = now.replace(year=now.year - kw["years"], day=min(now.day, 28) if now.month == 2 else now.day)
        else:
            t = (now.replace(tzinfo=None) - timedelta(days=kw["days"])).replace(tzinfo=b)
        return t.replace(tzinfo=None).replace(tzinfo=b).astimezone(timezone.utc)
    _values(rid, [(back(days=7) + timedelta(minutes=3), 17.0, None), (back(months=1) - timedelta(minutes=4), 13.0, None),
                 (back(days=1), 19.0, None), (now.astimezone(timezone.utc) - timedelta(minutes=1), 20.0, None)])
    # previous year: only as hourly metric (raw values of the hour deleted after the refresh)
    vj = back(years=1)
    hour = vj.replace(minute=0, second=0, microsecond=0)
    _values(rid, [(hour + timedelta(minutes=5), 4.0, None), (hour + timedelta(minutes=35), 6.0, None)])
    _refresh_metrics()
    sql("DELETE FROM reading WHERE series_id=%s AND time < now() - interval '200 days'", (rid,), fetch=False)
    erg = lambda v: api.get("/api/metrics", params={"seriesList": rid, "comparison": v}).json()[0]
    w = erg("previous_week")
    assert (w["comparison"], w["reference"], w["reference_source"]) == ("previous_week", 17.0, "raw") and w["yesterday"] == 19.0
    assert erg("previous_month")["reference"] == 13.0
    t = erg("previous_day")
    assert t["reference"] == 19.0 and t["reference_time"].endswith(("+01:00", "+02:00"))
    j = erg("previous_year")
    assert j["reference_source"] == "hour" and j["reference"] is not None and 4.0 < j["reference"] < 6.0   # time-weighted
    assert api.get("/api/metrics", params={"seriesList": rid, "comparison": "yesterday"}).status_code == 422
    assert api.get("/api/metrics", params={"seriesList": rid}).json()[0]["comparison"] == "previous_day"   # default


# ---------- Series: paused, ended ----------
def test_pause_and_end_series_keeps_values(api):
    rid = _series(api)
    _values(rid, [(datetime.now(timezone.utc) - timedelta(minutes=5), 1.5, None)])
    r = api.get(f"/api/series/{rid}").json()
    assert (r["paused"], r["ended"], r["selection_pattern"]) == (False, False, "o/one")
    assert api.patch(f"/api/selection/{r['selection_id']}", json={"active": False}).json()["active"] is False
    assert api.get(f"/api/series/{rid}").json()["paused"] is True
    assert api.patch("/api/selection/9999", json={"active": True}).status_code == 404
    api.patch(f"/api/selection/{r['selection_id']}", json={"active": True})
    assert api.delete(f"/api/selection/{r['selection_id']}").status_code == 204
    r = api.get(f"/api/series/{rid}").json()
    assert (r["ended"], r["paused"], r["selection_id"]) == (True, False, None)
    assert len(api.get(f"/api/series/{rid}/values").json()) == 1       # values remain


# ---------- CSV ----------
def test_csv_berlin_time_decimal_comma_and_header(api):
    _without_retention()
    rid = _series(api, name="Temperatur [x]", kind="gauge")
    api.patch(f"/api/series/{rid}", json={"unit": "°C"})
    # DST and standard time: 10:00 UTC is 12:00 or 11:00 in Berlin
    _values(rid, [(datetime(2026, 1, 15, 10, 0, 0, tzinfo=timezone.utc), 21.5, None),
                 (datetime(2026, 7, 1, 10, 0, 0, tzinfo=timezone.utc), 5.0, None)])
    r = api.get("/api/export.csv", params={"seriesList": str(rid), "name": "Ärger / Test"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="chart-' in r.headers["content-disposition"] and "filename*=UTF-8''chart-%C3%84rger-Test.csv" in r.headers["content-disposition"]
    t = r.content.decode("utf-8")
    assert t.startswith("﻿")
    z = t.lstrip("﻿").splitlines()
    assert z[0] == "Zeit (Europe/Berlin);Temperatur [x] [°C]"
    assert z[1:] == ["2026-01-15 11:00:00;21,5", "2026-07-01 12:00:00;5"]
    assert "+00:00" not in t and "UTC" not in t
    # time window
    z = api.get("/api/export.csv", params={"seriesList": str(rid), "start": "2026-06-01T00:00:00+02:00"}).content.decode().splitlines()
    assert len(z) == 2
    # error
    assert api.get("/api/export.csv", params={"seriesList": "9999"}).status_code == 404
    assert api.get("/api/export.csv", params={"seriesList": "a,b"}).status_code == 422
    assert api.get("/api/export.csv").status_code == 422


def test_csv_two_series_and_metric_layer(api):
    _without_retention()
    a, b = _series(api, "o/a", name="A"), _series(api, "o/b", kind="counter", name="B")
    t0 = datetime(2026, 3, 10, 9, 0, 0, tzinfo=timezone.utc)
    _values(a, [(t0, 1.0, None), (t0 + timedelta(seconds=30), 3.0, None)])
    _values(b, [(t0, 10.0, None), (t0 + timedelta(seconds=30), 12.0, 2.0)])
    z = api.get("/api/export.csv", params={"seriesList": f"{a},{b}"}).content.decode().lstrip("﻿").splitlines()
    assert z == ["Zeit (Europe/Berlin);A;B", "2026-03-10 10:00:00;1;10", "2026-03-10 10:00:30;3;12"]
    z = api.get("/api/export.csv", params={"seriesList": f"{a},{b}", "level": "hour"}).content.decode().lstrip("﻿").splitlines()
    assert z[0] == "Zeit (Europe/Berlin);A Minimum;A Maximum;A Mittel;B Minimum;B Maximum;B Mittel;B Verbrauch"
    # time-weighted mean: 1 or 10 holds for 30 s, then 3 or 12 until the end of the hour
    a_m, b_m = (1 * 30 + 3 * 3570) / 3600, (10 * 30 + 12 * 3570) / 3600
    parts = z[1].split(";")
    assert parts[:3] == ["2026-03-10 10:00:00", "1", "3"] and parts[4:6] == ["10", "12"] and parts[7] == "2"
    assert float(parts[3].replace(",", ".")) == pytest.approx(a_m) and float(parts[6].replace(",", ".")) == pytest.approx(b_m)


def test_csv_summer_time_end_and_same_second_are_not_lost(api):
    _without_retention()
    rid = _series(api, "o/dst", name="D")
    # 25.10.2026 (end of DST): the hour 02:00 to 03:00 occurs twice (00:30 and 01:30 UTC are both 02:30 in Berlin)
    _values(rid, [(datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc), 1.0, None), (datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc), 2.0, None),
                 (datetime(2026, 10, 25, 3, 0, 0, 100, tzinfo=timezone.utc), 3.0, None), (datetime(2026, 10, 25, 3, 0, 0, 900, tzinfo=timezone.utc), 4.0, None)])
    z = api.get("/api/export.csv", params={"seriesList": str(rid)}).content.decode().lstrip("\ufeff").splitlines()
    assert z[1:] == ["2026-10-25 02:30:00;1", "2026-10-25 02:30:00;2", "2026-10-25 04:00:00;3", "2026-10-25 04:00:00;4"]


def test_csv_masks_formulas_in_column_headers(api):
    _without_retention()
    rid = _series(api, "o/f", name="=HYPERLINK(1)")
    _values(rid, [(datetime(2026, 3, 1, tzinfo=timezone.utc), 1.0, None)])
    header = api.get("/api/export.csv", params={"seriesList": str(rid)}).content.decode().lstrip("\ufeff").splitlines()[0]
    assert header == "Zeit (Europe/Berlin);'=HYPERLINK(1)"


def test_values_thinned_keep_the_newest(api):
    rid = _series(api, "o/dense")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _values(rid, [(now - timedelta(seconds=n), float(n), None) for n in range(3600)])   # one hour at one-second intervals
    start, end = now - timedelta(hours=1), now + timedelta(seconds=1)
    short = api.get(f"/api/series/{rid}/values", params={"start": start.isoformat(), "end": end.isoformat(), "points": 100, "limit": 50}).json()
    assert 50 <= len(short) <= 101 and short[-1]["value"] < 40          # reaches up to the newest values, even with a small limit
    none = api.get(f"/api/series/{rid}/values", params={"start": start.isoformat(), "end": end.isoformat(), "limit": 50}).json()
    assert len(none) == 50                                              # control: without points the limit fills with the oldest
    assert api.get(f"/api/series/{rid}/values", params={"points": 100}).status_code == 422
    zr = _series(api, "o/state_series")
    api.patch(f"/api/series/{zr}", json={"kind": "gauge"})
    import psycopg
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("UPDATE series SET type='state' WHERE id=%s", (zr,))
    _values(zr, [(now - timedelta(seconds=30), 0.0, None), (now - timedelta(seconds=10), 1.0, None), (now - timedelta(seconds=5), 0.0, None)])
    z = api.get(f"/api/series/{zr}/values", params={"start": (now - timedelta(minutes=1)).isoformat(), "end": end.isoformat(), "points": 10}).json()
    assert {x["value"] for x in z} <= {0.0, 1.0}                         # states are never averaged


def test_state_with_single_selection_and_pattern(api):
    b = create_broker(api)
    pattern = api.post("/api/selection", json={"broker_id": b["id"], "pattern": "m/#"}).json()
    single = api.post("/api/selection", json={"broker_id": b["id"], "pattern": "m/one"}).json()
    rid = single["series_id"]
    r = api.get(f"/api/series/{rid}").json()
    assert r["selection_id"] == single["id"] and r["selection_multiple"] is True and not r["ended"]
    api.patch(f"/api/selection/{single['id']}", json={"active": False})
    assert api.get(f"/api/series/{rid}").json()["paused"] is False    # the pattern keeps capturing them
    api.delete(f"/api/selection/{single['id']}")
    r = api.get(f"/api/series/{rid}").json()
    assert r["ended"] is False and r["selection_id"] == pattern["id"] and r["selection_multiple"] is False
    api.patch(f"/api/selection/{pattern['id']}", json={"active": False})
    assert api.get(f"/api/series/{rid}").json()["paused"] is True
    api.delete(f"/api/selection/{pattern['id']}")
    assert api.get(f"/api/series/{rid}").json()["ended"] is True


# ---------- Overview and retention ----------
def test_overview_metrics_of_the_last_hour(api, monkeypatch):
    from app.api import extras
    monkeypatch.setattr(extras, "OVERVIEW_TTL", 0)
    rid = _series(api, "o/z", kind="counter")
    now = datetime.now(timezone.utc)
    _values(rid, [(now - timedelta(minutes=50), 10.0, None), (now - timedelta(minutes=30), 14.0, 4.0), (now - timedelta(minutes=2), 15.0, 1.0),
                 (now - timedelta(hours=3), 1.0, None)])
    empty = _series(api, "o/empty")
    u = {x["series_id"]: x for x in api.get("/api/overview").json()}
    s = u[rid]["hour"]
    assert (s["minimum"], s["maximum"], s["count"], s["consumption"]) == (10.0, 15.0, 3, 5.0)
    assert math.isclose(s["mean"], 13.0)
    assert u[rid]["last_value"] == 15.0 and u[rid]["last_time"].endswith(("+01:00", "+02:00"))
    assert len(u[rid]["history"]) >= 2
    assert u[empty]["last_value"] is None and u[empty]["hour"]["count"] == 0 and u[empty]["history"] == []


def test_overview_is_shared_briefly(api, monkeypatch):
    from app.api import extras
    monkeypatch.setattr(extras, "OVERVIEW_TTL", 60)
    monkeypatch.setitem(extras._overview, "data", None)
    rid = _series(api, "o/cache")
    _values(rid, [(datetime.now(timezone.utc) - timedelta(minutes=1), 1.0, None)])
    first = api.get("/api/overview").json()
    _values(rid, [(datetime.now(timezone.utc), 2.0, None)])
    assert api.get("/api/overview").json() == first               # within the period the same calculation for everyone


def test_csv_limits_the_total_rows(api, monkeypatch):
    _without_retention()
    from app.api import extras
    monkeypatch.setattr(extras, "CSV_ROWS_MAX", 5)
    a, b = _series(api, "o/g1"), _series(api, "o/g2")
    t0 = datetime(2026, 3, 1, tzinfo=timezone.utc)
    for rid in (a, b):
        _values(rid, [(t0 + timedelta(minutes=n), float(n), None) for n in range(4)])
    assert api.get("/api/export.csv", params={"seriesList": str(a)}).status_code == 200
    assert api.get("/api/export.csv", params={"seriesList": f"{a},{b}"}).status_code == 413     # 8 rows in total
    assert api.get("/api/export.csv", params={"seriesList": ",".join(["1"] * 13)}).status_code == 422


def test_retention_periods_and_sizes(api):
    a = api.get("/api/retention").json()
    assert a["raw_days"] == 90 and a["metrics"] == "unlimited"
    assert a["database_bytes"] > a["raw_bytes"] > 0 and a["metric_bytes"] >= 0 and a["free_bytes"] > 0


# ---------- Server with UI and live power ----------
def _start_server(key, tmp_path, **extra):
    """API with the UI served as its own process; extra overrides the environment (value None removes it)."""
    port = free_port()
    from app import db
    db.apply("reader-ui-test", "agent-ui-test")   # MCP with read and agent access (interaction patterns "Agenten")
    env = dict(os.environ, METR_DB_URL=DB_URL, METR_COLLECTOR_URL=os.environ["METR_COLLECTOR_URL"], METR_SECRET_KEY_FILE=str(key),
               METR_APPLY_SCHEMA="0", METR_WEB_DIST=str(WEB / "dist"), METR_READER_PASSWORD="reader-ui-test",
               METR_AGENT_PASSWORD="agent-ui-test", METR_MCP_EXTRA_HOSTS=f"127.0.0.1:{port}",
               METR_INGEST_URL=f"http://127.0.0.1:{port}")
    for k, v in extra.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    log = open(tmp_path / "api.log", "ab")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", str(port)],
                         cwd=PROJECT, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        wait(lambda: httpx.get(url + "/api/status", timeout=3).status_code == 200, 30, 0.3, "API started")
        yield url
    finally:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
        log.close()


@pytest.fixture
def server(fresh, collector, key, tmp_path):
    yield from _start_server(key, tmp_path)


@pytest.fixture
def server_without_language(fresh, collector, key, tmp_path):
    """Third-party installation without METR_LANGUAGE: the UI follows the browser language."""
    yield from _start_server(key, tmp_path, METR_LANGUAGE=None)


def test_live_stream_returns_status_and_last_values(server):
    api = httpx.Client(base_url=server, timeout=10)
    b = api.post("/api/broker", json={"name": "t", "host": MQTT_HOST, "port": MQTT_PORT}).json()
    wait(lambda: api.get(f"/api/broker/{b['id']}").json()["status"] == "connected", 20, 0.3, "broker connected")
    rid = api.post("/api/selection", json={"broker_id": b["id"], "pattern": "live/x"}).json()["series_id"]
    _values(rid, [(datetime.now(timezone.utc), 7.25, None)])
    ticks = []
    with httpx.stream("GET", server + "/api/live", timeout=15) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"] == "no-cache"
        event = None
        for row in r.iter_lines():
            if row.startswith("event:"):
                event = row[6:].strip()
            elif row.startswith("data:") and event == "tick":
                ticks.append(json.loads(row[5:]))
                if len(ticks) == 2:
                    break
    t = ticks[-1]
    assert t["collector"] == "ok" and t["brokers"][str(b["id"])]["status"] == "connected"
    assert t["seriesList"][str(rid)]["value"] == 7.25 and t["seriesList"][str(rid)]["time"].endswith(("+01:00", "+02:00"))
    assert t["time"].endswith(("+01:00", "+02:00"))
    assert "password" not in json.dumps(ticks).lower()


def test_live_streams_share_one_measurement(server):
    results, error = [], []

    def read():
        try:
            with httpx.stream("GET", server + "/api/live", timeout=15) as r:
                event = None
                for row in r.iter_lines():
                    if row.startswith("event:"):
                        event = row[6:].strip()
                    elif row.startswith("data:") and event == "tick":
                        results.append(json.loads(row[5:])["time"])
                        return
        except Exception as e:  # noqa: BLE001
            error.append(repr(e))

    ts = [threading.Thread(target=read) for _ in range(6)]
    [t.start() for t in ts]
    [t.join(20) for t in ts]
    assert not error and len(results) == 6
    assert len(set(results)) <= 2                                    # one reading per cycle for all streams


def test_ui_is_served_api_and_mcp_take_precedence(server):
    assert (WEB / "dist" / "index.html").exists(), "web/dist missing: build first (bash tests/run.sh oberflaeche does that)"
    r = httpx.get(server + "/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"] and "<title>METR</title>" in r.text
    assert "MQTT-Statistik" not in r.text                               # product name in the UI is only METR
    assert httpx.get(server + "/api/status").headers["content-type"].startswith("application/json")
    # With an allowed host (agent access in the test) GET /mcp opens an event stream: read only the head, do not wait
    with httpx.stream("GET", server + "/mcp", timeout=10) as m:
        assert "text/html" not in m.headers.get("content-type", "") and m.status_code != 404


def test_default_theme_of_the_installation_is_embedded_in_html(server):
    """Default per installation: setting in the server, on serving index.html in the <html> tag (no flicker)."""
    try:
        r = httpx.get(server + "/")
        assert 'data-theme="tahini" data-theme-default="tahini"' in r.text and r.headers["cache-control"] == "no-cache"
        assert httpx.get(server + "/api/appearance").json() == {"defaultValue": "tahini", "themes": ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"], "style": "open", "styles": ["open", "glass", "tiles"], "finish": "instrument", "finishes": ["flat", "layers", "material", "instrument"], "customThemes": []}
        assert httpx.put(server + "/api/appearance", json={"defaultValue": "purple"}).status_code == 422
        assert httpx.put(server + "/api/appearance", json={"defaultValue": "pomelo"}).json()["defaultValue"] == "pomelo"
        for path in ("/", "/index.html"):
            assert 'data-theme="pomelo" data-theme-default="pomelo"' in httpx.get(server + path).text
        assert httpx.get(server + "/api/info").json()["default_theme"] == "pomelo"
        assert 'data-style="open" data-style-default="open"' in httpx.get(server + "/").text
        assert httpx.put(server + "/api/appearance", json={"defaultValue": "pomelo", "style": "rounded"}).status_code == 422
        assert httpx.put(server + "/api/appearance", json={"defaultValue": "pomelo", "style": "glass"}).json()["style"] == "glass"
        assert 'data-style="glass" data-style-default="glass"' in httpx.get(server + "/").text and httpx.get(server + "/api/info").json()["default_style"] == "glass"
        # finish: default gauge (new and existing installations without an entry), storable, in the <html> tag and in /api/info
        assert 'data-finish="instrument" data-finish-default="instrument"' in r.text and httpx.get(server + "/api/info").json()["default_finish"] == "instrument"
        assert httpx.put(server + "/api/appearance", json={"defaultValue": "pomelo", "finish": "deep"}).status_code == 422
        for w in ("flat", "layers", "material", "instrument"):
            assert httpx.put(server + "/api/appearance", json={"defaultValue": "pomelo", "finish": w}).json()["finish"] == w
            assert f'data-finish="{w}" data-finish-default="{w}"' in httpx.get(server + "/").text and httpx.get(server + "/api/info").json()["default_finish"] == w
        assert httpx.put(server + "/api/appearance", json={"defaultValue": "pomelo", "style": "open"}).json()["finish"] == "instrument"   # without a value the finish stays
        # the script in the head honors a valid browser choice (precedence) and comes before all modules
        header = r.text.split("</head>")[0]
        assert 'localStorage.getItem("metr.theme")' in header and header.index("metr.theme") < header.index('type="module"')
        assert 'localStorage.getItem("metr.finish")' in header and header.index("metr.finish") < header.index('type="module"')
    finally:
        httpx.put(server + "/api/appearance", json={"defaultValue": "tahini", "style": "open", "finish": "instrument"})


# ---------- Theme designer: custom themes and palettes ----------
def _css(tid, color="#123456"):
    """CSS as from the derivation in the browser (shortened): only rules for the custom ID"""
    return (f':root[data-theme="{tid}"] {{\n  --base: {color};\n  --schatten-1: 0 1px 2px rgba(1,2,3,0.12);\n}}\n'
            f':root[data-theme="{tid}"][data-style="glass"] .panel, :root[data-theme="{tid}"][data-style="glass"] .menu {{ --glas-panel: rgba(1,2,3,0.75); }}\n')


def test_custom_themes_create_change_embed_as_default_delete(api):
    """Custom themes (designer): three colors and the CSS derived in the browser; the server checks and embeds the default."""
    from app.api import system
    for pf in (system._custom_buffer, system._theme_buffer, system._style_buffer):
        pf.update(time=0.0, value=None)
    assert api.get("/api/appearance").json()["customThemes"] == []
    tid = "custom-test0001"
    new_value = {"id": tid, "name": "  Mein   Theme ", "base": "#dbd3bc", "card": "#1D2137", "accent": "#FF6216", "css": _css(tid)}
    r = api.post("/api/appearance/customThemes", json=new_value)
    assert r.status_code == 201 and r.json() == {"id": tid, "name": "Mein Theme", "base": "#DBD3BC", "card": "#1D2137", "accent": "#FF6216"}
    assert api.post("/api/appearance/customThemes", json=new_value).status_code == 409
    second = {**new_value, "id": "custom-test0002", "css": _css("custom-test0002")}
    for wrong in ({"base": "red"}, {"accent": "#12345"}, {"name": ""}, {"name": "x" * 41}, {"name": "a\x07b"}, {"id": "tahini"}, {"id": "custom-X!"},
                   {"css": _css(tid)}, {"css": "</style><script>alert(1)</script>"}, {"css": _css("custom-test0002") + "\\"},
                   {"css": _css("custom-test0002") + ':root[data-theme="tahini"] { --base: #000; }'}, {"css": ""}, {"css": _css("custom-test0002") + " " * 60000}):
        assert api.post("/api/appearance/customThemes", json={**second, **wrong}).status_code == 422, wrong
    assert [e["id"] for e in api.get("/api/appearance").json()["customThemes"]] == [tid]
    # rename without new CSS; new colors only with new CSS
    assert api.patch(f"/api/appearance/customThemes/{tid}", json={"name": "Evening"}).json()["name"] == "Evening"
    assert api.patch(f"/api/appearance/customThemes/{tid}", json={"base": "#000000"}).status_code == 422
    assert api.patch(f"/api/appearance/customThemes/{tid}", json={"base": "#0a0a0a", "css": _css(tid, "#0A0A0A")}).json()["base"] == "#0A0A0A"
    assert api.patch("/api/appearance/customThemes/custom-missing00", json={"name": "x"}).status_code == 404
    # as installation default; an unknown custom theme is rejected
    assert api.put("/api/appearance", json={"defaultValue": "custom-missing00"}).status_code == 422
    d = api.put("/api/appearance", json={"defaultValue": tid}).json()
    assert d["defaultValue"] == tid and d["customThemes"][0]["name"] == "Evening" and "css" not in d["customThemes"][0]
    # start page: default in the <html> tag, IDs of the custom themes, names and colors as JSON, CSS of the default as <style>
    api.patch(f"/api/appearance/customThemes/{tid}", json={"name": "</script><b>x"})
    html = system.index_with_theme('<!doctype html><html lang="de" data-theme="tahini"><head><script>a</script></head><body></body></html>')
    assert f'data-theme="{tid}" data-theme-default="{tid}"' in html and f'data-themes-custom="{tid}"' in html
    assert f'<style id="metr-default-theme">:root[data-theme="{tid}"]' in html and html.index("metr-default-theme") < html.index("</head>")
    raw = html.split('id="metr-custom-themes">')[1].split("</script>")[0]
    assert json.loads(raw)[0]["name"] == "</script><b>x" and "<b>" not in html   # the name cannot break out of the script
    # delete: if it was the default, Tahini applies again
    assert api.delete(f"/api/appearance/customThemes/{tid}").status_code == 204
    assert api.delete(f"/api/appearance/customThemes/{tid}").status_code == 404
    d = api.get("/api/appearance").json()
    assert d["customThemes"] == [] and d["defaultValue"] == "tahini"
    html = system.index_with_theme('<html lang="de"><head></head></html>')
    assert 'data-theme="tahini"' in html and 'data-themes-custom=""' in html and "metr-custom-themes" not in html


BADGES = ["apple", "slack", "notion", "instagram", "framer", "spotify", "netflix", "airbnb", "stripe", "figma", "discord", "twitch",
          "dropbox", "linear", "snapchat", "pinterest", "reddit", "linkedin", "whatsapp", "twitter", "google", "facebook", "microsoft",
          "amazon", "youtube", "tiktok", "brand", "uiuxaadi"]


def test_palettes_of_the_designer_without_brand_names():
    """Palettes from the template: 220 palettes of four colors each in eleven groups plus the six METR themes; no brands in the product."""
    text = (WEB / "src" / "theme" / "palettes.json").read_text()
    pal = json.loads(text)
    groups = pal["groups"]
    assert [g["id"] for g in groups] == ["metr", "digital", "warm", "ocean", "wald", "pastel", "neon", "dark", "retro", "luxury", "nature", "business"]
    all_items = [p for g in groups for p in g["palettes"]]
    assert len(all_items) == 226 and len({p["id"] for p in all_items}) == 226 and len({p["name"] for p in all_items}) == 226
    for g in groups:
        assert len(g["palettes"]) == (6 if g["id"] == "metr" else 20)
        for p in g["palettes"]:
            assert len(p["colors"]) == (3 if g["id"] == "metr" else 4) and all(re.fullmatch(r"#[0-9A-F]{6}", f) for f in p["colors"]), p
    hit = [m for m in BADGES if re.search(r"\b" + m + r"\b", text, re.I)]
    assert not hit, hit
    # group names for the UI are central in the dictionaries i18n/de.ts and i18n/en.ts
    for file in ("de.ts", "en.ts"):
        i18n = (WEB / "src" / "i18n" / file).read_text()
        assert all(f"{g['id']}: " in i18n for g in groups), file


def test_timezone_of_the_installation_also_in_the_ui():
    """METR_TIMEZONE also applies on the web: time.ts and window.ts take the time zone from /api/info, no hard-coded Europe/Berlin."""
    time, window = (WEB / "src" / "time.ts").read_text(), (WEB / "src" / "window.ts").read_text()
    assert "setWindowTimezone(tz)" in time and "export function setWindowTimezone" in window
    assert "setTimezone(i.timezone)" in (WEB / "src" / "Access.tsx").read_text()
    for p in (WEB / "src").rglob("*.ts*"):
        t = p.read_text()
        assert "Berliner Zeit</" not in t and "Uhr, Berliner Zeit" not in t, p


def test_no_publish_in_the_ui():
    hit = []
    for p in list((WEB / "src").rglob("*.ts*")):
        for i, z in enumerate(p.read_text().splitlines(), 1):
            if re.search(r"\bpublish\b", z, re.I):
                hit.append(f"{p.name}:{i}")
    assert hit == [], hit


# ---------- Interaction patterns in the browser against the real stack ----------
class Sender(threading.Thread):
    """The test device: publishes values every second (only the tests may publish)."""

    def __init__(self, start_counter):
        super().__init__(daemon=True)
        self.stop_ = threading.Event()
        self.counter = start_counter
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ui-device")
        self.c.connect_async(MQTT_HOST, MQTT_PORT)
        self.c.loop_start()

    def run(self):
        n = 0
        while not self.stop_.wait(1.0):
            n += 1
            self.counter += 0.05
            for t, p in [("source-a/group-1/temperature", f"{21 + 2 * math.sin(n / 7):.2f}"),
                         ("source-b/group-2/power", f"{1400 + 900 * math.sin(n / 11):.0f}"),
                         ("source-b/group-2/energy", f"{self.counter:.2f}"),
                         ("source-a/group-3/status", "on" if (n // 20) % 2 == 0 else "off"),
                         ("source-a/group-1/data", json.dumps({"humidity": round(48 + 9 * math.sin(n / 13), 1), "pressure": 1012.4, "mode": "auto"})),
                         ("source-a/group-3/notice", "Beispieltext"),
                         ("source-b/group-2/voltage", f"{231 + math.sin(n):.1f}"),
                         ("source-b/group-4/brightness", f"{340 + 20 * math.sin(n / 5):.0f}"),
                         ("source-b/group-4/toggle", str((n // 15) % 2)),
                         # numbers as levels and a leaf "total", like counters with many sublevels
                         ("source-c/2/total", f"{n * 0.5:.1f}"), ("source-c/18/total", f"{n * 1.5:.1f}"),
                         ("source-c/19/total", f"{n * 2.5:.1f}"), ("source-c/20/total", f"{n * 0.1:.1f}"),
                         ("source-c/2/phase/l1", f"{230 + math.sin(n):.1f}")]:
                try:
                    self.c.publish(t, p, qos=0)
                except Exception:  # noqa: BLE001 (broker briefly gone: next cycle)
                    pass

    def stop(self):
        self.stop_.set()
        self.c.loop_stop()


def _long_counter(rid, days, end_at="51 hours", end_value=5200.0):
    """Counter readings hourly over `tage` days up to `ende`, ending at `end_value` (the history continues there):
    consumption per hour with daily and annual cycle, always positive; delta like in the collector. Directly in the database."""
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("SET session_replication_role = replica")
        c.execute("WITH g AS (SELECT t, 0.45 + 0.3 * sin(extract(epoch FROM t) / 86400 * 2 * pi()) "
                  "+ 0.2 * cos(extract(epoch FROM t) / 86400 / 365.25 * 2 * pi()) + 0.1 * sin(extract(epoch FROM t) / 86400 / 3.1) AS d "
                  f"FROM generate_series(now() - interval '{int(days)} days', now() - %s::interval, interval '1 hour') t), "
                  "s AS (SELECT t, d, sum(d) OVER (ORDER BY t) AS c, sum(d) OVER () AS ges, row_number() OVER (ORDER BY t) AS n FROM g) "
                  "INSERT INTO reading (series_id, time, value, delta) SELECT %s, t, %s - ges + c, CASE WHEN n = 1 THEN NULL ELSE d END FROM s",
                  (end_at, rid, end_value))
        c.execute("SET session_replication_role = DEFAULT")
        c.execute("UPDATE reading m SET prev_value = x.pw, prev_time = x.pz FROM (SELECT series_id, time, lag(value) OVER w AS pw, "
                  "lag(time) OVER w AS pz FROM reading WHERE series_id = %s WINDOW w AS (PARTITION BY series_id ORDER BY time)) x "
                  "WHERE m.series_id = x.series_id AND m.time = x.time AND m.series_id = %s AND m.prev_time IS DISTINCT FROM x.pz",
                  (rid, rid))


def _history_before(api, rid, basis, amp, kind, step_min=5, hours=50, phase=0.0):
    """Two days of history so that "yesterday", zoom and metrics show something. Returns the last value."""
    now = datetime.now(timezone.utc) - timedelta(minutes=2)
    n = hours * 60 // step_min
    points, total = [], basis
    for k in range(n, -1, -1):
        t = now - timedelta(minutes=k * step_min)
        tag = (t.timestamp() / 86400) * 2 * math.pi
        if kind == "state":
            w, d = float(math.sin(t.timestamp() / 5400 + phase) > 0.15), None
        elif kind == "counter":
            total += amp
            w, d = round(total, 2), amp
        else:
            w, d = round(basis + amp * math.sin(tag + phase) + amp * 0.2 * math.sin(t.timestamp() / 700), 2), None
        points.append((t, w, d))
    _values(rid, points)
    return points[-1][1]


def test_interaction_patterns_in_browser(server, tmp_path):
    assert (WEB / "dist" / "index.html").exists(), "web/dist missing"
    api = httpx.Client(base_url=server, timeout=15)
    b = api.post("/api/broker", json={"name": "Broker 1", "host": MQTT_HOST, "port": MQTT_PORT, "username": "reader", "password": "nur-im-test"}).json()
    wait(lambda: api.get(f"/api/broker/{b['id']}").json()["status"] == "connected", 20, 0.3, "broker connected")
    selection = [("source-a/group-1/temperature", "", "gauge", 21, 2.4, "number"), ("source-b/group-2/power", "", "gauge", 1400, 900, "number"),
               ("source-b/group-2/energy", "", "counter", 5200, 0.05, "counter"), ("source-a/group-3/status", "", "gauge", 0, 1, "state"),
               ("source-a/group-1/data", "humidity", "gauge", 48, 9, "number")]
    last_counter = 0
    _without_retention()   # over a year of history (periods year, 365 days): raw values older than 90 days stay in the test
    for topic, field, kind, basis, amp, vtype in selection:
        rid = api.post("/api/selection", json={"broker_id": b["id"], "pattern": topic, "field": field, "kind": kind}).json()["series_id"]
        w = _history_before(api, rid, basis, amp, "state" if vtype == "state" else kind)
        if kind == "counter":
            last_counter = w
        if topic.endswith("temperature"):   # temperature: 400 days hourly before that (annual cycle, daily cycle), for year, month, band
            _long_history([rid], 400, basis=basis - 0.1 * rid, year=6, tag=amp, end_at="51 hours")
        if kind == "counter":               # counter: 400 days of readings before that (consumption per day, month, year; costs; comparison previous month and previous year)
            _long_counter(rid, 400, end_value=basis)
        if vtype == "state":              # state: 400 days, for the share of "on" per hour and day
            _long_history([rid], 400, state=True, end_at="51 hours")
    _refresh_metrics()
    sender = Sender(last_counter)
    sender.start()
    try:
        ready(api, b["id"], lambda t, p: sender.c.publish(t, p, qos=0))
        wait(lambda: any(t["topic"] == "source-b/group-4/toggle" for t in api.get(f"/api/broker/{b['id']}/tree").json()["topics"]), 20, 0.5, "topics in the tree")
        if os.environ.get("METR_TEST_UI_KEEP"):   # development aid: leave the stack up for manual experiments and single scripts
            print("STACK_URL", server, flush=True)
            time.sleep(int(os.environ["METR_TEST_UI_KEEP"]))
        r = subprocess.run(["node", "dev/interaction-test.mjs", "--api", server, "--mqtt", MQTT, "--stack", WRAPPER, *(["--images", os.environ["METR_TEST_UI_SCREENSHOTS"]] if os.environ.get("METR_TEST_UI_SCREENSHOTS") else [])], cwd=WEB,
                           capture_output=True, text=True, timeout=1400)
    finally:
        sender.stop()
    output = pathlib.Path(os.environ.get("METR_TEST_UI_OUTPUT", tmp_path / "interaction-patterns.txt"))
    output.write_text(r.stdout + r.stderr)
    failed = [z for z in r.stdout.splitlines() if "FAILED" in z]
    assert r.returncode == 0 and not failed, "\n".join(failed) + "\n" + r.stdout[-1500:] + r.stderr[-1500:]
    last = [z for z in r.stdout.splitlines() if "passed," in z][-1]
    print(last)
    assert int(last.split()[0]) >= 100   # the prototype had 78 assertions; here more


def test_alias_by_patch_is_never_overwritten_by_automation(api):
    """Alias = field name. The manual alias (PATCH) is in meta_manual; the metadata automation only fills default names."""
    from app import db
    from app import metadata as md
    b = create_broker(api)
    a, c2 = (api.post("/api/selection", json={"broker_id": b["id"], "pattern": t}).json()["series_id"] for t in ("h/mixer_data", "h/return_flow"))
    api.patch(f"/api/series/{a}", json={"name": "Vorlauf Heizkreis"})
    ha = {(b["id"], "h/mixer_data", ""): {"name": "Automatikname"}, (b["id"], "h/return_flow", ""): {"name": "Rücklauf (Discovery)"}}
    with db.connect() as c:
        md.backfill(c, ha)
    assert api.get(f"/api/series/{a}").json()["name"] == "Vorlauf Heizkreis"            # alias remains
    assert api.get(f"/api/series/{c2}").json()["name"] == "Rücklauf (Discovery)"        # without an alias the automation may fill it
    assert sql("SELECT meta_manual FROM series WHERE id=%s", (a,))[0][0] == ["name"]
    api.patch(f"/api/series/{c2}", json={"name": "Mein Rücklauf"})                      # alias later: automation and agent stay out
    with db.connect() as c:
        md.backfill(c, ha)
    assert api.get(f"/api/series/{c2}").json()["name"] == "Mein Rücklauf"


def test_time_window_day_boundary_summer_time_build():
    """Period "day" (calendar day, Berlin time), 23- and 25-hour days, build-up from the first value: pure logic in web/src/window.ts."""
    r = subprocess.run(["node", "dev/window-test.mjs"], cwd=WEB, capture_output=True, text=True, timeout=60)
    print(r.stdout[-300:])
    assert r.returncode == 0 and "0 failed" in r.stdout, r.stdout[-1500:] + r.stderr[-800:]
    assert int(r.stdout.split("passed,")[0].split()[-1]) >= 29


def test_metadata_page_marks_automatic_fields():
    """The field carries "automatisch" as long as it is pre-filled and unchanged; the API delivers meta_auto."""
    source = (WEB / "src" / "Settings.tsx").read_text()
    assert 'auto("unit")' in source and 'auto("description")' in source and 'auto("name")' in source
    assert "metaAuto.includes(k) && r[k] === f[k]" in source and "T.settings.metaAuto" in source
    assert 'metaAuto: "automatisch"' in (WEB / "src" / "i18n" / "de.ts").read_text()
    assert "meta_auto" in (WEB / "src" / "api.ts").read_text()


@pytest.mark.parametrize("language", ["de", "en"])
def test_access_in_the_browser(fresh, key, tmp_path, language):
    """Third-party installation in the browser: login, forced change, update notice (GitHub mock), MCP key, logout."""
    import http.server
    import json as _json
    assert (WEB / "dist" / "index.html").exists(), "web/dist missing"

    class GitHub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            b = _json.dumps({"tag_name": "v1.1.0", "html_url": "https://github.com/example/metr-telemetry/releases/tag/v1.1.0", "body": "Neu"}).encode()
            self.send_response(200 if self.path == "/repos/example/metr-telemetry/releases/latest" else 404)
            self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)

        def log_message(self, *a):
            pass
    gh = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
    threading.Thread(target=gh.serve_forever, daemon=True).start()
    port = free_port()
    env = dict(os.environ, METR_DB_URL=DB_URL, METR_SECRET_KEY_FILE=str(key), METR_WEB_DIST=str(WEB / "dist"), METR_PORT=str(port),
               METR_LOGIN="on", METR_MCP_NO_TOKEN="off", METR_BASE_URL=f"http://127.0.0.1:{port}", METR_BUILD_VERSION="1.0.0",
               METR_UPDATE_CHECK="on", METR_UPDATE_REPO="example/metr-telemetry", METR_UPDATE_API_URL=f"http://127.0.0.1:{gh.server_port}",
               METR_READER_PASSWORD="reader-access-test", METR_AGENT_PASSWORD="agent-access-test")
    env.pop("METR_LANGUAGE", None)   # third-party installation without METR_LANGUAGE: language from the browser
    log = open(tmp_path / "api.log", "ab")
    p = subprocess.Popen([sys.executable, "-m", "app.start"], cwd=PROJECT, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        wait(lambda: httpx.get(url + "/api/login", timeout=3).status_code == 200, 60, 0.3, "API started")
        r = subprocess.run(["node", "dev/access-test.mjs", "--api", url, "--pw", "neues-password-access-1", "--latest", "1.1.0", "--language", language,
                            *(["--images", os.environ["METR_TEST_UI_SCREENSHOTS_I18N"]] if os.environ.get("METR_TEST_UI_SCREENSHOTS_I18N") else [])],
                           cwd=WEB, capture_output=True, text=True, timeout=300)
        print(r.stdout)
        assert r.returncode == 0 and "FAILED" not in r.stdout, r.stdout[-2000:] + r.stderr[-1500:]
    finally:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
        log.close()
        gh.shutdown()


# ---------- Bilingual (German and English) ----------
def test_dictionaries_of_both_languages_complete_without_german_leftovers():
    """Every key in de and en, same parameter count; the English texts contain no German leftovers."""
    r = subprocess.run(["node", "dev/i18n-test.mjs"], cwd=WEB, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]


def test_index_carries_language_of_the_installation(server_without_language, monkeypatch):
    """Without METR_LANGUAGE: empty default in the <html> tag (browser decides); /api/info reports it empty."""
    html = httpx.get(server_without_language + "/").text
    assert 'data-language-default=""' in html and '<html lang="en"' in html
    assert httpx.get(server_without_language + "/api/info").json()["language"] == ""


def test_interaction_patterns_in_english(server_without_language, tmp_path):
    """Interaction patterns in English (browser en-US, installation without METR_LANGUAGE): no German leftovers, formats, language switch, CSV."""
    assert (WEB / "dist" / "index.html").exists(), "web/dist missing"
    url = server_without_language
    api = httpx.Client(base_url=url, timeout=15)
    b = api.post("/api/broker", json={"name": "Broker 1", "host": MQTT_HOST, "port": MQTT_PORT, "username": "reader", "password": "nur-im-test"}).json()
    wait(lambda: api.get(f"/api/broker/{b['id']}").json()["status"] == "connected", 20, 0.3, "broker connected")
    ids = {}
    for topic, kind, name, unit, basis, amp in [("source-a/group-1/temperature", "gauge", "Temperature 1", "°C", 21, 2.4),
                                                 ("source-b/group-2/energy", "counter", "Energy 2", "kWh", 5200, 0.05),
                                                 ("source-a/group-3/status", "gauge", "State 3", "", 0, 1)]:
        rid = api.post("/api/selection", json={"broker_id": b["id"], "pattern": topic, "kind": kind}).json()["series_id"]
        api.patch(f"/api/series/{rid}", json={"name": name, "unit": unit})
        _history_before(api, rid, basis, amp, "state" if topic.endswith("status") else kind)
        ids[name] = str(rid)
    _refresh_metrics()
    for d in api.get("/api/dashboards").json():
        api.delete(f"/api/dashboards/{d['id']}")
    f = lambda n, i: {"seriesId": ids[n], "color": f"var(--chart-{i})", "axis": "auto", "smooth": False}  # noqa: E731
    api.post("/api/dashboards", json={"name": "Overview", "layout": {"tiles": [
        {"id": "k1", "title": "Temperature", "wide": True, "comparison": False, "seriesList": [f("Temperature 1", 1), f("State 3", 3)]},
        {"id": "k2", "title": "Energy", "wide": False, "comparison": True, "seriesList": [f("Energy 2", 2)]}]}})
    sender = Sender(5300)
    sender.start()
    try:
        wait(lambda: any(t["topic"] == "source-b/group-4/toggle" for t in api.get(f"/api/broker/{b['id']}/tree").json()["topics"]), 20, 0.5, "topics in the tree")
        images = os.environ.get("METR_TEST_UI_SCREENSHOTS_I18N")
        r = subprocess.run(["node", "dev/english-test.mjs", "--api", url, *(["--images", images] if images else [])], cwd=WEB,
                           capture_output=True, text=True, timeout=600)
    finally:
        sender.stop()
    print(r.stdout[-4000:])
    failed = [z for z in r.stdout.splitlines() if "FAILED" in z]
    assert r.returncode == 0 and not failed, "\n".join(failed) + "\n" + r.stderr[-1500:]
    assert int([z for z in r.stdout.splitlines() if "passed," in z][-1].split()[0]) >= 40
