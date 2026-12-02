"""Login to the UI (METR_LOGIN=on, the default of a new installation).

- A user `admin` with password `admin` is created on first start. The password must be changed at the first login;
  until then every /api request except the login is answered with 403.
- Passwords as argon2id hash. Session as a random value in the cookie (HttpOnly, SameSite=Strict, Secure on https);
  only its SHA-256 is stored. Expires after 30 days.
- Protection against brute force: after 5 failed attempts in 15 minutes per sender address (and per user name) 429.
- Outside the login: /ingest/* (own key per source) and /mcp (own access key), the web UI
  itself (static files, it shows the login form) and GET /api/anmeldung (state).
- METR_LOGIN=off: everything as before the login (protection is the network boundary).
- Home Assistant add-on (METR_INGRESS=on): requests whose sender (TCP peer, never X-Forwarded-For) is the
  Supervisor's ingress proxy (METR_INGRESS_PROXY, default 172.30.32.2) count as logged in. HA has already checked the
  user then (ingress session); the name comes from X-Remote-User-Display-Name/-Name. The same headers from
  any other sender are ignored; there the login applies as usual. Writing requests through ingress: Origin
  must match X-Forwarded-Host (the Supervisor sets it to the host under which HA was opened).
"""
import hashlib
import json
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import anyio.to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import db, config
from .i18n import PRODUCT, t as T

router = APIRouter()
COOKIE = PRODUCT.replace("-", "_") + "_session"
LIFETIME = timedelta(days=30)
FAIL_MAX, FAIL_WINDOW = 5, 15 * 60
PW_MIN = 10
_ph = PasswordHasher()

# Routes that work without a session (the rest of /api needs one)
OPEN = {("GET", "/api/login"), ("POST", "/api/login"), ("POST", "/api/logout")}
# Routes that work with a session even before the password change
BEFORE_SWITCH = OPEN | {("POST", "/api/login/password")}

INGEST_PATHS = ("/ingest/",)   # paths served on the ingest port (METR_INGEST_PORT); everything else is refused there


def _sha(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def set_up(c) -> None:
    """Creates admin/admin if there is no user yet (idempotent); cleans up expired sessions."""
    if c.execute("SELECT count(*) FROM app_user").fetchone()[0] == 0:
        c.execute("INSERT INTO app_user (name, hash, must_change) VALUES ('admin', %s, true) ON CONFLICT DO NOTHING",
                  (hash_password("admin"),))
    c.execute("DELETE FROM session WHERE expires < now()")


# ---------- Failed attempts ----------
class _Lock:
    def __init__(self):
        self.lock = threading.Lock()
        self.error: dict[str, deque] = {}

    def _clean_up(self, k: str, now: float) -> deque:
        d = self.error.setdefault(k, deque())
        while d and now - d[0] > FAIL_WINDOW:
            d.popleft()
        return d

    def blocked(self, *key: str) -> int:
        """Seconds until the next attempt (0 = free)."""
        now = time.monotonic()
        with self.lock:
            rest = 0
            for k in key:
                d = self._clean_up(k, now)
                if len(d) >= FAIL_MAX:
                    rest = max(rest, int(FAIL_WINDOW - (now - d[0])) + 1)
            return rest

    def failure(self, *key: str) -> None:
        now = time.monotonic()
        with self.lock:
            for k in key:
                self._clean_up(k, now).append(now)
            if len(self.error) > 10_000:      # limit memory
                for k in [k for k, d in self.error.items() if not d][:5000]:
                    self.error.pop(k, None)

    def success(self, *key: str) -> None:
        with self.lock:
            for k in key:
                self.error.pop(k, None)


lock = _Lock()


def _address(request: Request) -> str:
    return request.client.host if request.client else "?"


def ingress_user(scope) -> str | None:
    """Name of the HA user if the request comes from the ingress proxy (METR_INGRESS=on), otherwise None."""
    if not config.ingress_enabled():
        return None
    client = scope.get("client") or (None, None)
    if client[0] not in config.ingress_proxies():
        return None
    header = dict(scope.get("headers") or [])
    for k in (b"x-remote-user-display-name", b"x-remote-user-name"):
        v = header.get(k, b"").decode("utf-8", "replace").strip()
        if v:
            return v[:100]
    return "homeassistant"


# ---------- Session ----------
def read_session(token: str | None):
    """(user_id, name, must_change) or None."""
    if not token or len(token) > 200:
        return None
    with db.connect() as k:
        return k.execute("SELECT b.id, b.name, b.must_change FROM session s JOIN app_user b ON b.id = s.user_id "
                         "WHERE s.token_hash=%s AND s.expires > now()", (_sha(token),)).fetchone()


def _read_cookie(headers) -> str | None:
    for k, v in headers:
        if k == b"cookie":
            for part in v.decode("latin-1").split(";"):
                n, _, w = part.strip().partition("=")
                if n == COOKIE:
                    return w
    return None


def _secure(request: Request) -> bool:
    return config.base_url().startswith("https://") or request.headers.get("x-forwarded-proto", "") == "https"


def _set_cookie(resp: Response, request: Request, token: str) -> None:
    resp.set_cookie(COOKIE, token, max_age=int(LIFETIME.total_seconds()), httponly=True, samesite="strict",
                    secure=_secure(request), path="/")


def _new_session(k, bid: int) -> str:
    token = secrets.token_urlsafe(32)
    k.execute("INSERT INTO session (token_hash, user_id, expires) VALUES (%s,%s,%s)",
              (_sha(token), bid, datetime.now(timezone.utc) + LIFETIME))
    return token


class SignIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=500)


class Change(BaseModel):
    old: str = Field(min_length=1, max_length=500)
    new_value: str = Field(alias="newValue", min_length=1, max_length=500)   # JSON field newValue (as in the UI)


@router.get("/api/login")
def state(request: Request):
    ib = ingress_user(request.scope)
    if ib is not None:
        return {"login": True, "loggedIn": True, "username": ib, "must_change": False, "ingress": True}
    if not config.login_enabled():
        return {"login": False, "loggedIn": True, "username": None, "must_change": False}
    s = read_session(request.cookies.get(COOKIE))
    return {"login": True, "loggedIn": bool(s), "username": s[1] if s else None, "must_change": bool(s and s[2])}


@router.post("/api/login")
def signIn(a: SignIn, request: Request, response: Response):
    if not config.login_enabled():
        return {"login": False, "loggedIn": True, "must_change": False}
    ip, user = "ip:" + _address(request), "name:" + a.name.lower()
    rest = lock.blocked(ip, user)
    if rest:
        raise HTTPException(429, T("too_many_attempts", minutes=(rest + 59) // 60),
                            headers={"Retry-After": str(rest)})
    with db.connect() as k:
        row = k.execute("SELECT id, hash, must_change FROM app_user WHERE name=%s", (a.name,)).fetchone()
        try:
            ok = row is not None and _ph.verify(row[1], a.password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            ok = False
        if not ok:
            if row is None:   # same compute time as for a wrong password (do not let user names be guessed)
                try:
                    _ph.verify(_DUMMY, a.password)
                except (VerifyMismatchError, VerificationError, InvalidHashError):
                    pass
            lock.failure(ip, user)
            raise HTTPException(401, T("login_wrong"))
        lock.success(ip, user)
        if _ph.check_needs_rehash(row[1]):
            k.execute("UPDATE app_user SET hash=%s WHERE id=%s", (hash_password(a.password), row[0]))
        token = _new_session(k, row[0])
    _set_cookie(response, request, token)
    return {"login": True, "loggedIn": True, "username": a.name, "must_change": row[2]}


@router.post("/api/logout")
def signOut(request: Request, response: Response):
    t = request.cookies.get(COOKIE)
    if t:
        with db.connect() as k:
            k.execute("DELETE FROM session WHERE token_hash=%s", (_sha(t),))
    response.delete_cookie(COOKIE, path="/")
    return {"loggedIn": False}


@router.post("/api/login/password")
def change_password(w: Change, request: Request, response: Response):
    if not config.login_enabled():
        raise HTTPException(409, T("login_off"))
    s = read_session(request.cookies.get(COOKIE))
    if not s:
        raise HTTPException(401, T("login_required"))
    if len(w.new_value) < PW_MIN:
        raise HTTPException(422, T("pw_too_short", n=PW_MIN))
    if w.new_value == w.old or w.new_value.lower() in {"admin", s[1].lower()}:
        raise HTTPException(422, T("pw_same"))
    ip = "ip:" + _address(request)
    if lock.blocked(ip):
        raise HTTPException(429, T("too_many_attempts_short"))
    with db.connect() as k, k.transaction():
        h = k.execute("SELECT hash FROM app_user WHERE id=%s FOR UPDATE", (s[0],)).fetchone()[0]
        try:
            _ph.verify(h, w.old)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            lock.failure(ip)
            raise HTTPException(403, T("pw_old_wrong"))
        k.execute("UPDATE app_user SET hash=%s, must_change=false, updated=now() WHERE id=%s", (hash_password(w.new_value), s[0]))
        k.execute("DELETE FROM session WHERE user_id=%s", (s[0],))   # all old sessions end
        token = _new_session(k, s[0])
    _set_cookie(response, request, token)
    return {"loggedIn": True, "username": s[1], "must_change": False}


_DUMMY = _ph.hash(secrets.token_urlsafe(16))


# ---------- Protection of all /api routes (pure ASGI layer, so the live stream streams unchanged) ----------
async def _response(send, status: int, text: str, extra: list | None = None):
    body = json.dumps({"detail": text}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())] + (extra or [])})
    await send({"type": "http.response.body", "body": body})


class Protection:
    """1) Dedicated input port (METR_INGEST_PORT_INTERNAL): only /ingest/* there.
    2) METR_LOGIN=on: /api/* only with a valid session; before the password change only the login.
       Writing requests with a foreign Origin are rejected (in addition to SameSite=Strict)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = scope.get("path", ""), scope.get("method", "GET")
        ep = config.ingest_port()
        server = scope.get("server") or (None, None)
        if ep and server[1] == ep and not path.startswith(INGEST_PATHS):
            return await _response(send, 404, T("only_ingest"))
        if not path.startswith("/api/"):
            return await self.app(scope, receive, send)
        ib = ingress_user(scope)
        if ib is not None:   # Ingress: HA has logged in; check the origin against the host under which HA was opened
            if method not in ("GET", "HEAD", "OPTIONS"):
                header = dict(scope.get("headers") or [])
                origin = header.get(b"origin", b"").decode("latin-1")
                host = (header.get(b"x-forwarded-host") or header.get(b"host", b"")).decode("latin-1")
                if origin and origin.split("://", 1)[-1] != host:
                    return await _response(send, 403, T("foreign_origin"))
            scope.setdefault("state", {})["username"] = ib
            return await self.app(scope, receive, send)
        if not config.login_enabled():
            return await self.app(scope, receive, send)
        if method not in ("GET", "HEAD", "OPTIONS"):
            header = dict(scope.get("headers") or [])
            origin, host = header.get(b"origin", b"").decode("latin-1"), header.get(b"host", b"").decode("latin-1")
            if origin and origin.split("://", 1)[-1] != host:
                return await _response(send, 403, T("foreign_origin"))
        if (method, path) in OPEN:
            return await self.app(scope, receive, send)
        s = await anyio.to_thread.run_sync(read_session, _read_cookie(scope.get("headers") or []))
        if not s:
            return await _response(send, 401, T("login_required"))
        if s[2] and (method, path) not in BEFORE_SWITCH:
            return await _response(send, 403, T("pw_change_first"))
        scope.setdefault("state", {})["username"] = s[1]
        return await self.app(scope, receive, send)
