"""MCP server: six read tools, available at /mcp of the app.

Reading only via the role `reader` (SELECT only) in a read-only session.
Plus six write tools in app/mcp_write.py via the separate role `agent_writer`; no delete tool.
"""
import functools
import logging
import os

import anyio.to_thread

import psycopg
from psycopg.conninfo import make_conninfo
from mcp.server.mcpserver import MCPServer

from . import analysis as a, db
from .i18n import t as T

log = logging.getLogger("mqtt-statistics.mcp")

# Fixed English (MCP standard): tool descriptions, parameter names, values and answer fields are English.
INSTRUCTIONS = (
    "Statistics of recorded values (heating, Loxone and more) from MQTT brokers, HTTP inputs and Home Assistant "
    "(fields source/source_type per series). To analyze: first search_series (text, room, tag), then query_values, "
    "correlate, compare_periods, find_anomalies or calculate_cost (consumption and cost of "
    "meters with a price, earnings for generation). Every answer contains the metadata of the "
    "series; all times are Berlin time, and so are inputs without a time zone. "
    "If a value you need for your analysis is missing: browse_topics (everything that arrives at the broker or the HTTP input; "
    "for HTTP sources the topics are the names that were sent), start_recording "
    "(with your fixed agent name and the purpose), set_metadata (above all the unit), create_chart "
    "(returns a link for the user). If you provide a value yourself (virtual output), use "
    "loxone/agent/<purpose>/<quantity> and wait_for_topic. Values exist only from the start of the recording. "
    "End with stop_recording what you no longer need (only your own). There is no delete; metadata "
    "that the user has set stays; give the user suggestions for it as text. Answers use English field names "
    "(for example series, range_1, cost, earnings); only texts such as hints follow the installation language."
)

def reader_url() -> str:
    """DB URL of the role reader: METR_READER_DB_URL, otherwise DB_URL with user reader and METR_READER_PASSWORD."""
    u = os.environ.get("METR_READER_DB_URL")
    if u:
        return u
    pw = os.environ.get("METR_READER_PASSWORD")
    if not pw:
        raise RuntimeError(T("reader_missing"))
    return make_conninfo(db.url(), user="reader", password=pw)


def _connect() -> psycopg.Connection:
    c = psycopg.connect(reader_url(), autocommit=True, connect_timeout=5,
                        options="-c default_transaction_read_only=on -c statement_timeout=20000")
    return c


def _run(fn, *args, **kw) -> dict:
    """Runs an analysis; errors become text without connection details."""
    try:
        with _connect() as c:
            return fn(c, *args, **kw)
    except a.InputError as e:
        return {"error": str(e)}
    except psycopg.Error as e:
        log.warning("Database error in MCP: %s", type(e).__name__)
        return {"error": T("db_error", type=type(e).__name__)}
    except RuntimeError as e:
        return {"error": str(e)}
    except (OverflowError, ValueError, ArithmeticError) as e:
        return {"error": T("input_not_evaluable", type=type(e).__name__)}


def search_series(text: str = "", room: str = "", tag: str = "", limit: int = 50) -> dict:
    """Finds recorded series by text (alias/name, topic, field, description), room or tag.
    The alias is the display name in the charts (field name, also returned as alias); the user assigns it.
    Returns per series id, name/alias, topic, field, unit, description, room, tags, kind and first and last value."""
    return _run(a.search_series, text, room, tag, limit)


def query_values(series_id: int, start: str = "", end: str = "", resolution: str = "raw", points: int = 0, comparison: str = "") -> dict:
    """Values of one series. resolution: raw, 5min or 15min (per window mean, minimum, maximum, count), hour or
    day (metrics, plus consumption). Means are time-weighted (the last value holds until the next; state 0/1: share on).
    points (10 to 5000): the whole range condensed to that many windows, as in the user interface.
    At most 5000 rows: if there are more, the newest are returned, plus truncated=true, count_total and a hint.
    start/end: ISO time (without time zone = Berlin time); default: last 24 hours.
    comparison: previous_day, previous_week, previous_month or previous_year additionally returns the same range at the
    same calendar position before (same resolution) under comparison, each value with its real time and
    time_in_range (its position in the queried range), DST-safe in the time zone of the installation."""
    return _run(a.query_values, series_id, start or None, end or None, resolution, points, comparison)


def correlate(series_a: int, series_b: int, start: str = "", end: str = "", cadence: str = "5min") -> dict:
    """Pearson correlation of two series (series_a, series_b) at offset 0 and an offset search up to ±6 hours.
    cadence 5min (from raw values, default 72 h) or 1h (from hourly metrics, default 14 days); start/end as in query_values.
    Positive offset: series B follows series A. Answer: correlation_offset_0, best_offset (offset_minutes, correlation,
    points), all offsets, metadata of both series."""
    return _run(a.correlate, series_a, series_b, start or None, end or None, cadence)


def compare_periods(series_id: int, start1: str, end1: str, start2: str, end2: str) -> dict:
    """Compares the metrics (minimum, maximum, mean, count, consumption) of one series in two time ranges of equal
    length (start1/end1 and start2/end2); answer range_1, range_2 and difference_2_minus_1 (range 2 minus range 1,
    absolute and in percent)."""
    return _run(a.compare_periods, series_id, start1, end1, start2, end2)


def find_anomalies(series_id: int, start: str = "", end: str = "") -> dict:
    """Finds anomalies: deviations (robust z-score against the same hour of the day over the last four weeks),
    gaps (inside, at the start and up to now for silent series; the threshold adapts to the usual interval of the series)
    and jumps. Default: last 7 days."""
    return _run(a.find_anomalies, series_id, start or None, end or None)


def calculate_cost(series_list: list[int] | None = None, start: str = "", end: str = "", interval: str = "day",
                     comparison: str = "") -> dict:
    """Consumption and cost of meters (read only). series_list: series IDs (empty = all meters with a price);
    start/end ISO time (without time zone = time zone of the installation; default last 24 hours); interval: hour, day,
    week (from Monday), month, year. Per series and section: consumption (sum of increments), cost (direction consumption)
    or earnings (direction generation, e.g. PV feed-in) in euros, unrounded; totals with display (commercially rounded to
    cents). Price fixed or from a price series (per hour the mean of the price values that arrived in that hour, never
    forecast prices); hours without a price value appear as consumption_without_price. comparison (previous_day,
    previous_week, previous_month, previous_year): additionally metrics for today, week, month, year up to now against
    the section of equal length before it."""
    from . import cost

    def fn(c):
        ids = list(series_list or []) or cost.price_series_list(c)
        if not ids:
            raise a.InputError(T("cost_no_series"))
        erg = cost.calculate(c, ids, start or None, end or None, interval)
        if comparison:
            erg["metrics"] = cost.metrics(c, comparison, ids)["periods"]
        return erg
    return _run(fn)


TOOLS = (search_series, query_values, correlate, compare_periods, find_anomalies, calculate_cost)


_LIMIT = None


def _limiter():
    """Own limit (4 concurrent MCP calls) so the thread pool of the /api endpoints stays free."""
    global _LIMIT
    if _LIMIT is None:
        _LIMIT = anyio.CapacityLimiter(4)
    return _LIMIT


def _async(f):
    """Same signature and description, but run in a thread: database and computation do not block
    the event loop; at most 4 MCP calls at once."""
    @functools.wraps(f)
    async def w(*args, **kw):
        return await anyio.to_thread.run_sync(functools.partial(f, *args, **kw), limiter=_limiter())
    return w


def http_app():
    """New ASGI app with its own server (the session manager runs only once per instance); path /mcp,
    stateless, JSON responses. Without an access key (METR_MCP_NO_TOKEN) host protection stays on and allows only
    the hosts from METR_MCP_HOSTS, METR_BASE_URL and loopback. With a key the app checks the key before every
    call (app/api/main.py); host protection is then off because users reach the MCP at any address."""
    from mcp.server.transport_security import TransportSecuritySettings
    from . import config
    server = MCPServer(__import__("app.i18n", fromlist=["PRODUCT"]).PRODUCT, instructions=INSTRUCTIONS)
    from . import mcp_write
    for f in TOOLS + mcp_write.TOOLS:
        server.tool()(_async(f))
    for f in mcp_write.TOOLS_ASYNC:   # waits asynchronously itself, occupies no thread
        server.tool()(f)
    if config.mcp_no_token():
        hosts = config.mcp_hosts()
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=hosts,
            allowed_origins=[f"{s}://{h}" for h in hosts for s in ("http", "https")])
    else:
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return server.streamable_http_app(
        streamable_http_path="/mcp", json_response=True, stateless_http=True, transport_security=security)
