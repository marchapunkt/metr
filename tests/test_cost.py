"""Consumption and costs: grid, daily counter across midnight, fixed price, price from a series with
hourly change (no preview prices), generation as yield, metrics with comparison, kind change re-rates existing
values, rounding only in the display. Calculation in the database (app/cost.py) against the test stack."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
import pytest

from conftest import DB_URL, create_broker, sql

B = ZoneInfo("Europe/Berlin")


def _series(api, topic, kind="counter", unit="kWh", name=None):
    b = api.get("/api/broker").json()
    bid = b[0]["id"] if b else create_broker(api)["id"]
    rid = api.post("/api/selection", json={"broker_id": bid, "pattern": topic, "kind": kind}).json()["series_id"]
    api.patch(f"/api/series/{rid}", json={"unit": unit, "name": name or topic})
    return rid


def _values(rid, points):
    """punkte: [(time, value, delta)] directly into the database (triggers set the predecessor)."""
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.cursor().executemany("INSERT INTO reading (series_id, time, value, delta) VALUES (%s,%s,%s,%s)",
                               [(rid, z, w, d) for z, w, d in points])


def _refresh():
    for v in ("metrics_hourly", "metrics_daily"):
        sql(f"CALL refresh_continuous_aggregate('{v}', NULL, now())", fetch=False)


def _counter_sequence(start, hours, step=1.0, value=100.0):
    """One value per hour (UTC), each increment `schritt`; the first value without delta lies one hour earlier."""
    points = [(start - timedelta(hours=1), value, None)]
    for k in range(hours):
        value += step
        points.append((start + timedelta(hours=k, minutes=30), value, step))
    return points


def _rows(api, rid, start, end, interval):
    r = api.get("/api/consumption", params={"seriesList": rid, "start": start.isoformat(), "end": end.isoformat(), "interval": interval})
    assert r.status_code == 200, r.text
    return r.json()["seriesList"][str(rid)]


# ---------- Grid and fixed price ----------
def test_interval_day_week_month_with_summer_time_end_and_fixed_price(api):
    rid = _series(api, "z/electricity")
    assert api.patch(f"/api/series/{rid}", json={"price_kind": "fixed", "price_fixed": 0.32}).status_code == 200
    start = datetime(2026, 10, 24, tzinfo=B)                       # Sat 24.10., Sun 25.10. (25 hours), Mon 26.10.
    end_at = datetime(2026, 10, 27, tzinfo=B)
    hours = int((end_at.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds() // 3600)
    assert hours == 73
    _values(rid, _counter_sequence(start.astimezone(timezone.utc), hours))
    _values(rid, [(datetime(2026, 10, 31, 23, 30, tzinfo=B), 200.0, 1.0), (datetime(2026, 11, 1, 0, 30, tzinfo=B), 201.0, 1.0)])
    _refresh()
    month_start, month_end = datetime(2026, 10, 1, tzinfo=B), datetime(2026, 11, 2, tzinfo=B)
    tag = _rows(api, rid, start, end_at, "day")
    assert [z[0] for z in tag["table_rows"]] == ["2026-10-24T00:00:00+02:00", "2026-10-25T00:00:00+02:00", "2026-10-26T00:00:00+01:00"]
    assert [z[1] for z in tag["table_rows"]] == [24, 25, 24]                        # day with 25 hours
    assert [z[2] for z in tag["table_rows"]] == pytest.approx([7.68, 8.0, 7.68])   # costs = consumption × 0.32 €
    week = _rows(api, rid, start, end_at, "week")
    assert [(z[0][:10], z[1]) for z in week["table_rows"]] == [("2026-10-19", 49), ("2026-10-26", 24)]   # week from Monday
    month = _rows(api, rid, month_start, month_end, "month")
    assert [(z[0], z[1]) for z in month["table_rows"]] == [("2026-10-01T00:00:00+02:00", 74), ("2026-11-01T00:00:00+01:00", 1)]
    assert month["total"]["cost"] == pytest.approx(75 * 0.32)
    hour = _rows(api, rid, datetime(2026, 10, 25, tzinfo=B), datetime(2026, 10, 26, tzinfo=B), "hour")
    assert len(hour["table_rows"]) == 25 and all(z[1] == 1 for z in hour["table_rows"])   # changeover: two "2 o'clock" hours kept apart
    year = _rows(api, rid, datetime(2026, 1, 1, tzinfo=B), datetime(2026, 12, 1, tzinfo=B), "year")
    assert [(z[0], z[1]) for z in year["table_rows"]] == [("2026-01-01T00:00:00+01:00", 75)]
    assert api.get("/api/consumption", params={"seriesList": rid, "interval": "quarter"}).status_code == 422


def test_gauge_as_bar_returns_time_weighted_mean(api):
    rid = _series(api, "m/temp", kind="gauge", unit="°C")
    t0 = datetime(2026, 11, 10, tzinfo=B)
    _values(rid, [(t0, 10.0, None), (t0 + timedelta(hours=6), 20.0, None), (t0 + timedelta(hours=24), 20.0, None)])
    _refresh()
    z = _rows(api, rid, t0, t0 + timedelta(days=1), "day")["table_rows"]
    assert len(z) == 1 and z[0][1] is None and z[0][2] is None
    assert z[0][3] == pytest.approx((6 * 10 + 18 * 20) / 24)                      # 6 h at 10 °C, 18 h at 20 °C


# ---------- Daily counter across midnight; kind change re-rates existing values ----------
def test_daily_counter_over_midnight_after_change_to_counter(api):
    rid = _series(api, "pv/yieldday", kind="gauge")
    day1, day2 = datetime(2026, 11, 20, tzinfo=B), datetime(2026, 11, 21, tzinfo=B)
    values = []
    for t, stand in ((day1, [0.0, 0.4, 1.8, 3.1, 3.3]), (day2, [0.0, 0.0, 0.7, 2.2, 2.9])):   # 06, 10, 13, 16, 22 o'clock
        for h, v in zip((6, 10, 13, 16, 22), stand):
            values.append((t + timedelta(hours=h), v, None))
    values.insert(5, (day2 + timedelta(minutes=5), 0.0, None))                     # reset shortly after midnight
    _values(rid, values)
    _refresh()
    assert _rows(api, rid, day1, day2 + timedelta(days=1), "day")["table_rows"][0][1] is None   # gauge: no consumption
    r = api.patch(f"/api/series/{rid}", params={"wait": "true"}, json={"kind": "counter"})
    assert r.status_code == 200 and r.json()["kind"] == "counter" and "kind" in r.json()["meta_manual"]
    deltas = [d for (d,) in sql("SELECT delta FROM reading WHERE series_id=%s ORDER BY time", (rid,))]
    assert deltas[0] is None and all(d is not None and d >= 0 for d in deltas[1:])
    days = _rows(api, rid, day1, day2 + timedelta(days=1), "day")["table_rows"]
    # day 1: from the first value (0.0) to 3.3; day 2: restart at 0, to 2.9. No phantom consumption at the reset.
    assert [z[1] for z in days] == pytest.approx([3.3, 2.9])
    # back to gauge: increments drop out, metrics follow
    api.patch(f"/api/series/{rid}", params={"wait": "true"}, json={"kind": "gauge"})
    assert sql("SELECT count(*) FROM reading WHERE series_id=%s AND delta IS NOT NULL", (rid,))[0][0] == 0
    assert all(z[1] is None for z in _rows(api, rid, day1, day2 + timedelta(days=1), "day")["table_rows"])


# ---------- Price from a series: hourly change, no preview prices ----------
def test_price_from_series_per_hour_without_preview(api):
    counter = _series(api, "z/network")
    price = _series(api, "price/relprices/0/total", kind="gauge", unit="ct/kWh")
    t = datetime(2026, 11, 18, tzinfo=B)
    h = lambda hour, minute=0: t + timedelta(hours=hour, minutes=minute)   # noqa: E731
    # price of the current hour: 10:00 30 ct (reported twice), 11:00 50 ct; at 12:59 still 70 ct for 12:00.
    _values(price, [(h(10, 5), 30.0, None), (h(10, 40), 30.0, None), (h(11, 2), 50.0, None), (h(12, 59), 70.0, None)])
    # consumption: 10:00 1 kWh, 11:00 2 kWh, 13:00 1 kWh (no price value arrived in hour 13)
    _values(counter, [(h(9, 50), 100.0, None), (h(10, 30), 101.0, 1.0), (h(11, 20), 102.0, 1.0), (h(11, 50), 103.0, 1.0),
                     (h(13, 30), 104.0, 1.0)])
    _refresh()
    assert api.patch(f"/api/series/{counter}", json={"price_kind": "series", "price_series": price, "price_unit": "ct"}).status_code == 200
    with psycopg.connect(DB_URL, autocommit=True) as c:
        from app import cost
        erg = cost.calculate(c, [counter], h(0), h(24), "hour")
    table_rows = {z["time"][11:16]: z for z in erg["seriesList"][0]["table_rows"]}
    assert table_rows["10:00"]["cost"] == pytest.approx(0.30) and table_rows["11:00"]["cost"] == pytest.approx(1.00)
    assert table_rows["13:00"]["cost"] is None and table_rows["13:00"]["consumption_without_price"] == 1   # never the price of 12:59
    s = erg["seriesList"][0]["total"]
    assert s["cost"] == pytest.approx(1.30) and s["consumption_without_price"] == 1 and s["hours_without_price"] == 1
    assert s["display"] == "1,30 €" and "fehlt ein Preiswert" in erg["hint"]
    # daily grid: same calculation, summed; price series in euros: factor 1
    tag = _rows(api, counter, h(0), h(24), "day")
    assert tag["table_rows"][0][2] == pytest.approx(1.30) and tag["table_rows"][0][4] == 1
    api.patch(f"/api/series/{counter}", json={"price_unit": "eur"})
    assert _rows(api, counter, h(0), h(24), "day")["table_rows"][0][2] == pytest.approx(130.0)


def test_price_rules_of_the_api(api):
    z, m = _series(api, "z/a"), _series(api, "m/a", kind="gauge")
    assert api.patch(f"/api/series/{m}", json={"price_kind": "fixed", "price_fixed": 0.3}).status_code == 422     # counters only
    assert api.patch(f"/api/series/{z}", json={"price_kind": "fixed"}).status_code == 422                        # amount missing
    assert api.patch(f"/api/series/{z}", json={"price_kind": "series", "price_series": z}).status_code == 422    # not itself
    z2 = _series(api, "z/b")
    assert api.patch(f"/api/series/{z}", json={"price_kind": "series", "price_series": z2}).status_code == 422   # price series is not a counter
    assert api.patch(f"/api/series/{z}", json={"price_kind": "fixed", "price_fixed": -1}).status_code == 422
    r = api.patch(f"/api/series/{z}", json={"price_kind": "series", "price_series": m, "price_unit": "ct", "direction": "generation"}).json()
    assert (r["price_kind"], r["price_series"], r["price_unit"], r["direction"]) == ("series", m, "ct", "generation")
    api.delete(f"/api/selection/{api.get(f'/api/series/{m}').json()['selection_id']}")
    api.delete(f"/api/series/{m}")
    assert api.get(f"/api/series/{z}").json()["price_series"] is None                                          # price series deleted
    r = api.patch(f"/api/series/{z}", params={"wait": "true"}, json={"kind": "gauge"}).json()
    assert r["price_kind"] == "none"                                                                            # gauge: no price


# ---------- Generation, net, rounding only in the display ----------
def test_generation_as_earnings_net_and_rounding(api):
    network, pv = _series(api, "z/consumption"), _series(api, "z/pv")
    api.patch(f"/api/series/{network}", json={"price_kind": "fixed", "price_fixed": 0.3333})
    api.patch(f"/api/series/{pv}", json={"price_kind": "fixed", "price_fixed": 0.0811, "direction": "generation"})
    t = datetime(2026, 11, 12, tzinfo=B).astimezone(timezone.utc)
    _values(network, _counter_sequence(t, 10, 1.5))
    _values(pv, _counter_sequence(t, 10, 0.7))
    _refresh()
    with psycopg.connect(DB_URL, autocommit=True) as c:
        from app import cost
        erg = cost.calculate(c, [network, pv], t, t + timedelta(days=1), "day")
    k, e = 15 * 0.3333, 7 * 0.0811
    assert erg["total"]["cost"] == pytest.approx(k) and erg["total"]["earnings"] == pytest.approx(e)
    assert erg["total"]["net"] == pytest.approx(k - e)
    assert erg["seriesList"][1]["table_rows"][0]["earnings"] == pytest.approx(e) and "cost" not in erg["seriesList"][1]["table_rows"][0]
    assert erg["total"]["cost"] != round(erg["total"]["cost"], 2)                                         # stored unrounded
    assert erg["total"]["display"] == {"cost": "5,00 €", "earnings": "0,57 €", "net": "4,43 €"}
    assert [cost.display(x) for x in (0.005, 1.005, 2.675, -0.005, 1234.5, 0.0049, 0)] == \
        ["0,01 €", "1,01 €", "2,68 €", "−0,01 €", "1.234,50 €", "0,00 €", "0,00 €"]


# ---------- Metrics today, week, month, year with comparison ----------
def test_cost_metrics_with_comparison(api):
    from app import cost
    assert cost.comparison_for("today", "previous_day") == "1 day" and cost.comparison_for("today", "previous_month") == "1 month"
    assert cost.comparison_for("month", "previous_day") == "1 month" and cost.comparison_for("week", "previous_year") == "1 year"
    z = _series(api, "z/metric")
    api.patch(f"/api/series/{z}", json={"price_kind": "fixed", "price_fixed": 0.5})
    now = datetime.now(timezone.utc)
    t_today, t_yesterday = now - timedelta(minutes=5), now - timedelta(days=1, minutes=5)
    _values(z, [(now - timedelta(days=2), 10.0, None), (t_yesterday, 11.0, 1.0), (t_today, 15.0, 4.0)])
    _refresh()
    d = api.get("/api/cost/metrics", params={"comparison": "previous_day"}).json()
    assert d["seriesList"] == [z] and [p["period"] for p in d["periods"]] == ["today", "week", "month", "year"]
    today = d["periods"][0]
    if t_today.astimezone(B).date() == now.astimezone(B).date():            # (not in the first minutes after midnight)
        assert today["cost"] == pytest.approx(2.0) and today["net"] == pytest.approx(2.0)
        assert today["comparison"]["back"] == "1 day" and today["comparison"]["cost"] == pytest.approx(0.5)
        assert today["difference_net"] == pytest.approx(1.5)
    year = d["periods"][3]
    if now.astimezone(B).timetuple().tm_yday > 2:
        assert year["cost"] == pytest.approx(2.5) and year["comparison"]["back"] == "1 year"
    assert api.get("/api/cost/metrics", params={"comparison": "x"}).status_code == 422
    none = api.patch(f"/api/series/{z}", json={"price_kind": "none"})
    assert none.status_code == 200 and api.get("/api/cost/metrics").json()["seriesList"] == []
