"""UI API: dashboards, live stream (SSE), CSV export, overview, retention.

Read-only toward the brokers; writes go only to the app's own database.
"""
import asyncio
import csv
import io
import json
import re
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import quote

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .. import db
from . import ingest
from ..i18n import language, t as T
from ..timeutil import BERLIN, ZONE, berlin

router = APIRouter()
LAYOUT_MAX = 50_000   # characters; a dashboard layout is small. Stays under 64 KiB, the limit for saving when the page closes (fetch keepalive)


def conn():
    return db.connect()


# ---------- Dashboards ----------
class DashboardIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    layout: dict = Field(default_factory=dict)


def _dashboard(r) -> dict:
    return {"id": r[0], "name": r[1], "layout": r[2], "updated": berlin(r[3]), "created_by": r[4], "purpose": r[5]}


D_SQL = "id, name, layout, updated, created_by, purpose"


def _check_layout(layout: dict) -> None:
    if len(json.dumps(layout)) > LAYOUT_MAX:
        raise HTTPException(413, T("layout_large"))


@router.get("/api/dashboards")
def dashboards_list():
    with conn() as k:
        return [_dashboard(r) for r in k.execute(f"SELECT {D_SQL} FROM dashboard ORDER BY id")]


@router.post("/api/dashboards", status_code=201)
def dashboard_new(d: DashboardIn):
    _check_layout(d.layout)
    with conn() as k:
        r = k.execute(f"INSERT INTO dashboard (name, layout) VALUES (%s,%s) RETURNING {D_SQL}",
                      (d.name, Jsonb(d.layout))).fetchone()
    return _dashboard(r)


@router.put("/api/dashboards/{did}")
def save_dashboard(did: int, d: DashboardIn):
    _check_layout(d.layout)
    with conn() as k:
        r = k.execute("UPDATE dashboard SET name=%s, layout=%s, updated=now() WHERE id=%s "
                      f"RETURNING {D_SQL}", (d.name, Jsonb(d.layout), did)).fetchone()
    if not r:
        raise HTTPException(404, T("dashboard_missing"))
    return _dashboard(r)


@router.delete("/api/dashboards/{did}", status_code=204)
def delete_dashboard(did: int):
    with conn() as k:
        if k.execute("DELETE FROM dashboard WHERE id=%s RETURNING id", (did,)).fetchone() is None:
            raise HTTPException(404, T("dashboard_missing"))


# ---------- Live stream (SSE) ----------
LIVE_TICK = 2.0
LIVE_MAX = 50          # concurrent streams; above that 503 (no login, hence an upper limit)
_live = {"open": 0, "at": 0.0, "data": None}
_live_lock = asyncio.Lock()


def _tick(collector) -> dict:
    code, c = collector("/status")
    with conn() as k:
        rows = k.execute("SELECT r.id, m.time, m.value FROM series r CROSS JOIN LATERAL "
                         "(SELECT time, value FROM reading WHERE series_id=r.id ORDER BY time DESC LIMIT 1) m").fetchall()
        http = ingest.status_http(k)   # HTTP ingest: status from the database, not from the collector
    return {"time": berlin(datetime.now(timezone.utc)),
            "collector": "ok" if c else "unreachable",
            "brokers": {**(c or {}).get("brokers", {}), **http},
            "seriesList": {str(i): {"time": berlin(z), "value": w} for i, z, w in rows}}


async def _shared(collector) -> dict:
    """One reading per tick for all streams; the database connection lives only for the duration of the query."""
    async with _live_lock:
        if _live["data"] is None or time.monotonic() - _live["at"] >= LIVE_TICK * 0.75:
            _live["data"] = await asyncio.to_thread(_tick, collector)
            _live["at"] = time.monotonic()
        return _live["data"]


@router.get("/api/live")
async def live(request: Request):
    """Server-Sent Events: every 2 s an event `tick` with broker status and the latest value per series."""
    from starlette.background import BackgroundTask
    from . import main   # late import: main includes this router
    if _live["open"] >= LIVE_MAX:
        raise HTTPException(503, T("live_too_many"))
    _live["open"] += 1   # count immediately (check and count with no pause in between), release exactly once
    free = {"yes": False}

    def release():
        if not free["yes"]:
            free["yes"] = True
            _live["open"] -= 1

    async def electricity():
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    data = await _shared(main.collector)
                    yield f"event: tick\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                except psycopg.Error:
                    yield "event: error\ndata: {\"database\": \"error\"}\n\n"
                await asyncio.sleep(LIVE_TICK)
        finally:
            release()

    return StreamingResponse(electricity(), media_type="text/event-stream", background=BackgroundTask(release),
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- Overview: latest value, metrics of the last hour, trend ----------
OVERVIEW_TTL = 5.0   # seconds; all open tabs share one computation
_overview = {"at": 0.0, "data": None}
_overview_lock = threading.Lock()


@router.get("/api/overview")
def overview():
    with _overview_lock:
        if _overview["data"] is None or time.monotonic() - _overview["at"] >= OVERVIEW_TTL:
            _overview["data"] = _compute_overview()
            _overview["at"] = time.monotonic()
        return _overview["data"]


def _compute_overview():
    with conn() as k:
        rows = k.execute(
            "SELECT r.id, l.time, l.value, s.minimum, s.maximum, s.mean, s.count, s.consumption FROM series r "
            "LEFT JOIN LATERAL (SELECT time, value FROM reading WHERE series_id=r.id ORDER BY time DESC LIMIT 1) l ON true "
            "LEFT JOIN LATERAL (SELECT min(value) minimum, max(value) maximum, avg(value) mean, count(*) count, "
            "sum(delta) consumption FROM reading WHERE series_id=r.id AND time >= now() - interval '1 hour') s ON true "
            "ORDER BY r.id").fetchall()
        history: dict[int, list[float]] = {}
        # trend from the hourly metrics (small), not from the raw values
        for rid, value in k.execute("SELECT series_id, mean FROM metrics_hourly WHERE bucket >= now() - interval '12 hours' ORDER BY series_id, bucket"):
            history.setdefault(rid, []).append(value)
    return [{"series_id": i, "last_time": berlin(z), "last_value": w, "hour": {
                "minimum": mi, "maximum": ma, "mean": me, "count": n, "consumption": v},
             "history": history.get(i, [])} for i, z, w, mi, ma, me, n, v in rows]


# ---------- Metrics (tiles at the top of the dashboard): comparison with yesterday at the same time, anomaly ----------
METRIC_MAX = 12
THRESHOLD_SIGMA = 2.0       # anomalous from 2 standard deviations of the last 7 days at the same time of day (daily mean in a window of plus/minus 30 minutes)
THRESHOLD_SPAN = 0.10     # fallback with fewer than 3 days of data: deviation from yesterday above 10 % of the range of the last 24 hours


COMPARISON_INTERVAL = {"previous_day": "1 day", "previous_week": "7 days", "previous_month": "1 month", "previous_year": "1 year"}


def _reference(k, rid: int, comparison: str) -> tuple:
    """Value at the same calendar position (wall-clock time in the installation's time zone) one day, one week, one month
    or one year earlier: nearest raw value within plus/minus 30 minutes, otherwise (raw values deleted after 90 days) the
    hourly mean of that hour. Returns (value, time, source) or (None, None, None)."""
    ref = "WITH r AS (SELECT ((now() AT TIME ZONE %s) - %s::interval) AT TIME ZONE %s AS t) "
    parts = (ZONE, COMPARISON_INTERVAL[comparison], ZONE, rid)
    g = k.execute(ref + "SELECT m.time, m.value FROM reading m, r WHERE m.series_id=%s "
                  "AND m.time BETWEEN r.t - interval '30 minutes' AND r.t + interval '30 minutes' "
                  "ORDER BY abs(extract(epoch FROM m.time - r.t)) LIMIT 1", parts).fetchone()
    if g:
        return g[1], berlin(g[0]), "raw"
    h = k.execute(ref + "SELECT s.bucket, s.mean FROM metrics_hourly s, r WHERE s.series_id=%s "
                  "AND s.bucket = time_bucket(interval '1 hour', r.t) AND s.mean IS NOT NULL", parts).fetchone()
    return (h[1], berlin(h[0]), "hour") if h else (None, None, None)


def _metric(k, rid: int, type: str, comparison: str = "previous_day") -> dict:
    now = k.execute("SELECT time, value FROM reading WHERE series_id=%s ORDER BY time DESC LIMIT 1", (rid,)).fetchone()
    erg = {"series_id": rid, "time": berlin(now[0]) if now else None, "value": now[1] if now else None,
           "yesterday": None, "yesterday_time": None, "comparison": comparison, "reference": None, "reference_time": None, "reference_source": None,
           "since": None, "anomalous": False, "z": None, "base": ""}
    if not now:
        return erg
    if type == "state":
        # States have no difference: since when the current state has held
        s = k.execute("SELECT min(time) FROM reading WHERE series_id=%s AND time > COALESCE((SELECT max(time) FROM reading "
                      "WHERE series_id=%s AND value <> %s), '-infinity'::timestamptz)", (rid, rid, now[1])).fetchone()[0]
        erg["since"] = berlin(s) if s else None
        return erg
    g = k.execute("SELECT time, value FROM reading WHERE series_id=%s AND time BETWEEN now() - interval '24 hours 30 minutes' "
                  "AND now() - interval '23 hours 30 minutes' ORDER BY abs(extract(epoch FROM time - (now() - interval '24 hours'))) "
                  "LIMIT 1", (rid,)).fetchone()
    if g:
        erg["yesterday"], erg["yesterday_time"] = g[1], berlin(g[0])
    erg["reference"], erg["reference_time"], erg["reference_source"] = _reference(k, rid, comparison)
    days = [w for (w,) in k.execute(
        "WITH f AS (SELECT now() - k * interval '1 day' AS t FROM generate_series(1, 7) k) SELECT avg(m.value) FROM f JOIN reading m "
        "ON m.series_id=%s AND m.time BETWEEN f.t - interval '30 minutes' AND f.t + interval '30 minutes' GROUP BY f.t", (rid,)) if w is not None]
    if len(days) >= 3:
        mean = sum(days) / len(days)
        sd = (sum((x - mean) ** 2 for x in days) / (len(days) - 1)) ** 0.5
        if sd > 0:
            erg["z"] = (now[1] - mean) / sd
            erg["anomalous"] = abs(erg["z"]) > THRESHOLD_SIGMA
            erg["base"] = T("anomaly_sigma", deviation=f"{abs(erg['z']):.1f}", n=len(days))
            return erg
    if g:
        lo, hi = k.execute("SELECT min(value), max(value) FROM reading WHERE series_id=%s AND time >= now() - interval '24 hours'", (rid,)).fetchone()
        if hi is not None and hi > lo and abs(now[1] - g[1]) > THRESHOLD_SPAN * (hi - lo):
            erg["anomalous"], erg["base"] = True, T("anomaly_span")
    return erg


@router.get("/api/metrics")
def metrics(series_list: str = Query("", alias="seriesList", max_length=300), comparison: Literal["previous_day", "previous_week", "previous_month", "previous_year"] = "previous_day"):
    """Metrics per series: latest value, yesterday (24 hours earlier, as before) and reference for the chosen comparison
    (same calendar position one day, one week, one month or one year earlier), anomaly, for states since."""
    try:
        ids = [int(x) for x in series_list.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(422, T("series_list"))
    out = []
    with conn() as k:
        for rid in list(dict.fromkeys(ids))[:METRIC_MAX]:
            r = k.execute("SELECT type FROM series WHERE id=%s", (rid,)).fetchone()
            if r:
                out.append(_metric(k, rid, r[0], comparison))
    return out


# ---------- Retention ----------
@router.get("/api/retention")
def retention():
    with conn() as k:
        total = k.execute("SELECT pg_database_size(current_database())").fetchone()[0]
        raw = k.execute("SELECT coalesce(hypertable_size('reading'), 0)").fetchone()[0]
        kz = k.execute(
            "SELECT coalesce(sum(hypertable_size(format('%I.%I', materialization_hypertable_schema, "
            "materialization_hypertable_name)::regclass)), 0) FROM timescaledb_information.continuous_aggregates").fetchone()[0]
        deadline = k.execute("SELECT config->>'drop_after' FROM timescaledb_information.jobs "
                          "WHERE proc_name='policy_retention' AND hypertable_name='reading'").fetchone()
    m = re.match(r"(\d+) days?", deadline[0]) if deadline and deadline[0] else None
    return {"raw_days": int(m.group(1)) if m else None, "metrics": "unlimited",
            "database_bytes": int(total), "raw_bytes": int(raw), "metric_bytes": int(kz),
            # measured on the app container's file system; in the compose setup it is on the same drive as the database data directory
            "free_bytes": shutil.disk_usage("/").free}


# ---------- CSV export (timestamps in Berlin time) ----------
CSV_ROWS_MAX = 200_000   # rows from the database per export, across all series combined
FILENAME = re.compile(r"[^\w\-]+", re.UNICODE)


def _number(v, decimal: str = "comma") -> str:
    if v is None:
        return ""
    z = repr(float(v)).removesuffix(".0")
    return z.replace(".", ",") if decimal == "comma" else z


def _neutralize_formula(text: str) -> str:
    """Spreadsheet programs run cells that start with = + - @ as formulas: series names can be topics."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _sec(z: datetime) -> str:
    return z.astimezone(BERLIN).strftime("%Y-%m-%d %H:%M:%S")


@router.get("/api/export.csv")
def export_csv(series_list: str = Query(alias="seriesList", min_length=1, max_length=300), start: datetime | None = None, end: datetime | None = None,
               level: Literal["raw", "hour", "day"] = "raw", name: str = Query("export", max_length=80),
               separator: Literal["semicolon", "comma", "tab"] | None = None, decimal: Literal["comma", "point"] | None = None):
    """One column per series (metric levels: minimum, maximum, mean), UTF-8 with BOM. Default by request language:
    de = separator `;` and decimal comma, en = separator `,` and decimal point; separator and decimal override."""
    de = language() == "de"
    separator = separator or ("semicolon" if de else "comma")
    decimal = decimal or ("comma" if de else "point")
    try:
        ids = [int(x) for x in series_list.split(",")]
    except ValueError:
        raise HTTPException(422, T("series_numbers"))
    if len(ids) > 12:
        raise HTTPException(422, T("series_max12"))
    start = start.replace(tzinfo=BERLIN) if start and start.tzinfo is None else start
    end = end.replace(tzinfo=BERLIN) if end and end.tzinfo is None else end
    header, table_rows, read = [T("csv_time", zone=ZONE)], {}, 0
    with conn() as k:
        for column, rid in enumerate(ids):
            r = k.execute("SELECT name, unit, kind FROM series WHERE id=%s", (rid,)).fetchone()
            if not r:
                raise HTTPException(404, T("series_id_missing", rid=rid))
            title = r[0] + (f" [{r[1]}]" if r[1] else "")
            if level == "raw":
                fields = [("", "value")]
                rows = k.execute("SELECT time, value FROM reading WHERE series_id=%s AND (%s::timestamptz IS NULL OR time>=%s) "
                                 "AND (%s::timestamptz IS NULL OR time<%s) ORDER BY time LIMIT %s",
                                 (rid, start, start, end, end, CSV_ROWS_MAX + 1 - read)).fetchall()
            else:
                tab = "metrics_hourly" if level == "hour" else "metrics_daily"
                fields = [(" " + T("csv_minimum"), "minimum"), (" " + T("csv_maximum"), "maximum"), (" " + T("csv_mean"), "mean")]
                sel = "bucket, minimum, maximum, mean"
                if r[2] == "counter":
                    fields.append((" " + T("csv_consumption"), "consumption"))
                    sel += ", consumption"
                rows = k.execute(f"SELECT {sel} FROM {tab} WHERE series_id=%s AND (%s::timestamptz IS NULL OR bucket>=%s) "
                                 "AND (%s::timestamptz IS NULL OR bucket<%s) ORDER BY bucket LIMIT %s",
                                 (rid, start, start, end, end, CSV_ROWS_MAX + 1 - read)).fetchall()
            read += len(rows)
            if read > CSV_ROWS_MAX:    # total across all series; the output is built in memory
                raise HTTPException(413, T("csv_too_many"))
            header.extend(title + f[0] for f in fields)
            for row in rows:
                z = table_rows.setdefault(row[0].astimezone(timezone.utc), {})
                for n in range(len(fields)):
                    z[len(header) - len(fields) + n] = row[1 + n]
    output = io.StringIO()
    w = csv.writer(output, delimiter={"semicolon": ";", "comma": ",", "tab": "\t"}[separator], lineterminator="\n")
    w.writerow([_neutralize_formula(h) for h in header])
    for time in sorted(table_rows):   # ordered and merged by the exact instant (UTC); displayed in Berlin time
        w.writerow([_sec(time)] + [_number(table_rows[time].get(i), decimal) for i in range(1, len(header))])
    filename = "chart-" + (FILENAME.sub("-", name).strip("-") or "export") + ".csv"
    ascii_name = filename.encode("ascii", "replace").decode().replace("?", "_")
    return Response("\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"})


# ---------- Consumption and cost (bars, metrics, totals; computation in app/cost.py) ----------
def _input(f):
    from ..analysis import InputError
    try:
        return f()
    except InputError as e:
        raise HTTPException(422, str(e))


@router.get("/api/consumption")
def consumption(series_list: str = Query(alias="seriesList", min_length=1, max_length=400), start: datetime | None = None, end: datetime | None = None,
              interval: Literal["hour", "day", "week", "month", "year"] = "day"):
    """Per series and grid interval (start in the installation's time zone): counters with consumption and amount (cost or,
    for generation, revenue; null without a price), gauges with time-weighted mean. Compact for the bars:
    zeilen = [[beginn, consumption, betrag, mean, consumption_without_price]]. Times without an offset count as installation time."""
    from .. import cost
    ids = _input(lambda: cost._ids(series_list.split(",")))
    with conn() as k:
        erg = _input(lambda: cost.calculate(k, ids, start, end, interval))
    out = {}
    for r in erg["seriesList"]:
        field = "earnings" if r["direction"] == "generation" else "cost"
        out[str(r["series"]["id"])] = {
            "direction": r["direction"], "price_kind": r["price"]["kind"], "total": r["total"],
            "table_rows": [[z["time"], z["consumption"], z.get(field), z.get("mean"), z.get("consumption_without_price", 0)] for z in r["table_rows"]]}
    return {"interval": interval, "start": erg["start"], "end": erg["end"], "currency": "EUR", "seriesList": out, "total": erg["total"]}


@router.get("/api/cost/metrics")
def cost_metrics(comparison: Literal["previous_day", "previous_week", "previous_month", "previous_year"] = "previous_day"):
    """Cost, revenue and net of all counters with a price: today, this week, this month, this year so far, each against
    the preceding period of equal length (chosen comparison, at least the period itself)."""
    from .. import cost
    with conn() as k:
        return _input(lambda: cost.metrics(k, comparison))
