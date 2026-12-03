"""HTTP ingest: send values directly over HTTP (e.g. Loxone Miniserver, virtual output), without an MQTT gateway.

A source is an entry in `broker` with type='http'. Names that are sent are treated like topics: they appear in the
source's tree (table ingest_name), and only what a selection captures is recorded (candidate) - or immediately,
if the source allows "direct" (direct). Series, metrics, charts and MCP stay unchanged.

Loxone commands (example):  GET  /ingest/<key>/heizung/vorlauf?value=<v>
                            POST /ingest/<key>/heizung/vorlauf   Body: <v>
Security: key per source (only SHA-256 stored), allowed sender addresses, rate limit per source,
only numbers and states, length limits. The key is in the URL and is masked in the access log.
"""
import hashlib
import ipaddress
import logging
import math
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator

from .. import db, config, metadata
from ..collector import value as w
from ..i18n import t as T
from ..timeutil import berlin

router = APIRouter()
log = logging.getLogger("mqtt-statistics.ingest")

NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,64}(/[A-Za-z0-9_.\-]{1,64}){0,7}$")   # no MQTT wildcards + # $
NAME_MAX, VALUE_MAX, NAMES_PER_SOURCE = 200, 64, 1000
KEY = re.compile(r"^[A-Za-z0-9_\-]{20,100}$")
_NUMBER_UNIT = re.compile(r"^([+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)(?:[eE][+-]?\d+)?)\s*([^\d\s+\-.,][^\x00-\x1f\d]{0,9})$")
# The default allowed senders (METR_INGEST_DEFAULT_IPS), proxies (METR_INGEST_PROXIES: X-Forwarded-For counts
# only from there) and the address in the example URL (METR_INGEST_URL) come from the environment (app/config.py).


# ---------- Access log: key never in plain text ----------
_MASK = re.compile(r"(?<![A-Za-z0-9_.\-])(/ingest/)[^/?#\s\"]+")   # only paths that start with /ingest/


def mask(text: str) -> str:
    return _MASK.sub(r"\1***", text)


class _LogMask(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(mask(a) if isinstance(a, str) else a for a in record.args)
        return True


for _n in ("uvicorn.access", "uvicorn.error", "uvicorn", "fastapi"):
    logging.getLogger(_n).addFilter(_LogMask())


# ---------- Helpers ----------
def hash_of(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def new_key() -> str:
    return secrets.token_urlsafe(24)          # 32 characters, 192 bits


def example(key: str | None) -> dict:
    s = key or "<key>"
    address = config.ingest_address()
    return {"address": address, "command_get": f"/ingest/{s}/<name>?value=<v>",
            "command_post": f"/ingest/{s}/<name>", "body_post": "<v>",
            "url": f"{address}/ingest/{s}/<name>?value=<v>"}


def read_value(text: str):
    """Loxone-tolerant: '21.5', '21,5', '21.5°', '1500 W', 'on'/'aus'. -> (type, value, unit_hint) or None."""
    t = (text or "").strip()
    if not t or len(t) > VALUE_MAX:
        return None
    s = w.scalar(t)
    if s:
        return s[0], s[1], ""
    m = _NUMBER_UNIT.match(t)
    if not m:
        return None
    try:
        v = float(m.group(1).replace(",", "."))
    except ValueError:
        return None
    if not math.isfinite(v):
        return None
    e = m.group(2).strip()
    return "number", v, ("°C" if e == "°" else e)


def _networks(items: list[str]) -> list:
    out = []
    for x in items:
        try:
            out.append(ipaddress.ip_network(x.strip(), strict=False))
        except ValueError:
            pass
    return out


def sender(request: Request) -> str:
    """Sender address. The rightmost entry of X-Forwarded-For counts only behind a known proxy."""
    peer = request.client.host if request.client else ""
    proxies = config.ingest_proxies()
    if peer in proxies or ip_allowed(peer, list(proxies)):   # single addresses or networks (Docker gateway)
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            return xff.split(",")[-1].strip()
    return peer


def ip_allowed(ip: str, items: list[str]) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(a in n for n in _networks(items))      # empty list: nobody


class _Bucket:
    """Rate limit per source (token bucket): per_minute requests, burst up to per_minute."""

    def __init__(self):
        self.lock = threading.Lock()
        self.buckets: dict[int, tuple[float, float]] = {}

    def take(self, bid: int, per_minute: int) -> bool:
        now = time.monotonic()
        with self.lock:
            t, s = self.buckets.get(bid, (float(per_minute), now))
            t = min(float(per_minute), t + (now - s) * per_minute / 60.0)
            if t < 1.0:
                self.buckets[bid] = (t, now)
                return False
            self.buckets[bid] = (t - 1.0, now)
            return True


bucket = _Bucket()
_log: dict[int, deque] = {}
_prot_lock = threading.Lock()
# Counter plausibility as in the collector (value.counter_step): held-back values per series in this process's
# memory; discarded outliers also count in /api/status under "discarded".
_counter_suspicion: dict[int, tuple] = {}
_counter_lock = threading.Lock()
discarded = 0


def _remember(bid: int, name: str, value: str, result: str):
    with _prot_lock:
        _log.setdefault(bid, deque(maxlen=50)).appendleft(
            {"time": berlin(datetime.now(timezone.utc)), "name": name[:NAME_MAX], "value": value[:VALUE_MAX], "result": result})


# ---------- Status and tree (for /api/broker, /api/live, topic tree) ----------
def status_http(k) -> dict:
    rows = k.execute("SELECT b.id, b.active, (SELECT max(time) FROM ingest_name e WHERE e.broker_id=b.id), "
                     "(SELECT count(*) FROM ingest_name e WHERE e.broker_id=b.id) FROM broker b WHERE b.type='http'").fetchall()
    return {str(i): {"status": "ready" if a else "inactive", "since": None, "hint": "",
                     "last_message": berlin(z), "topics": n} for i, a, z, n in rows}


def tree(k, bid: int, prefix: str = "") -> list[dict]:
    rows = k.execute("SELECT name, last_value, type, time, count FROM ingest_name WHERE broker_id=%s AND starts_with(name, %s) "
                     "ORDER BY name", (bid, prefix)).fetchall()
    return [{"topic": n, "value": l, "time": berlin(z), "type": t, "fields": None, "count": a} for n, l, t, z, a in rows]


# ---------- Source management ----------
def _check_ips(v: list[str]) -> list[str]:
    v = [x.strip() for x in v if x.strip()]
    if len(v) > 20:
        raise ValueError(T("ips_max"))
    for x in v:
        try:
            ipaddress.ip_network(x, strict=False)
        except ValueError:
            raise ValueError(T("ip_invalid", x=x[:50]))
    return v


class SourceNew(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    allowed_ips: list[str] = Field(default_factory=config.ingest_default_ips)
    direct: bool = False
    rate_per_minute: int = Field(default=600, ge=1, le=6000)

    @field_validator("allowed_ips")
    @classmethod
    def _ips(cls, v):
        return _check_ips(v)


class SourceChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    allowed_ips: list[str] | None = None
    direct: bool | None = None
    rate_per_minute: int | None = Field(default=None, ge=1, le=6000)
    active: bool | None = None

    @field_validator("allowed_ips")
    @classmethod
    def _ips(cls, v):
        return None if v is None else _check_ips(v)


def _get_source(k, qid: int):
    if not k.execute("SELECT 1 FROM broker WHERE id=%s AND type='http'", (qid,)).fetchone():
        raise HTTPException(404, T("source_missing"))


@router.post("/api/ingest/sources", status_code=201)
def source_new(q: SourceNew):
    from .main import get_broker
    s = new_key()
    with db.connect() as k:
        qid = k.execute("INSERT INTO broker (name, host, port, type, key_hash, key_renewed, allowed_ips, direct, "
                        "rate_per_minute) VALUES (%s,'',0,'http',%s,now(),%s,%s,%s) RETURNING id",
                        (q.name, hash_of(s), q.allowed_ips, q.direct, q.rate_per_minute)).fetchone()[0]
        db.event(k, "source_created", q.name, qid)
    with _prot_lock:
        _log.pop(qid, None)        # the id can come back after deletion
    # The key appears only in this response; only its hash is stored.
    return {**get_broker(qid), "key": s, "example": example(s)}


@router.patch("/api/ingest/sources/{qid}")
def change_source(qid: int, q: SourceChange):
    from .main import get_broker
    parts, value = [], []
    for f in ("name", "allowed_ips", "direct", "rate_per_minute", "active"):
        v = getattr(q, f)
        if v is not None:
            parts.append(f"{f}=%s")
            value.append(v)
    with db.connect() as k:
        _get_source(k, qid)
        if parts:
            k.execute(f"UPDATE broker SET {', '.join(parts)}, updated=now() WHERE id=%s", (*value, qid))
            db.event(k, "source_updated", "", qid)
    return get_broker(qid)


@router.post("/api/ingest/sources/{qid}/key")
def renew_key(qid: int):
    """New key; the old one stops working immediately. The new one appears only in this response."""
    s = new_key()
    with db.connect() as k:
        _get_source(k, qid)
        k.execute("UPDATE broker SET key_hash=%s, key_renewed=now(), updated=now() WHERE id=%s", (hash_of(s), qid))
        db.event(k, "key_renewed", "", qid)
    return {"id": qid, "key": s, "example": example(s)}


@router.get("/api/ingest/sources/{qid}/log")
def log(qid: int):
    """Latest inbound requests (at most 50, since the last app start), newest first."""
    with db.connect() as k:
        _get_source(k, qid)
    with _prot_lock:
        return list(_log.get(qid, ()))


# ---------- Ingest ----------
def _prefill(k, rid: int, name: str, unit: str, description: str, hint: str):
    """Fill empty metadata: query parameter before unit in the value before derivation from the name (app/metadata.py).
    Fields the user has ever changed (meta_manual) stay untouched."""
    row = k.execute("SELECT unit, description, meta_auto, meta_manual, meta_source FROM series WHERE id=%s", (rid,)).fetchone()
    if not row:
        return
    current_unit, current_description, auto, manual, source = row
    new_value, from_ingest = {}, False
    if not current_unit and "unit" not in manual:
        e = unit or hint or metadata.derive_unit(name, "")
        if e:
            new_value["unit"] = e
            from_ingest = bool(unit or hint)
    if not current_description and "description" not in manual:
        new_value["description"] = description or metadata.derive_description(name, "")
        from_ingest = from_ingest or bool(description)
    if new_value:
        # Only if the row is still as read above (a user change saved in between must not be overwritten)
        k.execute(f"UPDATE series SET {', '.join(f + '=%s' for f in new_value)}, meta_auto=%s, meta_source=%s "
                  f"WHERE id=%s AND meta_manual=%s::text[] AND meta_auto=%s::text[] AND "
                  + " AND ".join(f"{f}=%s" for f in new_value),
                  (*new_value.values(), sorted(set(auto) | set(new_value)), "ingest" if from_ingest else (source or "derivation"), rid,
                   manual, auto, *({"unit": current_unit, "description": current_description}[f] for f in new_value)))


def _save(k, bid: int, direct: bool, name: str, type: str, value: float, raw: str,
               unit: str, description: str, hint: str) -> str:
    with k.transaction():
        new_name = k.execute("SELECT 1 FROM ingest_name WHERE broker_id=%s AND name=%s", (bid, name)).fetchone() is None
        if new_name and k.execute("SELECT count(*) FROM ingest_name WHERE broker_id=%s", (bid,)).fetchone()[0] >= NAMES_PER_SOURCE:
            raise HTTPException(422, T("names_too_many", n=NAMES_PER_SOURCE))
        k.execute("INSERT INTO ingest_name (broker_id, name, last_value, type, time, count) VALUES (%s,%s,%s,%s,now(),1) "
                  "ON CONFLICT (broker_id, name) DO UPDATE SET last_value=EXCLUDED.last_value, type=EXCLUDED.type, time=now(), "
                  "count=ingest_name.count+1", (bid, name, raw[:VALUE_MAX], type))
        hit = [a for a in k.execute("SELECT id, pattern, active, kind FROM selection WHERE broker_id=%s AND field='' ORDER BY id",
                                        (bid,)).fetchall() if w.matches(a[1], name)]
        if not hit and direct:
            k.execute("INSERT INTO selection (broker_id, pattern, field) VALUES (%s,%s,'') ON CONFLICT DO NOTHING", (bid, name))
            hit = k.execute("SELECT id, pattern, active, kind FROM selection WHERE broker_id=%s AND pattern=%s AND field=''",
                                (bid, name)).fetchall()
        active = [a for a in hit if a[2]]
        if not active:
            return "paused" if hit else "candidate"
        single = [a for a in active if not w.is_pattern(a[1])] or active
        a = single[0]
        rid, rtype, kind, max_jump = k.execute(
            "INSERT INTO series (broker_id, selection_id, topic, field, type, kind, name) VALUES (%s,%s,%s,'',%s,%s,%s) "
            "ON CONFLICT (broker_id, topic, field) DO UPDATE SET selection_id = COALESCE(series.selection_id, EXCLUDED.selection_id) "
            "RETURNING id, type, kind, max_jump", (bid, a[0], name, type, a[3], name)).fetchone()
        if rtype == "auto":
            k.execute("UPDATE series SET type=%s WHERE id=%s AND type='auto'", (type, rid))
        if kind == "counter":
            global discarded
            prev = k.execute("SELECT value FROM reading WHERE series_id=%s ORDER BY time DESC LIMIT 1", (rid,)).fetchone()
            with _counter_lock:
                z = {"prev": prev[0] if prev else None, "suspicion": _counter_suspicion.pop(rid, None)}
                write, n = w.counter_step(z, datetime.now(timezone.utc), value, max_jump)
                discarded += n
                if z["suspicion"] is not None:
                    _counter_suspicion[rid] = z["suspicion"]
            for time, wt, delta in write:
                k.execute("INSERT INTO reading (series_id, time, value, delta) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                          (rid, time, wt, delta))
        else:
            k.execute("INSERT INTO reading (series_id, time, value, delta) VALUES (%s, now(), %s, NULL) ON CONFLICT DO NOTHING",
                      (rid, value))
        _prefill(k, rid, name, unit, description, hint)
    return "recorded"


def _ingest(request: Request, key: str, name: str, raw: str | None) -> PlainTextResponse:
    if not KEY.match(key or ""):
        raise HTTPException(401, T("key_missing"))
    with db.connect() as k:
        q = k.execute("SELECT id, active, allowed_ips, direct, rate_per_minute FROM broker WHERE type='http' AND key_hash=%s",
                      (hash_of(key),)).fetchone()
        if not q:
            raise HTTPException(401, T("key_unknown"))
        bid, active, ips, direct, rate = q
        ip = sender(request)
        if not ip_allowed(ip, ips):
            _remember(bid, name, "", f"rejected: sender {ip[:45]} not allowed")
            raise HTTPException(403, T("sender_not_allowed"))
        if not active:
            raise HTTPException(403, T("source_off"))
        if not bucket.take(bid, rate):
            raise HTTPException(429, T("too_many_requests"))
        if len(name) > NAME_MAX or not NAME.match(name):
            _remember(bid, name, "", "rejected: invalid name")
            raise HTTPException(422, T("name_invalid"))
        raw = (raw or "").strip()
        erg = read_value(raw)
        if erg is None:
            _remember(bid, name, raw, "rejected: neither number nor state")
            raise HTTPException(422, T("value_invalid"))
        type, value, hint = erg
        p = request.query_params
        unit, description = p.get("unit", "")[:40].strip(), p.get("description", "")[:2000].strip()
        result = _save(k, bid, direct, name, type, value, raw, unit, description, hint)
    _remember(bid, name, raw, result)
    return PlainTextResponse("OK " + result, status_code=200 if result == "recorded" else 202)


@router.get("/ingest/{key}/{name:path}")
def ingest_get(request: Request, key: str, name: str, value: str | None = None):
    return _ingest(request, key, name, value)


@router.post("/ingest/{key}/{name:path}")
async def ingest_post(request: Request, key: str, name: str):
    """The body is the value as text ('<v>'). Loxone sends text/xml depending on version; the Content-Type is ignored.
    Also accepted: 'value=<v>' (form) and ?value= in the URL."""
    raw = (await request.body())[:VALUE_MAX * 4].decode("utf-8", "replace").strip()
    if raw.startswith("value="):
        raw = raw[len("value="):]
    if not raw:
        raw = request.query_params.get("value", "")
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_ingest, request, key, name, raw)
