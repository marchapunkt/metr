"""Home Assistant as a source: create, change, test the connection (type 'ha' in broker).

- The address (http(s)://host[:port]) is in broker.host; the long-lived access token is encrypted in broker.password_enc
  (Fernet, like the broker password). No response contains the token, only token_set.
- If the address changes without a new token, the stored token is discarded (otherwise it could be redirected to a
  foreign host), as with the broker password.
- In the add-on (METR_HA_SUPERVISOR=on) the app creates a source with the Supervisor address at startup; its token comes from
  the environment (SUPERVISOR_TOKEN) and is never stored. Address and token of this source cannot be changed.
Reading the sources: GET /api/broker (fields url, token_set, ha_states, supervisor).
"""
import json
import re

import psycopg
from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from .. import db, secret, config
from ..collector.ha import SUPERVISOR_URL, STATES, is_supervisor, ws_url
from ..i18n import t as T

router = APIRouter()
URL = re.compile(r"^https?://[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?(:\d{1,5})?(/[A-Za-z0-9._~\-/]*)?$")
STATE = re.compile(r"^[a-z0-9_ .\-]{1,40}$")


def check_url(u: str) -> str:
    u = (u or "").strip().rstrip("/")
    m = URL.match(u)
    port = m.group(2) if m else None
    if not m or (port and not 0 < int(port[1:]) < 65536):
        raise HTTPException(422, T("ha_url_invalid"))
    return u


def _port(u: str) -> int:
    m = re.match(r"^https?://[^/:]+:(\d+)", u)
    return int(m.group(1)) if m else (443 if u.startswith("https://") else 8123 if not is_supervisor(u) else 80)


def check_states(z: dict[str, int] | None) -> dict | None:
    if z is None:
        return None
    if len(z) > 50:
        raise HTTPException(422, T("ha_states_invalid"))
    out = {}
    for k, v in z.items():
        k = str(k).strip().lower()
        if not STATE.match(k) or v not in (0, 1):
            raise HTTPException(422, T("ha_states_invalid"))
        out[k] = int(v)
    return out


class SourceNew(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=8, max_length=300)
    token: str = Field(min_length=20, max_length=1000)
    states: dict[str, int] | None = None
    active: bool = True

    @field_validator("token")
    @classmethod
    def _token(cls, v):
        v = v.strip()
        if any(c.isspace() for c in v):
            raise ValueError("Token must not contain whitespace")
        return v


class SourceChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    url: str | None = Field(default=None, max_length=300)
    token: str | None = Field(default=None, max_length=1000)    # None: unchanged
    states: dict[str, int] | None = None                     # {} = default
    active: bool | None = None


class Check(BaseModel):
    url: str | None = Field(default=None, max_length=300)
    token: str | None = Field(default=None, max_length=1000)
    source_id: int | None = None          # use the stored token of this source


def _encrypt(t: str) -> bytes:
    try:
        return secret.encrypt(t)
    except secret.KeyMissing:
        raise HTTPException(503, T("ha_key_missing"))


def default_states() -> dict:
    return dict(STATES)


@router.get("/api/ha/default")
def defaultValue():
    """Default mapping of the states (for the UI)."""
    return {"states": default_states(), "supervisor": config.ha_supervisor()}


@router.post("/api/ha/sources", status_code=201)
def source_new(q: SourceNew):
    url = check_url(q.url)
    if is_supervisor(url):
        raise HTTPException(422, T("ha_supervisor_fixed"))
    z = check_states(q.states)
    enc = _encrypt(q.token)
    with db.connect() as k:
        bid = k.execute("INSERT INTO broker (name, host, port, password_enc, active, type, ha_states) "
                        "VALUES (%s,%s,%s,%s,%s,'ha',%s) RETURNING id",
                        (q.name, url, _port(url), enc, q.active, Jsonb(z) if z else None)).fetchone()[0]
        db.event(k, "broker_created", q.name, bid)
    from .main import get_broker
    return get_broker(bid)


@router.patch("/api/ha/sources/{qid}")
def change_source(qid: int, q: SourceChange):
    parts, values = [], []
    with db.connect() as k, k.transaction():
        previous = k.execute("SELECT host, password_enc, type FROM broker WHERE id=%s FOR UPDATE", (qid,)).fetchone()
        if not previous or previous[2] != "ha":
            raise HTTPException(404, T("ha_not_found"))
        fixed = is_supervisor(previous[0])
        discarded = False
        if q.name is not None:
            parts.append("name=%s")
            values.append(q.name)
        if q.active is not None:
            parts.append("active=%s")
            values.append(q.active)
        if q.states is not None:
            z = check_states(q.states)
            parts.append("ha_states=%s")
            values.append(Jsonb(z) if z else None)
        if q.url is not None or q.token is not None:
            if fixed:
                raise HTTPException(422, T("ha_supervisor_fixed"))
        if q.token is not None:
            t = q.token.strip()
            if t and (len(t) < 20 or any(c.isspace() for c in t)):
                raise HTTPException(422, T("ha_token_invalid"))
            parts.append("password_enc=%s")
            values.append(_encrypt(t) if t else None)
        if q.url is not None:
            url = check_url(q.url)
            if is_supervisor(url):
                raise HTTPException(422, T("ha_supervisor_fixed"))
            if url != previous[0]:
                parts += ["host=%s", "port=%s"]
                values += [url, _port(url)]
                if q.token is None and previous[1] is not None:   # new target without a new token: discard the token
                    parts.append("password_enc=NULL")
                    discarded = True
        if parts:
            name = k.execute(f"UPDATE broker SET {', '.join(parts)}, updated=now() WHERE id=%s RETURNING name",
                             (*values, qid)).fetchone()[0]
            db.event(k, "broker_changed", name, qid)
    from .main import get_broker
    return {**get_broker(qid), "token_discarded": discarded}


@router.post("/api/ha/check")
def check(p: Check):
    """One-off probe: log in to the WebSocket API. Response: ok, version, number of entities, or fehler (error).
    The token never appears in the response."""
    from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI
    from websockets.sync.client import connect
    from ..collector.ha import MAX_MESSAGE, token_for
    token, url = (p.token or "").strip(), p.url
    if p.source_id is not None:
        with db.connect() as k:
            row = k.execute("SELECT host, password_enc, type FROM broker WHERE id=%s", (p.source_id,)).fetchone()
        if not row or row[2] != "ha":
            raise HTTPException(404, T("ha_not_found"))
        url = url or row[0]
        if not token:
            if url.rstrip("/") != row[0].rstrip("/"):
                raise HTTPException(422, T("ha_token_required"))   # never send the stored token to a different address
            try:
                token = token_for({"host": row[0], "password_enc": row[1]}) or ""
            except secret.KeyMissing:
                raise HTTPException(503, T("ha_key_missing"))
    url = check_url(url or "") if not is_supervisor(url or "") else SUPERVISOR_URL
    if not token:
        raise HTTPException(422, T("ha_token_required"))
    try:
        with connect(ws_url(url), open_timeout=8, close_timeout=2, max_size=MAX_MESSAGE, ping_interval=None) as ws:
            if json.loads(ws.recv(timeout=8)).get("type") != "auth_required":
                return {"ok": False, "error": T("ha_no_api")}
            ws.send(json.dumps({"type": "auth", "access_token": token}))
            m = json.loads(ws.recv(timeout=8))
            if m.get("type") != "auth_ok":
                return {"ok": False, "error": T("ha_token_wrong")}
            ws.send(json.dumps({"id": 1, "type": "get_states"}))
            r = json.loads(ws.recv(timeout=15))
            n = len(r.get("result") or []) if r.get("success") else None
            return {"ok": True, "version": str(m.get("ha_version", "")), "entities": n}
    except (OSError, ConnectionClosed, InvalidHandshake, InvalidURI, TimeoutError, ValueError) as e:
        return {"ok": False, "error": T("ha_unreachable", kind=type(e).__name__)}


def ensure_supervisor_source(k: psycopg.Connection) -> int | None:
    """Add-on: exactly one source with the Supervisor address (token from SUPERVISOR_TOKEN). Idempotent."""
    if not config.ha_supervisor():
        return None
    row = k.execute("SELECT id FROM broker WHERE type='ha' AND host=%s ORDER BY id LIMIT 1", (SUPERVISOR_URL,)).fetchone()
    if row:
        return row[0]
    bid = k.execute("INSERT INTO broker (name, host, port, type, active) VALUES (%s,%s,80,'ha',true) RETURNING id",
                    (T("ha_default_name"), SUPERVISOR_URL)).fetchone()[0]
    db.event(k, "broker_created", T("ha_default_name"), bid)
    return bid
