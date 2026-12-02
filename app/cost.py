"""Consumption and costs of counters. The calculation runs in the database and is reproducible:

- Consumption of an hour = sum of the increments (delta) of the counter in that hour (metrics_hourly.consumption).
  Resets (daily counters at midnight) and outliers are already handled by the plausibility check
  (collector/value.counter_step); an increment belongs to the hour in which the new counter reading arrived.
- Price of an hour: fixed (price_fixed, euros per unit of the counter) or from a price series. From a price series the
  mean of the price values that arrived in exactly that hour applies (metrics_hourly.mean_raw). A price series like
  relprices/0/total reports the price of the current hour; a value therefore applies only to the hour in which it arrived.
  Forecast prices (relprices/1, 2, ...) and values of other hours never count, not even retroactively. If no price value
  arrived in an hour, its costs stay open (consumption_without_price, hours_without_price) instead of assuming a foreign price.
- Amount of an hour = consumption x price (price series in cents: divided by 100). The grids day, week (from Monday),
  month and year sum the hours in the installation's time zone.
- Direction consumption: the amount is cost; direction generation (generation or feed-in, e.g. PV): the amount is revenue
  at the own feed-in tariff. net = cost minus revenue. Currency is always euro.
- Assumption about the unit of a price series: many electricity-tariff sources send the gross price (energy plus taxes and
  levies) for the current hour in cents per kWh (e.g. 46), others in euros per kWh (e.g. 0.46). Therefore the default for
  price_unit is ct; eur can be chosen if the source sends euros. It always means the price series of the current hour.
- No rounding in the calculation. Commercial rounding to cents happens only for display (display()).
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

import psycopg

from .analysis import InputError, read_time
from .i18n import t as T
from .collector import value as w
from .timeutil import ZONE, berlin

log = logging.getLogger("mqtt-statistics.cost")
INTERVAL = ("hour", "day", "week", "month", "year")
_PG = {"hour": "hour", "day": "day", "week": "week", "month": "month", "year": "year"}
MAX_DAYS = 3700            # ten years of hourly metrics per query
MAX_SERIES = 40
CURRENCY = "EUR"

_SERIES_SQL = ("SELECT id, name, unit, kind, type, direction, price_kind, price_fixed, price_series, price_unit, topic, field "
              "FROM series WHERE id = ANY(%s)")


def display(amount: float | None) -> str | None:
    """Euro amount rounded commercially to cents (0.005 up, negatives mirrored), German format."""
    if amount is None:
        return None
    d = Decimal(repr(float(amount))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if d == 0:
        d = Decimal("0.00")
    whole, _, rest = f"{abs(d):.2f}".partition(".")
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    return ("−" if d < 0 else "") + ".".join(groups) + "," + rest + " €"


def _setting(row) -> dict:
    rid, name, unit, kind, type, direction, p_art, p_fixed, p_series, p_unit, topic, field = row
    price = {"kind": p_art}
    if p_art == "fixed":
        price.update({"amount_eur": p_fixed, "per": unit or "unit"})
    elif p_art == "series":
        price.update({"series_id": p_series, "unit": "ct" if p_unit == "ct" else "eur",
                      "factor_eur": 0.01 if p_unit == "ct" else 1.0})
    return {"id": rid, "name": name, "unit": unit, "kind": kind, "type": type, "direction": direction,
            "topic": topic, "field": field, "price": price}


def settings(c, ids: list[int]) -> dict[int, dict]:
    return {r[0]: _setting(r) for r in c.execute(_SERIES_SQL, (list(ids),)).fetchall()}


def _price_parameter(e: dict) -> dict:
    p = e["price"]
    if p["kind"] == "fixed" and p.get("amount_eur") is not None:
        return {"part": "fixed", "fixed": float(p["amount_eur"]), "pr": None, "factor": 1.0}
    if p["kind"] == "series" and p.get("series_id"):
        return {"part": "series", "fixed": None, "pr": int(p["series_id"]), "factor": float(p["factor_eur"])}
    return {"part": "none", "fixed": None, "pr": None, "factor": 1.0}


# One query per series: hours of the series, price of the same hour (fixed or mean of the price values of that hour),
# then summed per grid. mean: time-weighted mean (for gauges as bars).
_ROWS_SQL = """
WITH s AS (
  SELECT bucket, consumption, integral, coverage FROM metrics_hourly
   WHERE series_id = %(r)s AND bucket >= %(v)s AND bucket < %(b)s),
p AS (
  SELECT bucket, mean_raw AS price FROM metrics_hourly
   WHERE series_id = %(pr)s AND bucket >= %(v)s AND bucket < %(b)s),
x AS (
  SELECT s.bucket, s.consumption, s.integral, s.coverage,
         CASE %(part)s WHEN 'fixed' THEN %(fixed)s::float8 WHEN 'series' THEN p.price * %(factor)s::float8 END AS price
    FROM s LEFT JOIN p ON p.bucket = s.bucket)
SELECT CASE WHEN %(interval)s = 'hour' THEN bucket
            ELSE date_trunc(%(pg)s, bucket AT TIME ZONE %(z)s) AT TIME ZONE %(z)s END AS t,
       sum(consumption) AS consumption,
       sum(consumption * price) AS amount,
       COALESCE(sum(consumption) FILTER (WHERE price IS NULL AND consumption > 0), 0) AS without_price,
       count(*) FILTER (WHERE price IS NULL AND consumption > 0) AS hours_without_price,
       sum(integral) / NULLIF(sum(coverage), 0) AS mean,
       min(price) AS price_min, max(price) AS price_max, count(*) AS hours
  FROM x GROUP BY 1 ORDER BY 1
"""


# Gauges as bars: time-weighted mean per section (from grid day on, from the daily metrics: the last value holds
# until the next, also across hours without a value).
_MEAN_SQL = """
SELECT CASE WHEN %(interval)s = 'hour' THEN bucket
            ELSE date_trunc(%(pg)s, bucket AT TIME ZONE %(z)s) AT TIME ZONE %(z)s END AS t,
       NULL::float8, NULL::float8, 0::float8, 0::bigint, sum(integral) / NULLIF(sum(coverage), 0),
       NULL::float8, NULL::float8, count(*)
  FROM {tab} WHERE series_id = %(r)s AND bucket >= %(v)s AND bucket < %(b)s GROUP BY 1 ORDER BY 1
"""


def table_rows(c, e: dict, v: datetime, b: datetime, interval: str) -> list[tuple]:
    """Per grid section (start as timestamptz): consumption, amount, without_price, hours_without_price, mean,
    price_min, price_max (euros per unit), hours. Gauges: mean only."""
    if e["kind"] != "counter":
        tab = "metrics_hourly" if interval == "hour" else "metrics_daily"
        return c.execute(_MEAN_SQL.format(tab=tab), {"r": e["id"], "v": v, "b": b, "interval": interval, "pg": _PG[interval], "z": ZONE}).fetchall()
    return c.execute(_ROWS_SQL, {"r": e["id"], "v": v, "b": b, "interval": interval, "pg": _PG[interval], "z": ZONE,
                                   **_price_parameter(e)}).fetchall()


def _range(start, end) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    b = read_time(end, now)
    v = read_time(start, b - timedelta(days=1))
    v = v.replace(minute=0, second=0, microsecond=0)   # hour-exact: whole hours from the start
    if v >= b:
        raise InputError(T("start_before_end"))
    if b - v > timedelta(days=MAX_DAYS):
        raise InputError(T("range_long", n=MAX_DAYS))
    return v, b


def _ids(series_list) -> list[int]:
    if isinstance(series_list, (int, str)):
        series_list = [series_list]
    try:
        ids = list(dict.fromkeys(int(x) for x in (series_list or [])))
    except (TypeError, ValueError):
        raise InputError(T("series_list"))
    if not 1 <= len(ids) <= MAX_SERIES:
        raise InputError(T("series_count", max=MAX_SERIES))
    return ids


def calculate(c, series_list, start=None, end=None, interval: str = "day") -> dict:
    """Consumption and costs (or revenue) per series and grid section in the period [start, end), plus totals."""
    if interval not in INTERVAL:
        raise InputError("interval: " + ", ".join(INTERVAL))
    ids = _ids(series_list)
    v, b = _range(start, end)
    cfg = settings(c, ids)
    missing = [i for i in ids if i not in cfg]
    if missing:
        raise InputError(T("series_list_missing", missing=missing))
    out, cost, earnings, open = [], 0.0, 0.0, False
    for rid in ids:
        e = cfg[rid]
        rows = table_rows(c, e, v, b, interval)
        with_price = _price_parameter(e)["part"] != "none" and e["kind"] == "counter"
        field = "earnings" if e["direction"] == "generation" else "cost"
        z = []
        for t, verb, amount, none, n_without, mean, pmin, pmax, n in rows:
            entry = {"time": berlin(t), "consumption": verb, field: amount if with_price else None,
                       "hours": n, "price_min": pmin, "price_max": pmax}
            if e["kind"] != "counter":
                entry["mean"] = mean
            if with_price and n_without:
                entry.update({"consumption_without_price": none, "hours_without_price": n_without})
            z.append(entry)
        s_verb = sum(r[1] or 0.0 for r in rows) if e["kind"] == "counter" else None
        s_amount = sum(r[2] or 0.0 for r in rows) if with_price else None
        s_without_price = sum(r[3] or 0.0 for r in rows)
        s_n_without_price = sum(r[4] or 0 for r in rows)
        if s_amount is not None:
            if field == "cost":
                cost += s_amount
            else:
                earnings += s_amount
            open = open or s_n_without_price > 0
        total = {"consumption": s_verb, field: s_amount, "display": display(s_amount)}
        if with_price:
            total.update({"consumption_without_price": s_without_price, "hours_without_price": s_n_without_price})
        out.append({"series": {k: e[k] for k in ("id", "name", "unit", "kind", "topic", "field")},
                    "direction": e["direction"], "price": e["price"], "table_rows": z, "total": total})
    erg = {"timezone": ZONE, "start": berlin(v), "end": berlin(b), "interval": interval, "currency": CURRENCY,
           "seriesList": out,
           "total": {"cost": cost, "earnings": earnings, "net": cost - earnings,
                     "display": {"cost": display(cost), "earnings": display(earnings), "net": display(cost - earnings)}},
           "rule": T("cost_rule")}
    if open:
        erg["hint"] = T("cost_hint_gap")
    if not any(_price_parameter(cfg[i])["part"] != "none" and cfg[i]["kind"] == "counter" for i in ids):
        erg["hint"] = T("cost_hint_no_price")
    return erg


# ---------- Metrics: today, week, month, year with comparison ----------
PERIODS = ("today", "week", "month", "year")
_PERIOD_PG = {"today": "day", "week": "week", "month": "month", "year": "year"}
COMPARISONS = ("previous_day", "previous_week", "previous_month", "previous_year")
_BACK = ("1 day", "7 days", "1 month", "1 year")   # rank 0 to 3, like PERIODS and COMPARISONS


def comparison_for(period: str, comparison: str) -> str:
    """Lookback for the comparison of a period: the chosen comparison, but at least the period itself
    (month against previous day would give almost the same period: then the previous month applies)."""
    return _BACK[max(PERIODS.index(period), COMPARISONS.index(comparison))]


def price_series_list(c) -> list[int]:
    return [r[0] for r in c.execute("SELECT id FROM series WHERE kind='counter' AND (price_kind='fixed' AND price_fixed IS NOT NULL "
                                    "OR price_kind='series' AND price_series IS NOT NULL) ORDER BY id")]


def metrics(c, comparison: str = "previous_day", series_list=None) -> dict:
    """Cost, revenue and net for today, this week (from Monday), this month and this year up to now, each with the
    equally long section before it according to the comparison (same wall-clock time in the installation's time zone)."""
    if comparison not in COMPARISONS:
        raise InputError("comparison: " + ", ".join(COMPARISONS))
    ids = _ids(series_list) if series_list else price_series_list(c)
    cfg = settings(c, ids) if ids else {}
    periods = []
    for p in PERIODS:
        back = comparison_for(p, comparison)
        a, e, va, ve = c.execute(
            "SELECT date_trunc(%(e)s, now() AT TIME ZONE %(z)s) AT TIME ZONE %(z)s, now(), "
            "(date_trunc(%(e)s, now() AT TIME ZONE %(z)s) - %(r)s::interval) AT TIME ZONE %(z)s, "
            "((now() AT TIME ZONE %(z)s) - %(r)s::interval) AT TIME ZONE %(z)s",
            {"e": _PERIOD_PG[p], "z": ZONE, "r": back}).fetchone()
        now_part, before_part = _totals(c, cfg, a, e), _totals(c, cfg, va, ve)
        periods.append({"period": p, "start": berlin(a), "end": berlin(e), **now_part,
                         "comparison": {"start": berlin(va), "end": berlin(ve), "back": back, **before_part},
                         "difference_net": now_part["net"] - before_part["net"]})
    return {"timezone": ZONE, "currency": CURRENCY, "comparison": comparison, "seriesList": ids, "periods": periods,
            "rule": T("cost_rule_metrics") + T("cost_rule")}


def _totals(c, cfg: dict, v: datetime, b: datetime) -> dict:
    cost = earnings = none = 0.0
    je = {}
    for rid, e in cfg.items():
        if _price_parameter(e)["part"] == "none" or e["kind"] != "counter":
            continue
        rows = table_rows(c, e, v, b, "year")
        amount = sum(r[2] or 0.0 for r in rows)
        none += sum(r[4] or 0 for r in rows)
        je[str(rid)] = amount
        if e["direction"] == "generation":
            earnings += amount
        else:
            cost += amount
    return {"cost": cost, "earnings": earnings, "net": cost - earnings, "per_series": je, "hours_without_price": int(none)}


# ---------- Recompute increments when the kind changes ----------
def recalculate_counter(c, series_id: int) -> dict:
    """Sets delta of all existing raw values to match the kind of the series: counter as in the collector (counter_step
    with reset, outlier and max_jump; a discarded outlier stays as a raw value but counts for nothing), gauge
    without delta. Returns the number of changed values and the earliest changed time."""
    r = c.execute("SELECT kind, max_jump FROM series WHERE id=%s", (series_id,)).fetchone()
    if not r:
        raise InputError(T("series_unknown", rid=series_id))
    kind, max_jump = r
    if kind != "counter":
        x = c.execute("UPDATE reading SET delta = NULL WHERE series_id=%s AND delta IS NOT NULL RETURNING time",
                      (series_id,)).fetchall()
        return {"updated": len(x), "from_time": min((z for (z,) in x), default=None)}
    rows = c.execute("SELECT time, value FROM reading WHERE series_id=%s ORDER BY time", (series_id,)).fetchall()
    state: dict = {"prev": None, "suspicion": None}
    delta: dict = {}
    for time, value in rows:
        out, _ = w.counter_step(state, time, float(value), max_jump)
        for zt, _wt, d in out:
            delta[zt] = d
    times = [z for z, _ in rows]
    values = [delta.get(z, 0.0) if i else None for i, z in enumerate(times)]
    x = c.execute("UPDATE reading m SET delta = u.d FROM unnest(%s::timestamptz[], %s::float8[]) AS u(z, d) "
                  "WHERE m.series_id = %s AND m.time = u.z AND m.delta IS DISTINCT FROM u.d RETURNING m.time",
                  (times, values, series_id)).fetchall()
    return {"updated": len(x), "from_time": min((z for (z,) in x), default=None)}


def refresh_metrics(c, from_time: datetime) -> None:
    """Recompute hourly and daily metrics from `from_time` on (consumption after changed increments). Only sections whose
    raw values are fully present (raw values deleted by retention would otherwise make metrics shrink)."""
    # If retention has already deleted raw values (metrics reach further back than the raw values), the window starts
    # only at the first complete section after the oldest raw value; otherwise at the section containing `from_time`.
    deleted = c.execute("SELECT EXISTS (SELECT 1 FROM metrics_hourly WHERE bucket < (SELECT min(time) FROM reading))").fetchone()[0]
    for view, width in (("metrics_hourly", "1 hour"), ("metrics_daily", "1 day")):
        start = c.execute(
            "WITH g AS (SELECT min(time) AS g FROM reading), "
            "b AS (SELECT time_bucket(%(br)s::interval, g, %(z)s) AS b, g FROM g) "
            "SELECT CASE WHEN NOT %(gel)s THEN time_bucket(%(br)s::interval, %(from_time)s::timestamptz, %(z)s) "
            "ELSE greatest(time_bucket(%(br)s::interval, %(from_time)s::timestamptz, %(z)s), "
            "  CASE WHEN b = g THEN b ELSE ((b AT TIME ZONE %(z)s) + %(br)s::interval) AT TIME ZONE %(z)s END) END FROM b",
            {"br": width, "from_time": from_time, "z": ZONE, "gel": deleted}).fetchone()[0]
        if start is None or start + timedelta(hours=1 if width == "1 hour" else 23) > datetime.now(timezone.utc):
            continue   # nothing completed to compute; the real-time query computes the current hour
        for attempt in range(10):   # a Timescale background job may hold a lock at the same time
            try:
                c.execute(f"CALL refresh_continuous_aggregate('{view}', %s::timestamptz, now())", (start,))
                break
            except (psycopg.errors.LockNotAvailable, psycopg.errors.InternalError_):
                if attempt == 9:
                    raise
                time.sleep(2)
            except psycopg.errors.InvalidParameterValue:
                break   # window smaller than one section


def kind_changed(series_id: int, connect, wait: bool = False) -> threading.Thread | None:
    """After a change of kind: recompute increments and refresh metrics. Runs in the background (takes seconds for long
    series); wait=True waits for it (tests, MCP)."""
    def run():
        try:
            with connect() as c:
                erg = recalculate_counter(c, series_id)
                if erg["from_time"] is not None:
                    refresh_metrics(c, erg["from_time"])
        except psycopg.Error as e:   # the policy refreshes later (up to 80 days back); increments are still missing until then
            log.warning("Increments of series %s not recomputed: %s", series_id, type(e).__name__)
    t = threading.Thread(target=run, daemon=True, name=f"kind-{series_id}")
    t.start()
    if wait:
        t.join(120)
    return t
