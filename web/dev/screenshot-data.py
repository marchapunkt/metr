#!/usr/bin/env python3
"""Helper script for web/dev/screenshots.mjs: prepares the test database and fills it with neutral sample data.

Usage (from the project folder, with the Python environment of the tests):
  python web/dev/screenshot-data.py init      --db <URL> --key <Datei>
  python web/dev/screenshot-data.py befuellen --db <URL> --api <URL> --mqtt <host:port>
`init` sets up the schema of the throwaway database anew and creates the key (never call it against a real database).
`befuellen` creates broker, series, fifteen days of history, price series, two dashboards and writes the last values
as JSON to standard output (so the live messages continue from there).
All names, topics and addresses are made up (example addresses only from 192.0.2.0/24).
"""
import argparse
import json
import math
import os
import pathlib
import random
import sys
from datetime import datetime, timedelta, timezone

PROJECT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))

DAYS = 15   # 7 days visible plus previous week for the comparison


def smooth(t, period_h, phase_h=0.0):
    return math.sin((t.timestamp() / 3600 - phase_h) / period_h * 2 * math.pi)


def time_of_day(t_local_h, peak, width):
    """Bell curve around the hour `spitze` (0..1)."""
    d = min(abs(t_local_h - peak), 24 - abs(t_local_h - peak))
    return math.exp(-(d / width) ** 2)


def history(end_at, step_min):
    n = DAYS * 24 * 60 // step_min
    return [end_at - timedelta(minutes=k * step_min) for k in range(n, -1, -1)]


def local_h(t):
    from zoneinfo import ZoneInfo
    l = t.astimezone(ZoneInfo("Europe/Berlin"))
    return l.hour + l.minute / 60


def day_index(t, end_at):
    return int((end_at - t).total_seconds() // 86400)


def create(end_at):
    """All series as a list of (time, value, delta)."""
    rng = random.Random(42)
    weather = [rng.uniform(-3, 3) for _ in range(DAYS + 2)]            # daily offset of the outdoor temperature
    clouds = [0.9, 0.25, 0.8, 1.0, 0.5, 0.95, 0.7, 0.85, 0.6]              # sun share per day

    # Outdoor temperature: 10-minute grid
    outdoor, living_room, solar, wp = [], [], [], []
    for t in history(end_at, 10):
        h, i = local_h(t), day_index(t, end_at)
        outdoor.append((t, round(5 + weather[i] + 5.5 * time_of_day(h, 15, 6) - 2 + 0.3 * smooth(t, 1.7), 2), None))
        # Living room: heating keeps 20 to 22 degrees, slightly warmer in the evening, sun in the afternoon
        living_room.append((t, round(20.4 + 0.9 * time_of_day(h, 19, 3.5) + 0.5 * time_of_day(h, 14, 3) + 0.12 * smooth(t, 0.9), 2), None))
        sun = max(0.0, math.sin((h - 7.5) / 9.5 * math.pi)) if 7.5 < h < 17 else 0.0
        solar.append((t, round(max(0.0, 4200 * sun ** 1.3 * clouds[i % len(clouds)] * (1 + 0.1 * smooth(t, 0.6))), 0), None))
        # Heat pump: cycling operation, stronger in the morning and evening, more in the cold
        last = 0.25 + 0.55 * time_of_day(h, 6.5, 2.2) + 0.45 * time_of_day(h, 19, 3) + 0.04 * max(0, 8 - weather[i])
        an = smooth(t, 1.1) > 0.9 - 1.4 * last
        wp.append((t, round(1200 + 700 * last + 80 * smooth(t, 0.4), 0) if an else round(35 + 6 * smooth(t, 0.3), 0), None))

    # Counter hourly (consumption in kWh per hour = heat pump plus base load)
    hp_hour = {}
    for t, w, _ in wp:
        hp_hour.setdefault(t.replace(minute=0, second=0, microsecond=0), []).append(w)
    counter, total, first = [], 14230.0, True
    for t in [end_at.replace(minute=0, second=0, microsecond=0) - timedelta(hours=k) for k in range(DAYS * 24, -1, -1)]:
        h = local_h(t)
        consumption = 0.18 + 0.35 * time_of_day(h, 19, 3) + 0.15 * time_of_day(h, 7, 1.5) + sum(hp_hour.get(t, [60])) / len(hp_hour.get(t, [60])) / 1000
        consumption = round(consumption + 0.03 * smooth(t, 3), 3)
        total = round(total + consumption, 3)
        counter.append((t, total, None if first else consumption))
        first = False

    # Price series: ct per kWh, hourly, evening peak, slightly different each day
    price = []
    for t in [end_at.replace(minute=0, second=0, microsecond=0) - timedelta(hours=k) for k in range(DAYS * 24, -1, -1)]:
        h, i = local_h(t), day_index(t, end_at)
        price.append((t, round(27 + 4 * weather[i] / 3 + 7 * time_of_day(h, 18.5, 2.5) - 4 * time_of_day(h, 13, 2.5), 2), None))
    return {"outdoor": outdoor, "living": living_room, "solar": solar, "hp": wp, "meter": counter, "price": price}


SERIES = [
    # key, topic, name, unit, kind, room, tags
    ("living", "home/living-room/temperature", "Living room temperature", "°C", "gauge", "Living room", ["climate"]),
    ("hp", "home/heat-pump/power", "Heat pump power", "W", "gauge", "Utility room", ["heating", "energy"]),
    ("meter", "home/meter/energy", "Energy meter", "kWh", "counter", "Utility room", ["energy"]),
    ("outdoor", "home/outdoor/temperature", "Outdoor temperature", "°C", "gauge", "Outdoors", ["climate"]),
    ("solar", "home/solar/power", "Solar generation", "W", "gauge", "Roof", ["energy"]),
    ("price", "home/tariff/price", "Electricity price", "ct", "gauge", "Utility room", ["energy"]),
]
# further topics only for the topic tree (no series), published live
TREE_TOPICS = ["home/living-room/humidity", "home/bedroom/temperature", "home/bedroom/humidity", "home/kitchen/temperature",
               "home/heat-pump/state", "home/heat-pump/flow-temperature", "home/meter/voltage", "home/meter/power",
               "home/outdoor/humidity", "home/outdoor/wind-speed", "home/solar/energy-today", "home/garden/soil-moisture"]


def init(a):
    os.environ["METR_DB_URL"] = a.db
    from app import db, secret
    db.reset()
    db.apply()
    if not pathlib.Path(a.key).exists():
        secret.new_value(a.key)
    print("init ok")


def fill(a):
    import httpx
    import psycopg
    api = httpx.Client(base_url=a.api, timeout=30)
    host, port = a.mqtt.split(":")
    b = api.post("/api/broker", json={"name": "Home broker", "host": host, "port": int(port)})
    b.raise_for_status()
    bid = b.json()["id"]
    end_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    data = create(end_at)
    ids = {}
    for k, topic, name, unit, kind, room, tags in SERIES:
        r = api.post("/api/selection", json={"broker_id": bid, "pattern": topic, "field": "", "kind": kind})
        r.raise_for_status()
        rid = r.json()["series_id"]
        api.patch(f"/api/series/{rid}", json={"name": name, "unit": unit, "kind": kind, "room": room, "tags": tags,
                                                "description": ""}).raise_for_status()
        ids[k] = rid
    # Counter: import, price from the price series (cents per kWh)
    api.patch(f"/api/series/{ids['meter']}", json={"direction": "consumption", "price_kind": "series", "price_series": ids["price"],
                                                    "price_unit": "ct"}).raise_for_status()
    with psycopg.connect(a.db, autocommit=True) as c:
        c.execute("SET session_replication_role = replica")           # without row triggers (fast), predecessors afterwards set-based
        for k, points in data.items():
            c.cursor().executemany("INSERT INTO reading (series_id, time, value, delta) VALUES (%s,%s,%s,%s)",
                                   [(ids[k], z, w, d) for z, w, d in points])
        c.execute("SET session_replication_role = DEFAULT")
        all_items = list(ids.values())
        c.execute("UPDATE reading m SET prev_value = x.pw, prev_time = x.pz FROM (SELECT series_id, time, lag(value) OVER w AS pw, "
                  "lag(time) OVER w AS pz FROM reading WHERE series_id = ANY(%s) WINDOW w AS (PARTITION BY series_id ORDER BY time)) x "
                  "WHERE m.series_id = x.series_id AND m.time = x.time AND m.series_id = ANY(%s) AND m.prev_time IS DISTINCT FROM x.pz",
                  (all_items, all_items))
        for v in ("metrics_hourly", "metrics_daily"):
            c.execute(f"CALL refresh_continuous_aggregate('{v}', NULL, now() - interval '1 hour')")
    # Dashboards (names and titles in English)
    for d in api.get("/api/dashboards").json():
        api.delete(f"/api/dashboards/{d['id']}")
    f = lambda k, i, kind=None, axis="auto", smooth=False: {"seriesId": str(ids[k]), "color": f"var(--chart-{i})", "axis": axis,  # noqa: E731
                                                       "smooth": smooth, **({"kind": kind} if kind else {})}
    api.post("/api/dashboards", json={"name": "Home", "layout": {
        "metrics": [str(ids[k]) for k in ("living", "hp", "outdoor", "solar")],
        "tiles": [
            {"id": "k1", "title": "Temperatures", "wide": True, "comparison": False, "seriesList": [f("living", 1, smooth=True), f("outdoor", 2, smooth=True)]},
            {"id": "k2", "title": "Heat pump and solar power", "wide": True, "comparison": False, "seriesList": [f("hp", 3), f("solar", 4)]},
            {"id": "k3", "title": "Energy consumption", "wide": False, "comparison": False, "seriesList": [f("meter", 5, "consumption")]},
            {"id": "k4", "title": "Energy cost", "wide": False, "comparison": False, "seriesList": [f("meter", 6, "cost")]},
        ]}}).raise_for_status()
    api.post("/api/dashboards", json={"name": "Comparison", "layout": {
        "metrics": [str(ids[k]) for k in ("outdoor", "living", "hp")],
        "tiles": [
            {"id": "k5", "title": "Heat pump power", "wide": True, "comparison": True, "seriesList": [f("hp", 3, smooth=True)]},
            {"id": "k6", "title": "Outdoor temperature", "wide": True, "comparison": True, "seriesList": [f("outdoor", 2, smooth=True)]},
        ]}}).raise_for_status()
    last = {k: points[-1][1] for k, points in data.items()}
    print(json.dumps({"broker": bid, "ids": ids, "last": last, "tree": TREE_TOPICS,
                      "topics": {k: t for k, t, *_ in SERIES}}))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["init", "fill"])
    p.add_argument("--db", required=True)
    p.add_argument("--key")
    p.add_argument("--api")
    p.add_argument("--mqtt")
    a = p.parse_args()
    init(a) if a.command == "init" else fill(a)
