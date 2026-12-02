"""Write MCP tools for agents (purpose: agent analyses).

An agent picks the values for its analysis to record, sets metadata and creates charts that
the user can read. Limits:
- Connection only via the role agent_writer (app/roles.py): exactly the needed privileges, no deleting of values,
  series, dashboards or brokers. There is no delete tool; only the user deletes values.
- Every entry carries created_by = agent/<name> and a purpose.
- An agent ends only recordings it created itself.
- Metadata that the user has set (meta_manual) is never overwritten by an agent (tool logic and database trigger).
- Sources: MQTT brokers (topic tree from the collector) and HTTP inputs (type 'http', names from ingest_name);
  for HTTP sources the topics are the names that were sent. The role never sees the key of an HTTP source.
  Home Assistant (type 'ha'): topics are entities as domain/object (sensor.x also works), fields are attributes;
  the role never sees the token (column privileges on broker: id, name, active, type).
- The agent name is self-declared without login (protection is the network boundary, as for the whole service).
"""
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone

import anyio
import anyio.to_thread
import httpx
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from . import db, colors
from .analysis import InputError, read_time
from .metadata import default_name
from .i18n import t_installation
from .timeutil import BERLIN, ZONE, berlin, berlin_ms

AGENT = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
FIELD = re.compile(r"^[A-Za-z0-9_.\-]{0,200}$")
HTTP_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,64}(/[A-Za-z0-9_.\-]{1,64}){0,7}$")   # same as app/api/ingest.NAME
# Same as web/src/range.ts: rolling up to now (1h to 365d), calendar (day, week from Monday, month, year; with start = date in the
# shown period, otherwise the current one) and free (start to end, both days inclusive). Boundaries in the installation's time zone.
RANGES = ("1h", "6h", "24h", "day", "7d", "week", "30d", "month", "365d", "year", "free")
CALENDAR = ("day", "week", "month", "year")
COMPARISONS = ("previous_day", "previous_week", "previous_month", "previous_year")
META_FIELDS = ("name", "unit", "description", "room", "tags", "color", "kind")
META_LIMIT = {"name": 200, "unit": 40, "description": 2000, "room": 200}
LAYOUT_MAX = 50_000          # same as /api/dashboards
TILES_MAX = 40
METRICS_MAX = 8   # metrics per dashboard (tiles at the top)
SERIES_PER_CHART = 8
WAIT_MAX = 300             # seconds
_waiting = {"n": 0}
WAITING_MAX = 8

# English version for callers without a language choice; the tool responses use the keys mw_naming_rule(_http).
NAMING_RULE = ("Naming rule for values that an agent provides itself (e.g. a virtual output on the Miniserver via the "
               "MQTT gateway): loxone/agent/<purpose>/<quantity>, lowercase, numbers with a decimal point, unit as "
               "metadata (set_metadata).")
NAMING_RULE_HTTP = ("HTTP source (e.g. Loxone Miniserver, virtual output): the topics are the names that were sent; "
                    "send your own values as agent/<purpose>/<quantity>. Numbers and states only, no JSON fields.")


class Error(Exception):
    """Input or rule violation; becomes {"error": text}."""


# ---------- Connection ----------
def agent_url() -> str:
    """DB URL of the role agent_writer: METR_AGENT_DB_URL, otherwise DB_URL with user agent_writer and METR_AGENT_PASSWORD."""
    u = os.environ.get("METR_AGENT_DB_URL")
    if u:
        return u
    pw = os.environ.get("METR_AGENT_PASSWORD")
    if not pw:
        raise RuntimeError(t_installation("tool_db_missing"))
    return make_conninfo(db.url(), user="agent_writer", password=pw)


def _connect() -> psycopg.Connection:
    return psycopg.connect(agent_url(), autocommit=True, connect_timeout=5, options="-c statement_timeout=20000")


def _run(fn, *args, **kw) -> dict:
    try:
        with _connect() as c:
            return fn(c, *args, **kw)
    except (Error, InputError) as e:
        return {"error": str(e)}
    except psycopg.errors.InsufficientPrivilege as e:
        # Reason from the database trigger (user's field) contains no connection details
        base = (e.diag.message_primary or "").strip()
        return {"error": t_installation("tool_not_allowed", base=base) if "set by the user" in base else t_installation("tool_not_allowed_right")}
    except psycopg.Error as e:
        return {"error": t_installation("tool_db_error", type=type(e).__name__)}
    except RuntimeError as e:
        return {"error": str(e)}


# ---------- Helpers ----------
def _agent(name: str) -> str:
    n = (name or "").strip().lower()
    if not AGENT.match(n):
        raise Error(t_installation("mw_agent_name"))
    return "agent/" + n


def _purpose(z: str) -> str:
    z = (z or "").strip()
    if not 3 <= len(z) <= 200:
        raise Error(t_installation("tool_purpose"))
    return z


def _topic(t: str) -> str:
    t = (t or "").strip()
    if not t or len(t) > 500 or "\x00" in t or t.startswith("$"):
        raise Error(t_installation("tool_topic_exact"))
    if "+" in t or "#" in t:
        raise Error(t_installation("tool_topic_pattern"))
    return t


def _broker(c, broker_id: int, source: str = ""):
    """(id, name, active, type) of the source: by broker_id, otherwise by name (source), otherwise the first active MQTT broker."""
    if broker_id:
        r = c.execute("SELECT id, name, active, type FROM broker WHERE id=%s", (broker_id,)).fetchone()
        if not r:
            raise Error(t_installation("tool_broker_not_found", broker_id=broker_id))
        return r
    if (source or "").strip():
        rows = c.execute("SELECT id, name, active, type FROM broker WHERE lower(name)=lower(%s) ORDER BY id",
                         (source.strip(),)).fetchall()
        if not rows:
            names = [f"{n} ({t}, id {i})" for i, n, t in c.execute("SELECT id, name, type FROM broker ORDER BY id")]
            raise Error(t_installation("tool_source_not_found", source=repr(source.strip()),
                                        present=", ".join(names) or t_installation("tool_none")))
        if len(rows) > 1:
            raise Error(t_installation("tool_name_ambiguous", source=repr(source.strip()), ids=", ".join(str(r[0]) for r in rows)))
        return rows[0]
    r = c.execute("SELECT id, name, active, type FROM broker WHERE active ORDER BY (type <> 'mqtt'), id LIMIT 1").fetchone()
    if not r:
        raise Error(t_installation("tool_no_broker"))
    return r


def _source_info(b) -> dict:
    return {"id": b[0], "name": b[1], "type": b[3]}


def _tree(c, b, prefix: str = "") -> tuple[list[dict], str]:
    """Topic tree of source b (row from _broker). MQTT: live from the collector, otherwise the saved state from the
    database (at most 30 s old). HTTP input: the names that were sent, from ingest_name (the collector does not know them)."""
    broker_id = b[0]
    if b[3] == "http":
        rows = c.execute("SELECT name, last_value, time, first_seen, type, count FROM ingest_name "
                         "WHERE broker_id=%s AND starts_with(name, %s) ORDER BY name", (broker_id, prefix)).fetchall()
        return [{"topic": n, "value": w, "time": berlin(z), "first_seen": berlin_ms(e), "type": ty, "fields": None, "count": a}
                for n, w, z, e, ty, a in rows], "http-ingest"
    url = os.environ.get("METR_COLLECTOR_URL", "http://mqtt-statistics-collector:8096")
    try:
        r = httpx.get(f"{url}/tree/{broker_id}", params={"prefix": prefix}, timeout=5)
        if r.status_code == 200:
            return r.json()["topics"], "collector"
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    rows = c.execute("SELECT topic, value, time, first_seen, type, fields, count, info FROM topic_tree "
                     "WHERE broker_id=%s AND starts_with(topic, %s) ORDER BY topic", (broker_id, prefix)).fetchall()
    return [{"topic": t, "value": w, "time": berlin(z), "first_seen": berlin_ms(e), "type": ty, "fields": f, "count": n,
             **({"info": i} if i else {})} for t, w, z, e, ty, f, n, i in rows], "database"


def _entry(t: dict, rec: dict | None = None) -> dict:
    e = {"topic": t["topic"], "last_value": t["value"], "time": t["time"], "first_seen": t.get("first_seen"),
         "type": t["type"], "json_fields": t.get("fields"), "count_messages": t["count"],
         "recording": (rec or {}).get(t["topic"], [])}
    if t.get("info"):   # Home Assistant: entity_id, display name, area, unit, classes
        e["home_assistant"] = t["info"]
    return e


def _ha_topic(b, topic: str) -> str:
    """Home Assistant: convert entity_id (sensor.x) to the topic form sensor/x; otherwise unchanged."""
    t = (topic or "").strip()
    if b[3] == "ha" and "/" not in t and "." in t:
        return t.replace(".", "/", 1)
    return t


def _recordings(c, broker_id: int) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for rid, topic, field, name, start, aid in c.execute(
            "SELECT id, topic, field, name, created_by, selection_id FROM series WHERE broker_id=%s", (broker_id,)):
        out.setdefault(topic, []).append({"series_id": rid, "field": field, "name": name, "created_by": start,
                                          "running": aid is not None})
    return out


def _event(c, kind: str, text: str, broker_id: int | None = None) -> None:
    c.execute("INSERT INTO event (kind, text, broker_id) VALUES (%s,%s,%s)", (kind, text[:500], broker_id))


def _link(dashboard_id: int, range: str = "", start: str = "", end: str = "", comparison: str = "") -> str:
    """Direct link #/dashboard/<id>?range=…&start=…&end=…&comparison=… (empty parts are omitted; previous day is the default and is omitted)."""
    from urllib.parse import urlencode
    from .config import base_url
    q = urlencode([(k, v) for k, v in (("range", range), ("start", start), ("end", end), ("comparison", "" if comparison == "previous_day" else comparison)) if v])
    return f"{base_url()}/#/dashboard/{dashboard_id}" + (f"?{q}" if q else "")


def _view(range: str, start: str, end: str, comparison) -> tuple[str, str, str, bool | str]:
    """Validate range, start/end (YYYY-MM-DD) and comparison. Returns (start, end, tile_comparison); tile_comparison is
    False, True (as chosen in the dashboard) or the fixed comparison."""
    from datetime import date, datetime as dt
    if range not in RANGES:
        raise Error(t_installation("tool_range_values", values=", ".join(RANGES)))
    today = dt.now(BERLIN).date()

    def parse_day(name: str, text: str) -> date:
        try:
            d = date.fromisoformat(text)
        except (TypeError, ValueError):
            raise Error(t_installation("tool_date_format", name=name))
        if d > today:
            raise Error(t_installation("tool_future", name=name))
        return d
    start, end = (start or "").strip(), (end or "").strip()
    if range == "free":
        if not start or not end:
            raise Error(t_installation("tool_free_needs"))
        a, b = parse_day("start", start), parse_day("end", end)
        if a > b:
            raise Error(t_installation("tool_start_after_end"))
    elif range in CALENDAR:
        if end:
            raise Error(t_installation("tool_end_only_free"))
        if start:
            parse_day("start", start)
    elif start or end:
        raise Error(t_installation("tool_start_end_only_free"))
    if isinstance(comparison, bool) or comparison is None:
        kv = bool(comparison)
    elif isinstance(comparison, str) and comparison in COMPARISONS:
        kv = comparison
    else:
        raise Error(t_installation("tool_comparison_values", values=", ".join(COMPARISONS)))
    return start, end, kv


# ---------- Metadata rule ----------
def _check_meta(values: dict) -> dict:
    out = {}
    for f, v in values.items():
        if v is None:
            continue
        if f == "color":
            try:
                out[f] = colors.read_color(v)
            except ValueError as e:
                raise Error(str(e))
            if out[f] is None:
                del out[f]   # "auto" is not a value for agents: only the user can take a color back
            continue
        if f == "kind":
            if v not in ("gauge", "counter"):
                raise Error(t_installation("mw_kind_meta"))
            out[f] = v
            continue
        if f == "tags":
            if not isinstance(v, list) or len(v) > 30 or any(not isinstance(x, str) or not 0 < len(x.strip()) <= 60 for x in v):
                raise Error(t_installation("mw_tags"))
            out[f] = [x.strip() for x in v]
        else:
            v = str(v).strip()
            if len(v) > META_LIMIT[f] or (f == "name" and not v):
                raise Error(t_installation("tool_name_length" if f == "name" else "tool_field_length", field=f, max=META_LIMIT[f]))
            out[f] = v
    return out


def _set_meta(c, series_id: int, values: dict) -> dict:
    """Sets only fields that the user never set and that are empty, pre-filled automatically or already set by an agent.
    Must run in a transaction (FOR UPDATE)."""
    row = c.execute("SELECT name, unit, description, room, tags, color, kind, topic, field, meta_auto, meta_manual, meta_agent "
                    "FROM series WHERE id=%s FOR UPDATE", (series_id,)).fetchone()
    if not row:
        raise Error(t_installation("tool_series_not_found", series_id=series_id))
    current = dict(zip(META_FIELDS, row[:7]))
    topic, field, auto, manual, agent = row[7], row[8], set(row[9]), set(row[10]), set(row[11])
    applied, rejected, equal = {}, {}, []
    for f, v in values.items():
        if f in manual:
            rejected[f] = t_installation("tool_rejected_manual")
            continue
        # kind: if the user never chose it, an agent may set it (default gauge counts as not chosen)
        empty = current[f] == default_name(topic, field) if f == "name" else True if f == "kind" else not current[f]
        if not (empty or f in auto or f in agent):
            rejected[f] = t_installation("tool_rejected_taken")
            continue
        if current[f] == v:
            equal.append(f)
            continue
        applied[f] = v
    if applied:
        auto2 = sorted(auto - set(applied))
        c.execute(f"UPDATE series SET {', '.join(f + '=%s' for f in applied)}, meta_auto=%s, meta_agent=%s, "
                  "meta_source = CASE WHEN cardinality(%s::text[]) = 0 THEN '' ELSE meta_source END WHERE id=%s",
                  (*applied.values(), auto2, sorted(agent | set(applied)), auto2, series_id))
    return {"applied": applied, "unchanged": equal, "rejected": rejected}


# ---------- Tools (logic) ----------
def _browse_topics(c, text, prefix, broker_id, only_new_since, limit, source_name=""):
    b = _broker(c, broker_id, source_name)
    topics, source = _tree(c, b, _ha_topic(b, prefix or ""))
    words = [w for w in (text or "").lower().split() if w]
    if words:
        def text_from(t):
            info = t.get("info") or {}
            return " ".join([t["topic"], *(t.get("fields") or {}).keys(), *(str(v) for v in info.values())]).lower()
        topics = [t for t in topics if all(w in text_from(t) for w in words)]
    if only_new_since:
        since = read_time(only_new_since)
        topics = [t for t in topics if t.get("first_seen") and datetime.fromisoformat(t["first_seen"]) >= since]
        topics.sort(key=lambda t: t["first_seen"], reverse=True)
    limit = max(1, min(int(limit), 500))
    rec = _recordings(c, b[0])
    return {"timezone": ZONE, "broker": _source_info(b), "source": source,
            "count_matches": len(topics), "count": min(len(topics), limit),
            "topics": [_entry(t, rec) for t in topics[:limit]],
            "hint": t_installation("tool_hint_record",
                                      rule=t_installation("mw_naming_rule_http" if b[3] == "http" else
                                                           "mw_naming_rule_ha" if b[3] == "ha" else "mw_naming_rule")
                                      + (t_installation("mw_state_db") if source == "database" else ""))}


def _start_recording(c, agent, topic, purpose, field, kind, type, broker_id, meta, source_name=""):
    start, purpose, topic = _agent(agent), _purpose(purpose), _topic(topic)
    field = (field or "").strip()
    if not FIELD.match(field):
        raise Error(t_installation("tool_field_path"))
    if kind not in ("gauge", "counter"):
        raise Error(t_installation("tool_kind_short"))
    if type not in ("auto", "number", "state"):
        raise Error(t_installation("tool_type_values"))
    meta = _check_meta(meta)
    b = _broker(c, broker_id, source_name)
    topic = _ha_topic(b, topic)
    if b[3] == "http":
        if field:
            raise Error(t_installation("tool_http_field"))
        if not HTTP_NAME.match(topic):
            raise Error(t_installation("mw_http_name"))
    hints = []
    tree, _ = _tree(c, b, topic)
    t = next((x for x in tree if x["topic"] == topic), None)
    if t is None:
        hints.append(t_installation("tool_topic_unknown" if b[3] != "http" else "tool_name_unknown"))
    elif t["type"] == "json" and not field:
        raise Error(t_installation("tool_json_field", fields=", ".join(sorted((t.get("fields") or {}).keys()))))
    elif t["type"] == "text" and not field:
        attr = sorted((t.get("fields") or {}).keys())
        raise Error(t_installation("tool_text_not", value=repr(t["value"][:60]))
                     + (t_installation("tool_attributes_as_field", fields=", ".join(attr[:40])) if attr and b[3] == "ha" else ""))
    elif field and t.get("fields") is not None and field not in t["fields"]:
        hints.append(t_installation("tool_field_missing"))
    with c.transaction():
        previous = c.execute("SELECT id, created_by, purpose, active FROM selection WHERE broker_id=%s AND pattern=%s AND field=%s",
                        (b[0], topic, field)).fetchone()
        if previous:
            aid, new_value = previous[0], False
            if previous[1] != start:
                hints.append(t_installation("tool_already_recorded", start=previous[1]))
            if not previous[3]:
                hints.append(t_installation("tool_paused"))
        else:
            aid = c.execute("INSERT INTO selection (broker_id, pattern, field, type, kind, created_by, purpose) "
                            "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id", (b[0], topic, field, type, kind, start, purpose)).fetchone()[0]
            new_value = True
        r = c.execute("INSERT INTO series (broker_id, selection_id, topic, field, type, kind, name, created_by, purpose) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (broker_id, topic, field) "
                      "DO UPDATE SET selection_id = COALESCE(series.selection_id, EXCLUDED.selection_id) "
                      "RETURNING id, created_by, kind",
                      (b[0], aid, topic, field, type, kind, default_name(topic, field), start, purpose)).fetchone()
        if r[2] != kind:   # series already exists with another kind: set as in set_metadata (never against the user's choice)
            meta = {**(meta or {}), "kind": kind}
        m = _set_meta(c, r[0], meta) if meta else None
        if m and "kind" in m["rejected"]:
            hints.append(t_installation("tool_kind_stays", kind=r[2]))
        if new_value:
            _event(c, "agent_recording", t_installation("mw_ev_start", start=start, name=default_name(topic, field), purpose=purpose), b[0])
    if m and "kind" in m["applied"]:
        _adjust_kind(r[0])
    return {"selection_id": aid, "series_id": r[0], "new_value": new_value, "created_by": start if new_value else previous[1],
            "active": True if new_value else previous[3], "broker": _source_info(b), "metadata": m, "hints": hints,
            "next_steps": t_installation("tool_next_steps")}


def _stop_recording(c, agent, selection_id, topic, field, broker_id, source_name=""):
    start = _agent(agent)
    if selection_id:
        a = c.execute("SELECT id, broker_id, pattern, field, created_by FROM selection WHERE id=%s", (selection_id,)).fetchone()
    else:
        b = _broker(c, broker_id, source_name)
        a = c.execute("SELECT id, broker_id, pattern, field, created_by FROM selection WHERE broker_id=%s AND pattern=%s AND field=%s",
                      (b[0], _topic(_ha_topic(b, topic)), (field or "").strip())).fetchone()
    if not a:
        raise Error(t_installation("tool_no_recording"))
    if a[4] != start:
        raise Error(t_installation("tool_foreign_recording", start=a[4]))
    with c.transaction():
        if c.execute("DELETE FROM selection WHERE id=%s AND created_by=%s RETURNING id", (a[0], start)).fetchone() is None:
            raise Error(t_installation("tool_not_ended"))
        _event(c, "agent_recording_ended", t_installation("tool_ev_end", start=start, name=default_name(a[2], a[3])), a[1])
    series_list = [r[0] for r in c.execute("SELECT id FROM series WHERE broker_id=%s AND topic=%s AND field=%s", (a[1], a[2], a[3]))]
    return {"ended": True, "selection_id": a[0], "series_ids": series_list,
            "hint": t_installation("tool_ended_hint")}


def _read_metrics(c, metrics) -> list[int]:
    ids = list(dict.fromkeys(int(x) for x in (metrics or [])))
    if len(ids) > METRICS_MAX:
        raise Error(t_installation("tool_metrics_max", max=METRICS_MAX))
    if ids:
        da = {r[0] for r in c.execute("SELECT id FROM series WHERE id = ANY(%s)", (ids,))}
        if [i for i in ids if i not in da]:
            raise Error(t_installation("tool_metrics_missing", ids=[i for i in ids if i not in da]))
    return ids


def _layout_with_metrics(layout: dict, ids: list[int]) -> dict:
    """Adds ids to the dashboard's metrics (order stays, nothing existing is dropped). Without a prior choice
    the dashboard otherwise shows the first four series; with the first addition only the selection applies."""
    previous = [str(x) for x in layout.get("metrics", []) if isinstance(x, (str, int))] if isinstance(layout.get("metrics"), list) else []
    new_value = previous + [str(i) for i in ids if str(i) not in previous]
    if len(new_value) > METRICS_MAX:
        raise Error(t_installation("tool_dashboard_metrics_max", max=METRICS_MAX))
    return {**layout, "metrics": new_value}


def _adjust_kind(series_id: int) -> None:
    """Kind changed: recompute increments of existing values and metrics. This is derived computation without
    input from the agent and therefore runs over the app's connection (the agent role never writes readings)."""
    from . import cost
    cost.kind_changed(series_id, db.connect, wait=True)


def _set_metadata(c, agent, series_id, values, metrics=None):
    start = _agent(agent)
    values = _check_meta(values) if any(v is not None for v in values.values()) or metrics is None else {}
    if not values and metrics is None:
        raise Error(t_installation("tool_at_least_field"))
    with c.transaction():
        ids = _read_metrics(c, metrics) if metrics is not None else []
        erg = _set_meta(c, series_id, values) if values else {"applied": [], "unchanged": [], "rejected": {}}
        if erg["applied"]:
            _event(c, "agent_metadata", t_installation("mw_ev_meta", start=start, fields=", ".join(erg["applied"]), series_id=series_id))
        if ids:
            # Metrics go into the agent's own dashboard (default name as in create_chart)
            name = f"Agent {start[6:]}"
            d = c.execute("SELECT id, layout FROM dashboard WHERE name=%s AND created_by=%s ORDER BY id LIMIT 1 FOR UPDATE", (name, start)).fetchone()
            if not d:
                d = c.execute("INSERT INTO dashboard (name, layout, created_by, purpose) VALUES (%s,%s,%s,%s) RETURNING id, layout",
                              (name, Jsonb({"tiles": []}), start, t_installation("tool_purpose_metrics"))).fetchone()
            layout = _layout_with_metrics(d[1] if isinstance(d[1], dict) else {}, ids)
            c.execute("UPDATE dashboard SET layout=%s, updated=now() WHERE id=%s", (Jsonb(layout), d[0]))
            _event(c, "agent_metrics", t_installation("tool_ev_metrics", start=start, ids=ids, name=name))
            erg = {**erg, "metrics": {"dashboard_id": d[0], "seriesList": layout["metrics"]}}
    if "kind" in erg["applied"]:
        _adjust_kind(series_id)
    return {"series_id": series_id, **erg}


def _check_tile(k: dict, series_ok: set[str]) -> None:
    """Strict format of a tile (as in web/src/types.ts) so an agent cannot corrupt a dashboard."""
    allowed = {"id", "title", "seriesList", "comparison", "wide", "createdBy", "purpose"}   # comparison: bool or fixed previous_day … previous_year
    if set(k) - allowed or not isinstance(k.get("id"), str) or not isinstance(k.get("title"), str):
        raise Error(t_installation("tool_tile_format"))
    if not isinstance(k["seriesList"], list) or not 1 <= len(k["seriesList"]) <= SERIES_PER_CHART:
        raise Error(t_installation("tool_series_per_chart", max=SERIES_PER_CHART))
    for r in k["seriesList"]:
        if set(r) != {"seriesId", "color", "axis", "smooth"} or r["seriesId"] not in series_ok \
                or not (re.fullmatch(r"var\(--chart-[1-8]\)", r["color"]) or r["color"] in colors.PALETTE.values()) or r["axis"] not in ("auto", "left", "right") \
                or not isinstance(r["smooth"], bool):
            raise Error(t_installation("tool_series_entry"))
    if not (isinstance(k["comparison"], bool) or k["comparison"] in COMPARISONS) or not isinstance(k["wide"], bool):
        raise Error(t_installation("tool_tile_format"))


def _create_chart(c, agent, purpose, title, series_list, dashboard_id, dashboard_name, range, comparison, color_choice=None, metrics=None, from_time="", end=""):
    start, purpose = _agent(agent), _purpose(purpose)
    title = (title or "").strip()
    if not 1 <= len(title) <= 80:
        raise Error(t_installation("tool_title"))
    from_time, end, tile_comparison = _view(range, from_time, end, comparison)   # from_time/end: date (here `start` is the agent)
    view = (range, from_time, end, tile_comparison if isinstance(tile_comparison, str) else "")   # for the link
    ids = list(dict.fromkeys(int(x) for x in (series_list or [])))
    if not 1 <= len(ids) <= SERIES_PER_CHART:
        raise Error(t_installation("tool_series_ids", max=SERIES_PER_CHART))
    info = {r[0]: r[1:] for r in c.execute("SELECT id, name, unit FROM series WHERE id = ANY(%s)", (ids,))}
    missing = [i for i in ids if i not in info]
    if missing:
        raise Error(t_installation("tool_series_missing", ids=missing))
    # Axes by unit: first unit left, second right; more than two units do not fit in one chart
    units = list(dict.fromkeys(info[i][1] for i in ids))
    if len(units) > 2:
        raise Error(t_installation("tool_units", units=", ".join(e or t_installation("tool_without") for e in units)))
    axis = {e: ("left", "right")[n] for n, e in enumerate(units)}
    choice = list(color_choice or [])
    if len(choice) > len(ids):
        raise Error(t_installation("tool_colors_max"))
    try:
        color_per_series = {i: colors.read_color(f) for i, f in zip(ids, choice)}
    except ValueError as e:
        raise Error(str(e))
    tile = {"id": "a" + secrets.token_hex(4), "title": title, "comparison": tile_comparison, "wide": len(ids) > 2,
              "seriesList": [{"seriesId": str(i), "color": f"var(--chart-{n % 8 + 1})", "axis": axis[info[i][1]], "smooth": False}
                         for n, i in enumerate(ids)],
              "createdBy": start, "purpose": purpose}
    _check_tile(tile, {str(i) for i in ids})
    with c.transaction():
        if dashboard_id:
            d = c.execute("SELECT id, name, layout, created_by FROM dashboard WHERE id=%s FOR UPDATE", (dashboard_id,)).fetchone()
            if not d:
                raise Error(t_installation("tool_dashboard_not_found", dashboard_id=dashboard_id))
        else:
            name = (dashboard_name or "").strip() or f"Agent {start[6:]}"
            if len(name) > 80:
                raise Error(t_installation("mw_dashboard_name_max"))
            d = c.execute("SELECT id, name, layout, created_by FROM dashboard WHERE name=%s AND created_by=%s "
                          "ORDER BY id LIMIT 1 FOR UPDATE", (name, start)).fetchone()
            if not d:
                d = c.execute("INSERT INTO dashboard (name, layout, created_by, purpose) VALUES (%s,%s,%s,%s) "
                              "RETURNING id, name, layout, created_by", (name, Jsonb({"tiles": []}), start, purpose)).fetchone()
                _event(c, "agent_dashboard", t_installation("mw_ev_dashboard", start=start, name=name, purpose=purpose))
        layout = d[2] if isinstance(d[2], dict) else {}
        tiles = layout.get("tiles", [])
        if not isinstance(tiles, list):
            raise Error(t_installation("mw_layout_format"))
        equal = next((k for k in tiles if isinstance(k, dict) and k.get("createdBy") == start and k.get("title") == title
                       and sorted(x.get("seriesId") for x in k.get("seriesList", []) if isinstance(x, dict)) == sorted(str(i) for i in ids)), None)
        if equal:
            return {"new_value": False, "dashboard_id": d[0], "dashboard": d[1], "tile_id": equal["id"],
                    "link": _link(d[0], *view), "hint": t_installation("tool_chart_exists")}
        if len(tiles) >= TILES_MAX:
            raise Error(t_installation("tool_dashboard_full", max=TILES_MAX))
        new_value = {**layout, "tiles": [*tiles, tile]}
        if metrics:
            new_value = _layout_with_metrics(new_value, _read_metrics(c, metrics))
        if len(json.dumps(new_value)) > LAYOUT_MAX:
            raise Error(t_installation("tool_layout_large"))
        c.execute("UPDATE dashboard SET layout=%s, updated=now() WHERE id=%s", (Jsonb(new_value), d[0]))
        _event(c, "agent_chart", t_installation("tool_ev_chart", start=start, title=title, dashboard=d[1]))
        color_result = {}
        for i, f in color_per_series.items():
            if f:
                e = _set_meta(c, i, {"color": f})
                color_result[str(i)] = "applied" if e["applied"] or e["unchanged"] else e["rejected"].get("color", "rejected")
    return {"new_value": True, **({"colors": color_result} if color_result else {}), "dashboard_id": d[0], "dashboard": d[1], "tile_id": tile["id"], "link": _link(d[0], *view),
            "axes": {(t_installation("tool_without_unit") if e == "" else e): axis[e] for e in units},
            "seriesList": [{"series_id": i, "alias": info[i][0]} for i in ids],   # alias = display name in the legend
            "hint": t_installation("tool_chart_hint")}


# ---------- Tools (MCP descriptions) ----------
def browse_topics(text: str = "", prefix: str = "", broker_id: int = 0, only_new_since: str = "",
                       limit: int = 100, source: str = "") -> dict:
    """Searches the topic tree of a source (everything that arrives, including topics that are not recorded). Sources are
    MQTT brokers, HTTP inputs (e.g. Loxone Miniserver; topics are the names that were sent) and Home Assistant (topics
    are entities as domain/object, fields are attributes, plus home_assistant with display name, area and unit).
    Per topic: last_value, time, first_seen, type (number, state, json, text), json_fields with value, count_messages,
    and recording (series that already record it, with series_id). Filters: text (all words in the topic or field
    names), prefix (e.g. loxone/agent/), only_new_since (ISO time, Berlin time without zone; only topics that first
    arrived since then). Choose the source with broker_id or source (name, e.g. Miniserver); with neither, the first
    active MQTT broker is used. Next: start_recording."""
    return _run(_browse_topics, text, prefix, broker_id, only_new_since, limit, source)


def start_recording(agent: str, topic: str, purpose: str, field: str = "", kind: str = "gauge",
                         type: str = "auto", broker_id: int = 0, name: str | None = None, unit: str | None = None,
                         description: str | None = None, room: str | None = None,
                         tags: list[str] | None = None, source: str = "") -> dict:
    """Starts recording a single topic (for JSON, with field, e.g. "temp"). Idempotent: if it is already recording,
    nothing changes and the existing series_id is returned. agent = your fixed short name (e.g. heating-analysis),
    purpose = what you need the values for (the user sees both). kind: gauge or counter (instant value or meter; a
    meter is a rising total value, consumption is derived from the increments; a daily meter with reset is detected;
    if the series already exists, kind is set as in set_metadata, never against the user's choice). type: auto, number
    or state. Optional metadata (name, unit, description, room, tags) as in set_metadata. Values appear only with new
    messages (old retained values do not count). Naming rule for your own values: loxone/agent/<purpose>/<quantity>.
    Answer: selection_id, series_id; continue with set_metadata, create_chart, later query_values and correlate.
    Source: broker_id or source (name); for an HTTP source, topic is the name that was sent (without field); for Home
    Assistant, the entity (sensor.x or sensor/x), field = attribute (e.g. current_temperature); unit and room come from
    Home Assistant."""
    meta = {"name": name, "unit": unit, "description": description, "room": room, "tags": tags}
    return _run(_start_recording, agent, topic, purpose, field, kind, type, broker_id, meta, source)


def stop_recording(agent: str, selection_id: int = 0, topic: str = "", field: str = "", broker_id: int = 0,
                         source: str = "") -> dict:
    """Ends a recording that you started yourself (same agent name): no new values any more. Stored values, series
    and charts stay; only the user can delete them. The tool rejects recordings of the user or of other agents.
    Identify the recording by selection_id (from start_recording) or by topic plus field (source by broker_id or
    source)."""
    return _run(_stop_recording, agent, selection_id, topic, field, broker_id, source)


def set_metadata(agent: str, series_id: int, name: str | None = None, unit: str | None = None,
                     description: str | None = None, room: str | None = None, tags: list[str] | None = None,
                     color: str | None = None, metrics: list[int] | None = None, kind: str | None = None) -> dict:
    """Sets metadata of a series: name, unit (e.g. °C, %, W, kWh), description, room (room or trade), tags,
    kind (gauge or counter: instant value or meter; a meter is a rising total value, consumption is derived from the
    increments; a daily meter that resets at midnight is detected; existing values are re-evaluated),
    color (line color in all charts, only from the palette: blue, orange, green, pink, violet, yellow, turquoise, olive,
    darkblue, darkred, darkgreen, darkviolet).
    Only the fields you give are set. A field that the user has set always stays unchanged; so does a field that is
    already filled but neither pre-filled automatically nor set by an agent. The answer lists applied, unchanged
    and rejected (with reason); give rejected suggestions to the user as text.
    metrics (optional): series IDs to show as metric tiles at the top of your own dashboard (Agent <agent>) (at most
    8; existing ones stay, the user can change everything)."""
    return _run(_set_metadata, agent, series_id,
                 {"name": name, "unit": unit, "description": description, "room": room, "tags": tags, "color": color,
                  "kind": kind}, metrics)


def create_chart(agent: str, purpose: str, title: str, series_list: list[int], dashboard_id: int = 0,
                     dashboard_name: str = "", range: str = "24h", comparison: bool | str = False,
                     colors: list[str] | None = None, metrics: list[int] | None = None, start: str = "", end: str = "") -> dict:
    """Creates a chart (tile) with 1 to 8 series (series_list) so that the user can see the values. Without
    dashboard_id it goes into your own dashboard (dashboard_name, default "Agent <agent>"; created if needed and reused).
    Axes by unit: the first unit goes left, the second right; more than two units per chart are rejected.
    range (what the link opens): rolling up to now 1h, 6h, 24h, 7d, 30d, 365d; calendar day, week (from Monday),
    month, year (current period; with start = YYYY-MM-DD, the period that contains this date); free with start and end
    (YYYY-MM-DD, both days inclusive). Boundaries use the installation's time zone. Resolution is automatic: up to
    2 days raw values, up to 62 days hourly metrics, beyond that daily metrics with a minimum-to-maximum band.
    comparison: false (none), true (against the comparison chosen in the dashboard, default previous day) or fixed
    previous_day, previous_week, previous_month, previous_year (same calendar position, dashed on the same axis; the
    link also sets the metrics to it). Idempotent for the same title and the same series. Existing charts stay
    untouched. The answer contains link: give this link to the user.
    colors (optional): line color per series, in the same order as series_list, only from the palette (name as in
    set_metadata, empty = automatic). The color applies to the series in all charts; a color that the user chose stays
    (answer: colors). metrics (optional): series IDs to show additionally as metric tiles at the top of the same
    dashboard (at most 8 per dashboard)."""
    return _run(_create_chart, agent, purpose, title, series_list, dashboard_id, dashboard_name, range, comparison, colors, metrics, start, end)


async def wait_for_topic(topic: str = "", prefix: str = "", seconds: int = 60, broker_id: int = 0,
                           since: str = "", source: str = "") -> dict:
    """Waits for a limited time (seconds, default 60, at most 300) until a topic appears at the broker or a name
    appears at the HTTP input (source by broker_id or source), e.g. after a virtual output was created.
    topic: exactly this topic (returns immediately if it is already there).
    prefix: a topic below it that first arrived since `since` (default: time of the call). Answer: found, topics
    (as in browse_topics), waited_seconds. Not found means: no message yet; check the send interval."""
    from .mcp_server import _limiter
    if bool(topic.strip()) == bool(prefix.strip()):
        return {"error": t_installation("tool_wait_exact")}
    if _waiting["n"] >= WAITING_MAX:
        return {"error": t_installation("tool_wait_many", max=WAITING_MAX)}
    try:
        limit = max(1, min(int(seconds), WAIT_MAX))
        from_time = read_time(since) if since else datetime.now(timezone.utc)
    except (InputError, ValueError) as e:
        return {"error": str(e)}
    _waiting["n"] += 1
    start = time.monotonic()
    source_name = source

    def search():
        with _connect() as c:
            b = _broker(c, broker_id, source_name)
            searched = _ha_topic(b, topic)
            tree, origin = _tree(c, b, searched or _ha_topic(b, prefix.strip()))
            if searched:
                hit = [t for t in tree if t["topic"] == searched]
            else:
                hit = [t for t in tree if t.get("first_seen") and datetime.fromisoformat(t["first_seen"]) >= from_time]
            return b, hit, origin, (_recordings(c, b[0]) if hit else {})

    try:
        while True:
            try:
                b, hit, origin, rec = await anyio.to_thread.run_sync(search, limiter=_limiter())
            except Error as e:
                return {"error": str(e)}
            except psycopg.Error as e:
                return {"error": t_installation("tool_db_error", type=type(e).__name__)}
            except RuntimeError as e:
                return {"error": str(e)}
            waited = round(time.monotonic() - start, 1)
            if hit or waited >= limit:
                return {"timezone": ZONE, "found": bool(hit), "broker": _source_info(b),
                        "source": origin, "waited_seconds": waited, "since": None if topic.strip() else berlin(from_time),
                        "topics": [_entry(t, rec) for t in hit[:50]]}
            await anyio.sleep(1.0)
    finally:
        _waiting["n"] -= 1


TOOLS = (browse_topics, start_recording, stop_recording, set_metadata, create_chart)
TOOLS_ASYNC = (wait_for_topic,)
