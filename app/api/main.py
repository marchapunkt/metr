"""Core API: brokers, status, topic tree (from the collector's RAM), selections, series."""
import json
import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from urllib.parse import urlencode
from typing import Literal

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from starlette.routing import Route
from pydantic import BaseModel, Field

from .. import login, db, colors, secret, config, mcp_server
from . import ingest, homeassistant, system, extras
from ..i18n import PRODUCT, Language, t as T, t_installation
from ..collector import value as w
from ..timeutil import berlin

_log = logging.getLogger("app")
_db_problem: tuple[str, dict] | None = None   # last failed database start check (shown in /api/status)


def _db_setup() -> bool:
    """Check the database server, then apply the schema and roles. On a problem: clear message in the log and in
    /api/status instead of a crash loop; the caller retries."""
    global _db_problem
    problem = db.check()
    if problem is None:
        try:
            db.apply(os.environ.get("METR_READER_PASSWORD"))
            with db.connect() as k:
                login.set_up(k)
                homeassistant.ensure_supervisor_source(k)   # add-on only (METR_HA_SUPERVISOR=on)
        except psycopg.Error as e:
            problem = ("db_setup_failed", {"detail": db.clean_error(e)})
    if problem and problem != _db_problem:
        _log.error("Database: %s", t_installation(problem[0], **problem[1]))
    elif not problem and _db_problem:
        _log.info("Database: ready")
    _db_problem = problem
    return problem is None


def _db_retry(stop: threading.Event) -> None:
    while not _db_setup():
        if stop.wait(15):
            return


@asynccontextmanager
async def _lifecycle(a):
    a.state.db_retry_stop = threading.Event()   # ends the retry when the app stops
    if os.environ.get("METR_APPLY_SCHEMA", "1") == "1":
        try:
            db.wait(20)   # bundled database: may still be starting
        except psycopg.OperationalError:
            pass
        if not _db_setup():
            threading.Thread(target=_db_retry, args=(a.state.db_retry_stop,), daemon=True).start()
    a.state.mcp = mcp_server.http_app()
    try:
        async with a.state.mcp.router.lifespan_context(a.state.mcp):  # starts the MCP session manager
            yield
    finally:
        a.state.db_retry_stop.set()


app = FastAPI(title=PRODUCT, docs_url=None, redoc_url=None, lifespan=_lifecycle)


class _McpNext:
    """MCP at /mcp. METR_MCP_NO_TOKEN=on: open (protection is the network boundary, host check on). Otherwise only when
    enabled in the settings, and only with the access key as bearer token."""
    async def __call__(self, scope, receive, send):
        from starlette.responses import JSONResponse, PlainTextResponse
        mcp = getattr(app.state, "mcp", None)
        if not config.mcp_allowed():   # disabled entirely via environment (e.g. option in the Home Assistant add-on)
            await JSONResponse({"detail": T("mcp_blocked")}, status_code=404)(scope, receive, send)
            return
        if mcp is None:  # app started without lifespan
            await PlainTextResponse(T("mcp_not_ready"), status_code=503)(scope, receive, send)
            return
        if not config.mcp_no_token():
            header = dict(scope.get("headers") or []).get(b"authorization", b"").decode("latin-1")
            token = header[7:].strip() if header[:7].lower() == "bearer " else ""
            import anyio.to_thread
            if not await anyio.to_thread.run_sync(system.mcp_check_token, token):
                await JSONResponse({"detail": T("mcp_zu")}, status_code=401,
                                   headers={"WWW-Authenticate": f'Bearer realm="{PRODUCT}"'})(scope, receive, send)
                return
        await mcp(scope, receive, send)


app.router.routes.append(Route("/mcp", _McpNext()))  # exactly the path /mcp, no catch-all
HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?$")
FIELD = re.compile(r"^[A-Za-z0-9_.\-]{0,200}$")


def collector(path: str):
    url = os.environ.get("METR_COLLECTOR_URL", "http://mqtt-statistics-collector:8096")
    try:
        r = httpx.get(url + path, timeout=3)
        return r.status_code, r.json()
    except (httpx.HTTPError, ValueError):
        return 503, None


def conn():
    return db.connect()


# ---------- Broker ----------
class BrokerNew(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    host: str
    port: int = Field(default=1883, ge=1, le=65535)
    username: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=500)
    active: bool = True


class BrokerChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=500)  # None: unchanged, "": remove
    active: bool | None = None


def _broker(row, status=None) -> dict:
    s = (status or {}).get(str(row[0]), {})
    type = row[8] if len(row) > 8 else "mqtt"
    d = {"id": row[0], "name": row[1], "host": row[2], "port": row[3], "username": row[4],
         "password_set": row[5] is not None, "active": row[6], "created": berlin(row[7]),
         "status": s.get("status", "disconnected" if row[6] else "inactive"), "hint": s.get("hint", ""),
         "status_since": s.get("since"), "last_message": s.get("last_message"),
         "topics": s.get("topics", 0), "type": type}
    if type == "ha":     # Home Assistant: never the token, only whether one is set (Supervisor: from the environment)
        from ..collector.ha import is_supervisor, read_states
        sup = is_supervisor(row[2])
        d.update({"url": row[2], "token_set": row[5] is not None or (sup and bool(os.environ.get("SUPERVISOR_TOKEN"))),
                  "supervisor": sup, "states": {k: int(v) for k, v in read_states(row[14]).items()},
                  "states_custom": bool(row[14])})
    if type == "http":   # HTTP ingest: never the key, only whether one is set
        d.update({"allowed_ips": list(row[9] or []), "direct": row[10], "rate_per_minute": row[11],
                  "key_set": bool(row[12]), "key_renewed": berlin(row[13]),
                  "example": ingest.example(None)})
    return d


BROKER_SQL = ("SELECT id, name, host, port, username, password_enc, active, created, type, allowed_ips, direct, rate_per_minute, "
              "key_hash IS NOT NULL, key_renewed, ha_states FROM broker")


def _all_status(c) -> dict:
    """Status from the collector (MQTT) and from the database (HTTP ingest)."""
    out = dict((c or {}).get("brokers", {}))
    try:
        with conn() as k:
            out.update(ingest.status_http(k))
    except psycopg.Error:
        pass
    return out


def _check_host(h: str):
    if not HOST.match(h):
        raise HTTPException(422, T("host_invalid"))


def _encrypt(pw: str) -> bytes:
    try:
        return secret.encrypt(pw)
    except secret.KeyMissing:
        raise HTTPException(503, T("key_file"))


@app.get("/api/status")
def status():
    code, c = collector("/status")
    try:
        with conn() as k:
            k.execute("SELECT 1")
        dbs = "ok"
    except psycopg.Error:
        dbs = "error"
    # The collector writes through its own connection: when the database refuses its values (write_error) or it cannot
    # reach the database, the status must say so even though the app's own test query works.
    cdb = (c or {}).get("database")
    if dbs == "ok" and cdb in ("error", "write_error"):
        dbs = cdb
    we = (c or {}).get("write_error")
    problem = T(_db_problem[0], **_db_problem[1]) if _db_problem else \
        T("db_write_error", since=we["since"], count=we["count"], error=we["error"]) if we else None
    return {"app": "ok", "database": dbs, "database_problem": problem,
            "collector": "unreachable" if not c else "write_error" if cdb == "write_error" else "ok",
            "key_present": secret.present(), "key_mode_ok": secret.mode_ok(),
            "brokers": _all_status(c),
            # discarded: collector (text, errors, counter outliers) plus counter outliers of the HTTP ingest
            "discarded": None if c is None else (c.get("discarded") or 0) + ingest.discarded,
            "buffer": (c or {}).get("buffer")}


@app.get("/api/broker")
def broker_list():
    _, c = collector("/status")
    with conn() as k:
        rows = k.execute(BROKER_SQL + " ORDER BY id").fetchall()
    st = _all_status(c)
    return [_broker(r, st) for r in rows]


@app.post("/api/broker", status_code=201)
def broker_new(b: BrokerNew):
    _check_host(b.host)
    enc = _encrypt(b.password) if b.password else None
    with conn() as k:
        row = k.execute(
            "INSERT INTO broker (name, host, port, username, password_enc, active) VALUES (%s,%s,%s,%s,%s,%s) "
            "RETURNING id, name, host, port, username, password_enc, active, created",
            (b.name, b.host, b.port, b.username, enc, b.active)).fetchone()
        db.event(k, "broker_created", b.name, row[0])
    return _broker(row)


@app.get("/api/broker/{bid}")
def get_broker(bid: int):
    _, c = collector("/status")
    with conn() as k:
        row = k.execute(BROKER_SQL + " WHERE id=%s", (bid,)).fetchone()
    if not row:
        raise HTTPException(404, T("broker_missing"))
    return _broker(row, _all_status(c))


@app.patch("/api/broker/{bid}")
def change_broker(bid: int, b: BrokerChange):
    fields, value = [], []
    for f in ("name", "host", "port", "username", "active"):
        v = getattr(b, f)
        if v is not None:
            if f == "host":
                _check_host(v)
            fields.append(f"{f}=%s")
            value.append(v)
    if not fields and b.password is None:
        return get_broker(bid)
    # Read, decide and write in one transaction: FOR UPDATE locks the row, otherwise a second call
    # between check and UPDATE could change the password or the target.
    with conn() as k, k.transaction():
        previous = k.execute("SELECT host, port, password_enc, type FROM broker WHERE id=%s FOR UPDATE", (bid,)).fetchone()
        if not previous:
            raise HTTPException(404, T("broker_missing"))
        if previous[3] == "ha" and (b.host is not None or b.port is not None or b.username is not None or b.password is not None):
            raise HTTPException(422, T("ha_via_custom_api"))
        if previous[3] == "http" and (b.host is not None or b.port is not None or b.username is not None or b.password is not None):
            raise HTTPException(422, T("http_source_fields"))
        discarded = False
        if b.password is not None:
            fields.append("password_enc=%s")
            value.append(_encrypt(b.password) if b.password else None)
        elif (b.host is not None and b.host != previous[0]) or (b.port is not None and b.port != previous[1]):
            # Target changes without a new password: discard the stored password, otherwise it could be redirected
            # to a foreign host. Identical values leave it untouched.
            fields.append("password_enc=%s")
            value.append(None)
            discarded = previous[2] is not None
        row = k.execute(f"UPDATE broker SET {', '.join(fields)}, updated=now() WHERE id=%s "
                        "RETURNING id, name, host, port, username, password_enc, active, created", (*value, bid)).fetchone()
        db.event(k, "broker_changed", row[1], bid)
    # Note for the UI: the password was removed because the target changed (not silently)
    return {**get_broker(bid), "password_discarded": discarded}


@app.delete("/api/broker/{bid}", status_code=204)
def delete_broker(bid: int):
    with conn() as k:
        row = k.execute("SELECT name FROM broker WHERE id=%s", (bid,)).fetchone()
        if not row:
            raise HTTPException(404, T("broker_missing"))
        k.execute("DELETE FROM reading WHERE series_id IN (SELECT id FROM series WHERE broker_id=%s)", (bid,))
        k.execute("DELETE FROM broker WHERE id=%s", (bid,))
        db.event(k, "broker_deleted", row[0], None)


@app.get("/api/broker/{bid}/tree")
def tree(bid: int, prefix: str = Query("", max_length=500)):
    with conn() as k:
        t = k.execute("SELECT type FROM broker WHERE id=%s", (bid,)).fetchone()
        if t and t[0] == "http":   # HTTP ingest: names that were sent, from the database
            return {"topics": ingest.tree(k, bid, prefix)}
    code, d = collector(f"/tree/{bid}?" + urlencode({"prefix": prefix}))
    if d is None:
        raise HTTPException(503, T("collector_gone"))
    if code != 200:
        raise HTTPException(code, d.get("error", T("error_general")))
    return d


# ---------- Selections ----------
class SelectionNew(BaseModel):
    broker_id: int
    pattern: str = Field(min_length=1, max_length=500)
    field: str = ""
    type: Literal["auto", "number", "state"] = "auto"
    kind: Literal["gauge", "counter"] = "gauge"


def _pattern_valid(m: str) -> bool:
    parts = m.split("/")
    for i, t in enumerate(parts):
        if "#" in t and (t != "#" or i != len(parts) - 1):
            return False
        if "+" in t and t != "+":
            return False
    return "\x00" not in m and not m.startswith("$")


@app.get("/api/selection")
def selection_list(broker_id: int | None = None):
    with conn() as k:
        rows = k.execute("SELECT id, broker_id, pattern, field, type, kind, active, created_by, purpose FROM selection "
                         "WHERE (%s::int IS NULL OR broker_id=%s) ORDER BY id", (broker_id, broker_id)).fetchall()
    return [dict(zip(("id", "broker_id", "pattern", "field", "type", "kind", "active", "created_by", "purpose"), r)) for r in rows]


@app.post("/api/selection", status_code=201)
def selection_new(a: SelectionNew):
    if not _pattern_valid(a.pattern):
        raise HTTPException(422, T("pattern_invalid"))
    if not FIELD.match(a.field):
        raise HTTPException(422, T("json_field_invalid"))
    with conn() as k:
        if not k.execute("SELECT 1 FROM broker WHERE id=%s", (a.broker_id,)).fetchone():
            raise HTTPException(404, T("broker_missing"))
        try:
            aid = k.execute("INSERT INTO selection (broker_id, pattern, field, type, kind) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                            (a.broker_id, a.pattern, a.field, a.type, a.kind)).fetchone()[0]
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, T("selection_duplicate"))
        series_id = None
        if not w.is_pattern(a.pattern):   # single topic: the series is created immediately
            name = f"{a.pattern} · {a.field}" if a.field else a.pattern
            series_id = k.execute(
                "INSERT INTO series (broker_id, selection_id, topic, field, type, kind, name) VALUES (%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (broker_id, topic, field) DO UPDATE SET selection_id = EXCLUDED.selection_id "
                "RETURNING id", (a.broker_id, aid, a.pattern, a.field, a.type, a.kind, name)).fetchone()[0]
    return {"id": aid, **a.model_dump(), "active": True, "series_id": series_id}


class SelectionChange(BaseModel):
    active: bool


@app.patch("/api/selection/{aid}")
def change_selection(aid: int, a: SelectionChange):
    """Pauses or resumes the recording (applies to all series of this selection)."""
    with conn() as k:
        if k.execute("UPDATE selection SET active=%s WHERE id=%s RETURNING id", (a.active, aid)).fetchone() is None:
            raise HTTPException(404, T("selection_missing"))
    return {"id": aid, "active": a.active}


@app.delete("/api/selection/{aid}", status_code=204)
def delete_selection(aid: int):
    """Ends the recording; series and values already stored remain."""
    with conn() as k:
        if k.execute("DELETE FROM selection WHERE id=%s RETURNING id", (aid,)).fetchone() is None:
            raise HTTPException(404, T("selection_missing"))


# ---------- Series ----------
SERIES_SQL = ("SELECT r.id, r.broker_id, r.topic, r.field, r.type, r.kind, r.name, r.unit, r.description, r.room, r.tags, "
             "r.created, (SELECT max(time) FROM reading m WHERE m.series_id=r.id), r.selection_id, r.meta_source, r.meta_auto, "
             "r.created_by, r.purpose, r.meta_agent, r.color, r.max_jump, r.direction, r.price_kind, r.price_fixed, r.price_series, "
             "r.price_unit, r.meta_manual FROM series r")


def _selection_to(k) -> dict[int, list[tuple]]:
    """Selections per broker; a series is captured by every selection whose pattern and field match (a single selection and a pattern can apply at once)."""
    out: dict[int, list[tuple]] = {}
    for a in k.execute("SELECT id, broker_id, pattern, field, active FROM selection ORDER BY id"):
        out.setdefault(a[1], []).append(a)
    return out


def _series(r, selection: dict[int, list[tuple]]) -> dict:
    hit = [a for a in selection.get(r[1], ()) if a[3] == r[3] and w.matches(a[2], r[2])]
    single = [a for a in hit if not w.is_pattern(a[2])]
    first = (single or hit or [None])[0]
    return {"id": r[0], "broker_id": r[1], "topic": r[2], "field": r[3], "type": r[4], "kind": r[5], "name": r[6],
            "unit": r[7], "description": r[8], "room": r[9], "tags": r[10], "created": berlin(r[11]),
            "last_value_time": berlin(r[12]),
            # meta_auto: fields that are prefilled automatically (suggestion); a user change removes the field.
            "meta_source": r[14], "meta_auto": r[15],
            # Label: user or agent/<name>, plus the purpose; meta_agent: fields set by an agent.
            "created_by": r[16], "purpose": r[17], "meta_agent": r[18], "color": r[19], "max_jump": r[20],
            # Consumption and cost (app/cost.py): direction consumption/generation, price none, fixed (euro per unit) or from a price series (ct or eur per unit)
            "direction": r[21], "price_kind": r[22], "price_fixed": r[23], "price_series": r[24], "price_unit": r[25], "meta_manual": r[26],
            # ended: no selection captures the series any more, values remain; paused: all capturing selections are off.
            # selection_id/selection_pattern: the single selection, otherwise the first pattern; selection_multiple: one more selection captures it.
            "selection_id": first[0] if first else None, "selection_pattern": first[2] if first else None,
            "selection_multiple": len(hit) > 1, "ended": not hit, "paused": bool(hit) and not any(a[4] for a in hit)}


class SeriesChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    unit: str | None = Field(default=None, max_length=40)
    description: str | None = Field(default=None, max_length=2000)
    room: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = Field(default=None, max_length=30)
    kind: Literal["gauge", "counter"] | None = None
    # Line color from the palette (name or hex); "auto" resets to the order in the chart
    color: str | None = Field(default=None, max_length=20)
    # Counter: largest allowed jump per value (larger jumps count as outliers until confirmed); 0 = off
    max_jump: float | None = Field(default=None, ge=0, le=1e15)
    # Consumption and cost: direction (consumption = cost, generation = revenue) and price of a counter. Currency is always euro.
    direction: Literal["consumption", "generation"] | None = None
    price_kind: Literal["none", "fixed", "series"] | None = None
    price_fixed: float | None = Field(default=None, ge=0, le=1000)      # euro per unit of the counter
    price_series: int | None = Field(default=None, ge=1)                # series holding the price per hour
    price_unit: Literal["ct", "eur"] | None = None                  # values of the price series in cents or euro per unit


@app.get("/api/series")
def series_list(broker_id: int | None = None):
    with conn() as k:
        rows = k.execute(SERIES_SQL + " WHERE (%s::int IS NULL OR r.broker_id=%s) ORDER BY r.id", (broker_id, broker_id)).fetchall()
        selection = _selection_to(k)
    return [_series(r, selection) for r in rows]


@app.get("/api/series/{rid}")
def get_series(rid: int):
    with conn() as k:
        r = k.execute(SERIES_SQL + " WHERE r.id=%s", (rid,)).fetchone()
        selection = _selection_to(k)
    if not r:
        raise HTTPException(404, T("series_missing"))
    return _series(r, selection)


@app.patch("/api/series/{rid}")
def change_series(rid: int, a: SeriesChange, wait: bool = False):
    """Metadata, line color, kind, direction and price. Changing the kind recomputes the increments of the existing raw
    values (counter: as in the collector, with reset and outliers; gauge: without) and refreshes the metrics, in the
    background (wait=true: respond only afterwards)."""
    from .. import cost
    parts, value = [], []
    for f in ("name", "unit", "description", "room", "tags", "kind", "direction", "price_kind", "price_unit"):
        v = getattr(a, f)
        if v is not None:
            parts.append(f"{f}=%s")
            value.append(v)
    color = None
    if a.color is not None:
        try:
            color = colors.read_color(a.color)
        except ValueError as e:
            raise HTTPException(422, str(e))
        parts.append("color=%s")
        value.append(color)
    if a.max_jump is not None:
        parts.append("max_jump=%s")
        value.append(a.max_jump or None)
    if a.price_fixed is not None:
        parts.append("price_fixed=%s")
        value.append(a.price_fixed)
    if a.price_series is not None:
        parts.append("price_series=%s")
        value.append(a.price_series)
    kind_new = False
    if parts:
        with conn() as k, k.transaction():
            previous = k.execute("SELECT name, unit, description, room, tags, meta_auto, meta_manual, meta_agent, color, kind, "
                            "price_kind, price_fixed, price_series FROM series WHERE id=%s FOR UPDATE", (rid,)).fetchone()
            if previous is None:
                raise HTTPException(404, T("series_missing"))
            kind = a.kind or previous[9]
            # Gauge without an explicit price: the price is dropped (below); only what the call changes about the price is checked
            price_kind = a.price_kind or ("none" if kind != "counter" else previous[10])
            price_updated = any(x is not None for x in (a.price_kind, a.price_fixed, a.price_series))
            if price_updated and price_kind != "none" and kind != "counter":
                raise HTTPException(422, T("price_only_counter"))
            if price_updated and price_kind == "fixed" and (a.price_fixed if a.price_fixed is not None else previous[11]) is None:
                raise HTTPException(422, T("price_fixed"))
            if price_updated and price_kind == "series":
                pr = a.price_series if a.price_series is not None else previous[12]
                if pr is None:
                    raise HTTPException(422, T("price_series_choose"))
                if pr == rid:
                    raise HTTPException(422, T("price_series_self"))
                p = k.execute("SELECT kind FROM series WHERE id=%s", (pr,)).fetchone()
                if p is None:
                    raise HTTPException(422, T("price_series_missing", pr=pr))
                if p[0] == "counter":
                    raise HTTPException(422, T("price_series_gauge"))
            # A user change takes precedence: the field is then neither "automatic" nor "by the agent" and is never overwritten again.
            updated = [f for f, o in zip(("name", "unit", "description", "room", "tags"), previous[:5]) if getattr(a, f) is not None and getattr(a, f) != o]
            if a.color is not None and color != previous[8]:
                updated.append("color")
            if a.kind is not None and a.kind != previous[9]:
                updated.append("kind")
                kind_new = True
            auto = [f for f in previous[5] if f not in updated]
            manual = set(previous[6]) | set(updated)
            if a.color is not None and color is None:
                manual.discard("color")   # back to automatic: the color belongs to nobody again
            manual = sorted(manual)
            agent = [f for f in previous[7] if f not in updated]
            k.execute(f"UPDATE series SET {', '.join(parts)}, meta_auto=%s, meta_manual=%s, meta_agent=%s, "
                      "meta_source = CASE WHEN cardinality(%s::text[]) = 0 THEN '' ELSE meta_source END WHERE id=%s",
                      (*value, auto, manual, agent, auto, rid))
            if a.kind == "gauge":   # no longer a counter: price is dropped (otherwise the evaluation would compute with a gauge)
                k.execute("UPDATE series SET price_kind='none' WHERE id=%s", (rid,))
    if kind_new:
        cost.kind_changed(rid, db.connect, wait=wait)
    return get_series(rid)


@app.delete("/api/series/{rid}", status_code=204)
def remove_series(rid: int):
    with conn() as k:
        k.execute("DELETE FROM reading WHERE series_id=%s", (rid,))
        if k.execute("DELETE FROM series WHERE id=%s RETURNING id", (rid,)).fetchone() is None:
            raise HTTPException(404, T("series_missing"))


@app.get("/api/series/{rid}/values")
def values(rid: int, start: datetime | None = None, end: datetime | None = None,
          level: Literal["raw", "hour", "day"] = "raw", limit: int = Query(5000, ge=1, le=100000),
          points: int | None = Query(None, ge=10, le=20000)):
    """Raw, or as a metric per hour/day. Times without an offset count as Berlin time.
    `points` (raw only, with start and end): at most that many values over the whole period, per time window the
    time-weighted mean (the last value holds until the next), for states the last value. This keeps a series
    with a one-second cadence from filling the limit with the oldest values. Metrics: mean time-weighted, mean_raw
    arithmetic (every raw value counts equally)."""
    from ..analysis import condense
    from ..timeutil import BERLIN
    start = start.replace(tzinfo=BERLIN) if start and start.tzinfo is None else start
    end = end.replace(tzinfo=BERLIN) if end and end.tzinfo is None else end
    with conn() as k:
        if not k.execute("SELECT 1 FROM series WHERE id=%s", (rid,)).fetchone():
            raise HTTPException(404, T("series_missing"))
        if level == "raw" and points is not None:
            if start is None or end is None or end <= start:
                raise HTTPException(422, T("points_start_end"))
            width = max((end - start) / points, timedelta(seconds=1))
            state = k.execute("SELECT type FROM series WHERE id=%s", (rid,)).fetchone()[0] == "state"
            rows = condense(k, rid, start, end, width, state=state)
            return [{"time": berlin(r[0]), "value": r[1], "delta": None} for r in rows]
        if level == "raw":
            rows = k.execute("SELECT time, value, delta FROM reading WHERE series_id=%s AND (%s::timestamptz IS NULL OR time>=%s) "
                             "AND (%s::timestamptz IS NULL OR time<%s) ORDER BY time LIMIT %s",
                             (rid, start, start, end, end, limit)).fetchall()
            return [{"time": berlin(z), "value": v, "delta": d} for z, v, d in rows]
        tab = "metrics_hourly" if level == "hour" else "metrics_daily"
        rows = k.execute(f"SELECT bucket, minimum, maximum, mean, count, consumption, mean_raw FROM {tab} WHERE series_id=%s "
                         "AND (%s::timestamptz IS NULL OR bucket>=%s) AND (%s::timestamptz IS NULL OR bucket<%s) "
                         "ORDER BY bucket LIMIT %s", (rid, start, start, end, end, limit)).fetchall()
        return [{"time": berlin(b), "minimum": a, "maximum": m, "mean": mi, "count": n, "consumption": v, "mean_raw": mw}
                for b, a, m, mi, n, v, mw in rows]


VALUES_SERIES_MAX = 100


@app.get("/api/values")
def values_multiple(series_list: str = Query(alias="seriesList", min_length=1, max_length=800), start: datetime | None = None, end: datetime | None = None,
                  level: Literal["hour", "day"] = "day"):
    """Hourly or daily metrics of several series in one query (charts over long periods).
    Response per series: rows [bucket start, mean, minimum, maximum]; mean time-weighted (for states the share "on").
    Times are in the installation's time zone; times without an offset count as that zone. Unknown series are missing from the response."""
    from ..timeutil import BERLIN
    try:
        ids = list(dict.fromkeys(int(x) for x in series_list.split(",") if x.strip()))
    except ValueError:
        raise HTTPException(422, T("series_list"))
    if not 1 <= len(ids) <= VALUES_SERIES_MAX:
        raise HTTPException(422, T("series_count", max=VALUES_SERIES_MAX))
    start = start.replace(tzinfo=BERLIN) if start and start.tzinfo is None else start
    end = end.replace(tzinfo=BERLIN) if end and end.tzinfo is None else end
    if level == "hour" and (start is None or end is None or end - start > timedelta(days=400)):
        raise HTTPException(422, T("layer_hour"))
    from ..timeutil import ZONE
    tab = "metrics_hourly" if level == "hour" else "metrics_daily"
    with conn() as k:
        # The database builds the response itself (time as ISO text with offset in the installation's time zone):
        # for 40 series over a year, many times faster than row by row in Python.
        k.execute("SELECT set_config('TimeZone', %s, false)", (ZONE,))
        text = k.execute(
            "SELECT COALESCE(json_object_agg(r.id, COALESCE(x.z, '[]'::json)), '{}'::json)::text "
            "FROM (SELECT id FROM series WHERE id = ANY(%s)) r LEFT JOIN ("
            "  SELECT series_id, json_agg(json_build_array(to_char(bucket, 'YYYY-MM-DD\"T\"HH24:MI:SSTZH:TZM'), mean, minimum, maximum) "
            f"         ORDER BY bucket) AS z FROM {tab} WHERE series_id = ANY(%s) "
            "    AND (%s::timestamptz IS NULL OR bucket>=%s) AND (%s::timestamptz IS NULL OR bucket<%s) GROUP BY series_id"
            ") x ON x.series_id = r.id", (ids, ids, start, start, end, end)).fetchone()[0]
    return Response(text, media_type="application/json")


@app.get("/api/events")
def events(limit: int = Query(100, ge=1, le=1000)):
    with conn() as k:
        rows = k.execute("SELECT time, broker_id, kind, text FROM event ORDER BY id DESC LIMIT %s", (limit,)).fetchall()
    return [{"time": berlin(z), "broker_id": b, "kind": a, "text": t} for z, b, a, t in rows]


# ---------- UI: dashboards, live, export; then the built web UI ----------
app.include_router(extras.router)
app.include_router(ingest.router)
try:   # installations from before the English rename: old ingest path for devices that still send there
    from .. import legacy_rename
    legacy_rename.register_old_ingest_path(app)
except ImportError:
    pass
app.include_router(homeassistant.router)
app.include_router(login.router)
app.include_router(system.router)
app.add_middleware(login.Protection)   # login (METR_LOGIN=on) and dedicated ingest port; /ingest and /mcp protect themselves
app.add_middleware(Language)            # added last = outermost: language per request, also for the texts of Schutz
_WEB = os.environ.get("METR_WEB_DIST", "/srv/web/dist")
if os.path.isdir(_WEB):   # last, so /api and /mcp take precedence
    from fastapi.responses import HTMLResponse
    from fastapi.staticfiles import StaticFiles

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def homePage():
        """index.html with the installation's default color scheme (theme before the first render, no flicker)."""
        with open(os.path.join(_WEB, "index.html"), encoding="utf-8") as f:
            html = f.read()
        return HTMLResponse(system.index_with_theme(html), headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=_WEB, html=True), name="web")
