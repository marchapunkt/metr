"""Analysis: query values, correlation with offset, period comparison, anomalies.

Read-only (connection through the role `reader`). Times going out are always in Berlin time.
"""
from __future__ import annotations

import bisect
import calendar
import math
import statistics
from datetime import date, datetime, timedelta, timezone

from .i18n import t as T
from .timeutil import BERLIN, ZONE, berlin

MAX_RAW = 5000          # at most this many rows per series in one response
CONDENSED = {"5min": timedelta(minutes=5), "15min": timedelta(minutes=15)}   # fixed intervals for query_values
MIN_POINTS = 10         # below this, no correlation
CADENCE = {"5min": (timedelta(minutes=5), 72), "1h": (timedelta(hours=1), 6)}  # interval, offset steps (±6 h)
Z_THRESHOLD = 3.5
GAP_FACTOR = 3       # gap only from this multiple of the usual longest spacing (95th percentile) of the series


class InputError(ValueError):
    pass


def read_time(text: str | datetime | None, defaultValue: datetime | None = None) -> datetime:
    """Read ISO text; without a time zone, Berlin time applies."""
    if text is None or text == "":
        if defaultValue is None:
            raise InputError(T("time_missing"))
        return defaultValue
    if isinstance(text, datetime):
        dt = text
    else:
        try:
            dt = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
        except ValueError as e:
            raise InputError(T("time_unreadable", text=repr(text))) from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BERLIN)
    return dt.astimezone(timezone.utc)


MAX_DAYS = 366


def time_range(start, end, default_hours: int = 24) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    b = read_time(end, now)
    v = read_time(start, b - timedelta(hours=default_hours))
    if v >= b:
        raise InputError(T("start_before_end"))
    if b - v > timedelta(days=MAX_DAYS):
        raise InputError(T("range_long", n=MAX_DAYS))
    return v, b


# ---------- Metadata ----------
META_SQL = """SELECT r.id, r.name, r.topic, r.field, r.unit, r.description, r.room, r.tags, r.type, r.kind,
       r.broker_id, b.name AS broker, r.created,
       (SELECT min(time) FROM reading m WHERE m.series_id = r.id) AS first,
       (SELECT max(time) FROM reading m WHERE m.series_id = r.id) AS last_value,
       r.created_by, r.purpose,
       b.type AS source_type
FROM series r LEFT JOIN broker b ON b.id = r.broker_id"""


def _meta(row) -> dict:
    return {"id": row[0], "name": row[1], "alias": row[1], "topic": row[2], "field": row[3], "unit": row[4],
            "description": row[5], "room": row[6], "tags": list(row[7] or []), "type": row[8], "kind": row[9],
            "broker_id": row[10], "broker": row[11], "created": berlin(row[12]),
            "first_value": berlin(row[13]), "last_value": berlin(row[14]),
            "created_by": row[15], "purpose": row[16],
            # Source: MQTT broker or HTTP input (e.g. Loxone Miniserver); for HTTP, topic is the name that was sent.
            "source": row[11], "source_type": row[17] or "mqtt"}


def series_meta(c, series_id: int) -> dict:
    row = c.execute(META_SQL + " WHERE r.id = %s", (series_id,)).fetchone()
    if not row:
        raise InputError(T("series_unknown", rid=series_id))
    return _meta(row)


def _like(t: str) -> str:
    """Search text for ILIKE; % and _ count as characters, not as wildcards."""
    return "%" + t.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search_series(c, text: str = "", room: str = "", tag: str = "", limit: int = 50) -> dict:
    wo, p = [], []
    if text.strip():
        wo.append("(r.name ILIKE %s OR r.topic ILIKE %s OR r.description ILIKE %s OR r.field ILIKE %s)")
        p += [_like(text)] * 4
    if room.strip():
        wo.append("r.room ILIKE %s")
        p.append(_like(room))
    if tag.strip():
        wo.append("%s = ANY(r.tags)")
        p.append(tag.strip())
    sql = META_SQL + (" WHERE " + " AND ".join(wo) if wo else "") + " ORDER BY r.name, r.id LIMIT %s"
    rows = c.execute(sql, p + [max(1, min(int(limit), 200))]).fetchall()
    return {"timezone": ZONE, "count": len(rows), "seriesList": [_meta(r) for r in rows]}


# ---------- Values ----------
def condense(c, series_id: int, v: datetime, b: datetime, width: timedelta, state: bool = False) -> list[tuple]:
    """Values per time window of width `width` in the period [v, b): (time, mean, minimum, maximum, count).
    mean is time-weighted (the last value holds until the next, also a value before the window until the first value
    in it; the last value holds until the end of the window, at most until b and now). States (0/1): instead of the mean,
    the last value in the window, so that a 0/1 step shape stays."""
    start = "greatest(COALESCE(prev_time, time), time_bucket(%(br)s::interval, time), %(v)s::timestamptz)"
    end_at = "least(time_bucket(%(br)s::interval, time) + %(br)s::interval, %(b)s::timestamptz, greatest(now(), max(time)))"
    integral = (f"sum(COALESCE(prev_value, 0) * date_part('epoch', time - {start})) "
                f"+ last(value, time) * date_part('epoch', {end_at} - max(time))")
    coverage = f"sum(date_part('epoch', time - {start})) + date_part('epoch', {end_at} - max(time))"
    mean = "last(value, time)" if state else f"COALESCE(({integral}) / NULLIF({coverage}, 0), last(value, time))"
    return c.execute(f"SELECT time_bucket(%(br)s::interval, time) AS t, {mean}, min(value), max(value), count(*) "
                     "FROM reading WHERE series_id=%(r)s AND time>=%(v)s AND time<%(b)s GROUP BY t ORDER BY t",
                     {"br": width, "r": series_id, "v": v, "b": b}).fetchall()


def _hint_latest(total: int, unit: str) -> str:
    return T("hint_latest", total=total, unit=unit, max=MAX_RAW)


# ---------- Comparison at the same calendar position (like web/src/window.ts) ----------
COMPARISON_UNIT = {"previous_day": "day", "previous_week": "week", "previous_month": "month", "previous_year": "year"}
RAW_DAYS = 90   # raw values stay for 90 days (schema.sql, add_retention_policy)


def shift_calendar(dt: datetime, unit: str, n: int, clamp: bool = True) -> datetime | None:
    """The same wall-clock time n days, weeks, months or years later (n < 0: earlier) in the installation's time zone,
    DST-safe. Month and year: a day that does not exist in the target month (31st vs. 30 days, Feb 29) becomes the
    last day of the target month with clamping, otherwise None."""
    local = dt.astimezone(BERLIN)
    if unit in ("day", "week"):
        d = local.date() + timedelta(days=n * (7 if unit == "week" else 1))
    else:
        j, m = local.year + (n if unit == "year" else 0), local.month + (n if unit == "month" else 0)
        j, m = j + (m - 1) // 12, (m - 1) % 12 + 1
        last_day = calendar.monthrange(j, m)[1]
        if local.day > last_day and not clamp:
            return None
        d = date(j, m, min(local.day, last_day))
    return datetime.combine(d, local.time(), tzinfo=BERLIN).astimezone(timezone.utc)


def query_values(c, series_id: int, start=None, end=None, resolution: str = "raw", points: int = 0, comparison: str = "") -> dict:
    """Like _values; with comparison (previous_day, previous_week, previous_month, previous_year) additionally the same period at the same
    calendar position before it, same resolution. Each comparison value carries its real time and time_in_range (the
    position in the queried period; None if the day is missing there, e.g. the 31st vs. a month with 30 days)."""
    erg = _values(c, series_id, start, end, resolution, points)
    if not comparison:
        return erg
    if comparison not in COMPARISON_UNIT:
        raise InputError(T("comparison_values", values=", ".join(COMPARISON_UNIT)))
    e = COMPARISON_UNIT[comparison]
    gv = shift_calendar(datetime.fromisoformat(erg["start"]), e, -1)
    gb = shift_calendar(datetime.fromisoformat(erg["end"]), e, -1)
    g = _values(c, series_id, gv, gb, resolution, points)
    for w in g["values"]:
        z = shift_calendar(datetime.fromisoformat(w["time"]), e, 1, clamp=False)
        w["time_in_range"] = berlin(z)
    part = {"kind": comparison, "start": g["start"], "end": g["end"], "count": g["count"], "truncated": g["truncated"],
            "rule": T("comparison_rule"), "values": g["values"]}
    if resolution not in ("hour", "day") and gv < datetime.now(timezone.utc) - timedelta(days=RAW_DAYS - 1):
        part["hint"] = T("comparison_raw_old", days=RAW_DAYS)
    erg["comparison"] = part
    return erg


def _values(c, series_id: int, start=None, end=None, resolution: str = "raw", points: int = 0) -> dict:
    """resolution raw, 5min, 15min, hour or day; points (10 to MAX_RAW) condenses the whole period into that many
    windows. More than MAX_RAW rows: the newest MAX_RAW with a note (never silently the oldest)."""
    v, b = time_range(start, end)
    meta = series_meta(c, series_id)
    hint, total = "", None
    if points:
        if not (10 <= int(points) <= MAX_RAW):
            raise InputError(T("points_range", max=MAX_RAW))
        width = max((b - v) / int(points), timedelta(seconds=1))
        rows = condense(c, series_id, v, b, width, state=meta["type"] == "state")
        values = [{"time": berlin(r[0]), "value": r[1], "minimum": r[2], "maximum": r[3], "count": r[4]} for r in rows]
        return {"timezone": ZONE, "start": berlin(v), "end": berlin(b), "resolution": "points",
                "window_seconds": width.total_seconds(), "series": meta, "count": len(values), "truncated": False,
                "hint": T("points_hint"), "values": values}
    if resolution == "raw":
        total = c.execute("SELECT count(*) FROM reading WHERE series_id=%s AND time>=%s AND time<%s",
                           (series_id, v, b)).fetchone()[0]
        rows = c.execute("SELECT time, value FROM reading WHERE series_id=%s AND time>=%s AND time<%s "
                         "ORDER BY time DESC LIMIT %s", (series_id, v, b, MAX_RAW)).fetchall()[::-1]
        values = [{"time": berlin(z), "value": w} for z, w in rows]
        if total > MAX_RAW:
            hint = _hint_latest(total, T("hint_unit_raw"))
    elif resolution in CONDENSED:
        step = CONDENSED[resolution]
        v_eff = v
        if (b - v) / step > MAX_RAW:   # compute only the newest part instead of computing everything and discarding it
            v_eff = b - step * MAX_RAW
            hint = _hint_latest(math.ceil((b - v) / step), T("hint_unit_window", resolution=resolution))
        rows = condense(c, series_id, v_eff, b, step)
        values = [{"time": berlin(r[0]), "mean": r[1], "minimum": r[2], "maximum": r[3], "count": r[4]} for r in rows]
    elif resolution in ("hour", "day"):
        tab = "metrics_hourly" if resolution == "hour" else "metrics_daily"
        total = c.execute(f"SELECT count(*) FROM {tab} WHERE series_id=%s AND bucket>=%s AND bucket<%s",
                           (series_id, v, b)).fetchone()[0]
        rows = c.execute(f"SELECT bucket, minimum, maximum, mean, count, consumption, mean_raw FROM {tab} "
                         "WHERE series_id=%s AND bucket>=%s AND bucket<%s ORDER BY bucket DESC LIMIT %s",
                         (series_id, v, b, MAX_RAW)).fetchall()[::-1]
        values = [{"time": berlin(r[0]), "minimum": r[1], "maximum": r[2], "mean": r[3], "count": r[4],
                  "consumption": r[5], "mean_raw": r[6]} for r in rows]
        if total > MAX_RAW:
            hint = _hint_latest(total, T("hint_unit_metrics"))
    else:
        raise InputError(T("resolution_values"))
    erg = {"timezone": ZONE, "start": berlin(v), "end": berlin(b), "resolution": resolution,
           "series": meta, "count": len(values), "truncated": bool(hint), "values": values}
    if total is not None:
        erg["count_total"] = total
    if resolution != "raw":
        erg["mean_rule"] = T("mean_rule")
    if hint:
        erg["hint"] = hint
    return erg


# ---------- Correlation ----------
def _grid(c, series_id: int, v: datetime, b: datetime, cadence: str) -> dict[int, float]:
    """Values on a fixed grid: key = grid index (epoch / interval)."""
    step = CADENCE[cadence][0]
    if cadence == "5min":
        rows = [(r[0], r[1]) for r in condense(c, series_id, v, b, step)]
    else:
        rows = c.execute("SELECT bucket, mean FROM metrics_hourly WHERE series_id=%s AND bucket>=%s "
                         "AND bucket<%s ORDER BY bucket", (series_id, v, b)).fetchall()
    s = int(step.total_seconds())
    return {int(t.timestamp()) // s: float(w) for t, w in rows if w is not None}


def pearson(pairs: list[tuple[float, float]]) -> float | None:
    n = len(pairs)
    if n < MIN_POINTS:
        return None
    ma = sum(a for a, _ in pairs) / n
    mb = sum(b for _, b in pairs) / n
    sab = sum((a - ma) * (b - mb) for a, b in pairs)
    saa = sum((a - ma) ** 2 for a, _ in pairs)
    sbb = sum((b - mb) ** 2 for _, b in pairs)
    if saa <= 0 or sbb <= 0:
        return None
    return max(-1.0, min(1.0, sab / math.sqrt(saa * sbb)))


def correlation_grid(a: dict[int, float], b: dict[int, float], steps: int, step_min: int) -> dict:
    """Offset v>0: b(t+v) is paired with a(t) (b follows a by v)."""
    erg = []
    for k in range(-steps, steps + 1):
        pairs = [(w, b[t + k]) for t, w in a.items() if (t + k) in b]
        r = pearson(pairs)
        erg.append({"offset_minutes": k * step_min, "correlation": None if r is None else round(r, 4),
                    "points": len(pairs)})
    valid = [e for e in erg if e["correlation"] is not None]
    null = next(e for e in erg if e["offset_minutes"] == 0)
    best = max(valid, key=lambda e: (abs(e["correlation"]), -abs(e["offset_minutes"]))) if valid else None
    return {"offset_0": null, "best_offset": best, "offsets": erg}


def correlate(c, series_a: int, series_b: int, start=None, end=None, cadence: str = "5min") -> dict:
    if cadence not in CADENCE:
        raise InputError(T("cadence_values"))
    v, b = time_range(start, end, default_hours=72 if cadence == "5min" else 24 * 14)
    if cadence == "5min" and b - v > timedelta(days=30):
        raise InputError(T("cadence_5min_max"))
    ma, mb = series_meta(c, series_a), series_meta(c, series_b)
    step, steps = CADENCE[cadence]
    smin = int(step.total_seconds() // 60)
    res = correlation_grid(_grid(c, series_a, v, b, cadence), _grid(c, series_b, v, b, cadence), steps, smin)
    return {"timezone": ZONE, "start": berlin(v), "end": berlin(b), "cadence": cadence,
            "max_offset_minutes": steps * smin,
            "offset_rule": T("offset_rule"),
            "series_a": ma, "series_b": mb, "correlation_offset_0": res["offset_0"]["correlation"],
            "points_offset_0": res["offset_0"]["points"], "best_offset": res["best_offset"],
            "offsets": res["offsets"],
            "hint": T("correlation_hint")}


# ---------- Period comparison ----------
def _metrics(c, series_id: int, v: datetime, b: datetime) -> dict:
    # Mean time-weighted over all hours: sum of the integrals divided by the sum of the covered seconds
    r = c.execute("SELECT min(minimum), max(maximum), sum(integral)/NULLIF(sum(coverage),0), sum(count), "
                  "sum(consumption) FROM metrics_hourly WHERE series_id=%s AND bucket>=%s AND bucket<%s",
                  (series_id, v, b)).fetchone()
    return {"start": berlin(v), "end": berlin(b), "minimum": r[0], "maximum": r[1], "mean": r[2],
            "count": int(r[3] or 0), "consumption": r[4]}


def _calendar_duration(v: datetime, b: datetime) -> timedelta:
    """Duration by Berlin wall clock (DST changes do not count)."""
    return b.astimezone(BERLIN).replace(tzinfo=None) - v.astimezone(BERLIN).replace(tzinfo=None)


def compare_periods(c, series_id: int, start1, end1, start2, end2) -> dict:
    v1, b1 = time_range(start1, end1)
    v2, b2 = time_range(start2, end2)
    if _calendar_duration(v1, b1) != _calendar_duration(v2, b2):
        raise InputError(T("equal_length"))
    meta = series_meta(c, series_id)
    k1, k2 = _metrics(c, series_id, v1, b1), _metrics(c, series_id, v2, b2)
    diff = {}
    for f in ("minimum", "maximum", "mean", "count", "consumption"):
        x, y = k1[f], k2[f]
        if x is None or y is None:
            diff[f] = {"difference": None, "percent": None}
        else:
            diff[f] = {"difference": y - x, "percent": None if x == 0 else round((y - x) / abs(x) * 100, 2)}
    return {"timezone": ZONE, "series": meta, "range_1": k1, "range_2": k2,
            "difference_2_minus_1": diff}


# ---------- Anomalies ----------
def robust_z(x: float, basis: list[float]) -> float | None:
    med = statistics.median(basis)
    mad = statistics.median(abs(y - med) for y in basis)
    if mad > 0:
        return 0.6745 * (x - med) / mad
    mad_mean = sum(abs(y - med) for y in basis) / len(basis)
    if mad_mean > 0:
        return (x - med) / (1.253314 * mad_mean)
    return None if x == med else math.copysign(math.inf, x - med)


def find_anomalies(c, series_id: int, start=None, end=None, z_threshold: float = Z_THRESHOLD,
                            gap_hours: int = 2) -> dict:
    v, b = time_range(start, end, default_hours=24 * 7)
    meta = series_meta(c, series_id)
    window_start = v - timedelta(weeks=4)
    rows = c.execute("SELECT bucket, mean FROM metrics_hourly WHERE series_id=%s AND bucket>=%s AND bucket<%s "
                     "ORDER BY bucket", (series_id, window_start, b)).fetchall()
    hours = {t: float(m) for t, m in rows if m is not None}
    # Deviations: same hour of day (Berlin time) over the last four weeks
    by_hour: dict[int, list[tuple[datetime, float]]] = {}
    for t, m in hours.items():
        by_hour.setdefault(t.astimezone(BERLIN).hour, []).append((t, m))
    deviations = []
    for t, m in sorted(hours.items()):
        if not (v <= t < b):
            continue
        items = by_hour[t.astimezone(BERLIN).hour]
        i1 = bisect.bisect_left(items, t, key=lambda e: e[0])
        i0 = bisect.bisect_left(items, t - timedelta(weeks=4), key=lambda e: e[0])
        basis = [y for _, y in items[i0:i1]]
        if len(basis) < 7:
            continue
        z = robust_z(m, basis)
        if z is not None and abs(z) >= z_threshold:
            deviations.append({"time": berlin(t), "mean": m, "comparison_median": statistics.median(basis),
                                 "robust_z": None if math.isinf(z) else round(z, 2), "base_count": len(basis)})
    # Gaps: inner (missing hourly metrics between two values), at the end (from the last value to now or to the
    # period end: a series that went silent) and at the start (only if the series already had values before).
    im = sorted(t for t in hours if v <= t < b)
    spacing = _usual_gap(c, series_id, b, sorted(hours))
    threshold = timedelta(hours=gap_hours)
    if spacing is not None:
        threshold = max(threshold, timedelta(seconds=GAP_FACTOR * spacing))
    gaps = []
    for t0, t1 in zip(im, im[1:]):
        missing = int((t1 - t0).total_seconds() // 3600) - 1
        if missing >= gap_hours and timedelta(hours=missing) >= threshold:
            gaps.append({"start": berlin(t0 + timedelta(hours=1)), "end": berlin(t1), "missing_hours": missing,
                            "kind": "inside"})
    now = datetime.now(timezone.utc)
    end_at = min(b, now)
    last_value = _edge(c, series_id, "max", "<", end_at)
    if last_value is not None and end_at > v:
        first_in = _edge(c, series_id, "min", ">=", v, end_at)
        before = _edge(c, series_id, "max", "<", v)
        if first_in is not None and before is not None and first_in > v and first_in - before >= threshold:
            gaps.insert(0, {"start": berlin(v), "end": berlin(first_in), "kind": "start",
                               "missing_hours": int((first_in - v).total_seconds() // 3600)})
        if end_at - last_value >= threshold:
            from_time = max(last_value, v)
            gaps.append({"start": berlin(from_time), "end": berlin(end_at), "kind": "end",
                            "open": now - end_at < timedelta(minutes=1),   # reaches up to now (series went silent)
                            "missing_hours": int((end_at - from_time).total_seconds() // 3600)})
    # Jumps: change between consecutive hours, robust against the usual change
    jumps = []
    diffs = [(t1, hours[t1] - hours[t0]) for t0, t1 in zip(im, im[1:]) if t1 - t0 == timedelta(hours=1)]
    if len(diffs) >= 12:
        values = [d for _, d in diffs]
        med = statistics.median(values)
        mad = statistics.median(abs(d - med) for d in values)
        if mad > 0:
            for t1, d in diffs:
                z = 0.6745 * (d - med) / mad
                if abs(z) >= max(z_threshold, 6.0):
                    jumps.append({"time": berlin(t1), "change": d, "robust_z": round(z, 2)})
    return {"timezone": ZONE, "start": berlin(v), "end": berlin(b), "series": meta,
            "z_threshold": z_threshold, "deviations": deviations, "gaps": gaps, "jumps": jumps,
            "usual_gap_seconds": None if spacing is None else round(spacing, 1),
            "gap_from_hours": round(threshold.total_seconds() / 3600, 2),
            "rule": T("anomaly_rule", h=gap_hours, factor=GAP_FACTOR)}


def _usual_gap(c, series_id: int, b: datetime, hours: list[datetime]) -> float | None:
    """Usual longest spacing between two values in seconds (95th percentile of the last 2000 spacings before b).
    Series that send only on change have long usual spacings and so report no false gaps. If the raw values are
    already deleted, the spacings of the hourly metrics count."""
    p95, n = c.execute("SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY d), count(*) FROM (SELECT "
                       "date_part('epoch', time - prev_time) AS d FROM reading WHERE series_id=%s AND time<%s "
                       "AND prev_time IS NOT NULL ORDER BY time DESC LIMIT 2000) x", (series_id, b)).fetchone()
    if n and n >= 20:
        return float(p95)
    spacings = sorted((t1 - t0).total_seconds() for t0, t1 in zip(hours, hours[1:]))
    if len(spacings) < 5:
        return None
    return spacings[min(len(spacings) - 1, int(0.95 * len(spacings)))]


def _edge(c, series_id: int, fn: str, op: str, t: datetime, end: datetime | None = None) -> datetime | None:
    """First/last value before or from t: from the raw values, otherwise (retention) from the hourly metrics."""
    extra, p = ("AND time<%s", [end]) if end else ("", [])
    r = c.execute(f"SELECT {fn}(time) FROM reading WHERE series_id=%s AND time {op} %s {extra}",
                  [series_id, t, *p]).fetchone()[0]
    if r is not None:
        return r
    extra = "AND bucket<%s" if end else ""
    r = c.execute(f"SELECT {fn}(bucket) FROM metrics_hourly WHERE series_id=%s AND bucket {op} %s {extra}",
                  [series_id, t, *p]).fetchone()[0]
    if r is None:
        return None
    return r + timedelta(hours=1) if fn == "max" else max(r, t)
