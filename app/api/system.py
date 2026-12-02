"""System API: version and settings of the installation, update check and update by button, MCP access.

Update check: one GET request to the GitHub releases API (https://api.github.com/repos/<METR_UPDATE_REPO>/releases/latest),
at most every 6 hours, can be disabled with METR_UPDATE_CHECK=off. Only the request itself is sent (no counter,
no identifier, no version). The updater service in the compose file performs the update (updater/updater.py);
the app knows only its address and the shared key (METR_UPDATER_URL, METR_UPDATER_TOKEN).
"""
import hashlib
import hmac
import json
import re
import secrets
import threading
import time

import httpx
from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from .. import db, config
from ..i18n import PRODUCT, installation_language, t as T

router = APIRouter()
CHECK_GAP = 6 * 3600
_state = {"time": 0.0, "latest": None, "error": "", "url": "", "notes": ""}
_state_lock = threading.Lock()
SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.\-]+))?$")


def semver(t: str):
    """(major, minor, patch, is_final) or None. Pre-releases (1.2.0-rc1) are lower than 1.2.0."""
    m = SEMVER.match((t or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) is None


def is_newer(latest: str | None, current: str) -> bool:
    a, n = semver(current), semver(latest or "")
    return bool(a and n and n > a)


# ---------- Settings in the database ----------
def setting(k, key: str, defaultValue=None):
    r = k.execute("SELECT value FROM setting WHERE key=%s", (key,)).fetchone()
    return r[0] if r else defaultValue


def set_setting(k, key: str, value) -> None:
    k.execute("INSERT INTO setting (key, value) VALUES (%s,%s) ON CONFLICT (key) "
              "DO UPDATE SET value=EXCLUDED.value, updated=now()", (key, Jsonb(value)))


# ---------- Appearance: default color scheme of the installation and custom themes ----------
# Same list as web/src/appearance.ts (THEMES). The browser choice (localStorage) takes precedence over this default.
THEMES = ("tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory")
STANDARD_THEME = THEMES[0]
STYLES = ("open", "glass", "tiles")   # same list as web/src/appearance.ts (STYLES)
DEFAULT_STYLE = STYLES[0]
# Finish (light, depth, character on top of theme and style): same list as web/src/appearance.ts (FINISHES); default is the instrument finish (instrument) (02.12.2026)
FINISHES = ("flat", "layers", "material", "instrument")
DEFAULT_FINISH = "instrument"
_finish_buffer = {"time": 0.0, "value": None}
_theme_buffer = {"time": 0.0, "value": None}
_style_buffer = {"time": 0.0, "value": None}
_custom_buffer = {"time": 0.0, "value": None}

# Custom themes (theme designer): three colors by the 60-30-10 rule and the CSS derived from them. The browser computes
# the CSS with web/src/theme/derivation.mjs; the server only validates it (character set without < and \, only rules for the own id)
# and embeds it in index.html for the installation default (no flicker on first load).
CUSTOM_ID = re.compile(r"^custom-[a-z0-9]{6,16}$")
HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
CSS_CHARS = re.compile(r'^[A-Za-z0-9\s#:;.,()%\-\[\]="{}@*+_/!>]*$')
CSS_THEME = re.compile(r'data-theme="([^"]*)"')
MAX_CUSTOM = 40
MAX_CSS = 60000


def custom_themes(with_css: bool = False) -> list[dict]:
    """Custom themes of the installation (cached like the color scheme). Without a database: the list read last."""
    if _custom_buffer["value"] is None or time.time() - _custom_buffer["time"] >= 10:
        try:
            with db.connect() as k:
                w = setting(k, "custom_themes", [])
            _custom_buffer.update(time=time.time(), value=w if isinstance(w, list) else [])
        except Exception:
            pass
    items = _custom_buffer["value"] or []
    return [dict(t) if with_css else {x: t[x] for x in ("id", "name", "base", "card", "accent")} for t in items]


def _theme_valid(t: str) -> bool:
    return t in THEMES or any(e["id"] == t for e in custom_themes())


def default_theme() -> str:
    """Default color scheme of the installation; cached briefly because every start page needs it. Without a database: tahini."""
    if _theme_buffer["value"] and time.time() - _theme_buffer["time"] < 10:
        return _theme_buffer["value"]
    try:
        with db.connect() as k:
            w = setting(k, "default_theme", STANDARD_THEME)
    except Exception:
        return _theme_buffer["value"] or STANDARD_THEME
    w = w if isinstance(w, str) and _theme_valid(w) else STANDARD_THEME
    _theme_buffer.update(time=time.time(), value=w)
    return w


def default_style() -> str:
    """Default style of the installation (offen or glas); cached like the color scheme."""
    if _style_buffer["value"] and time.time() - _style_buffer["time"] < 10:
        return _style_buffer["value"]
    try:
        with db.connect() as k:
            w = setting(k, "default_style", DEFAULT_STYLE)
    except Exception:
        return _style_buffer["value"] or DEFAULT_STYLE
    w = w if w in STYLES else DEFAULT_STYLE
    _style_buffer.update(time=time.time(), value=w)
    return w


def default_finish() -> str:
    """Default finish of the installation; cached like color scheme and style. Without an entry (also existing installations): instrument."""
    if _finish_buffer["value"] and time.time() - _finish_buffer["time"] < 10:
        return _finish_buffer["value"]
    try:
        with db.connect() as k:
            w = setting(k, "default_finish", DEFAULT_FINISH)
    except Exception:
        return _finish_buffer["value"] or DEFAULT_FINISH
    w = w if w in FINISHES else DEFAULT_FINISH
    _finish_buffer.update(time=time.time(), value=w)
    return w


_HTML_TAG = re.compile(r"<html\b[^>]*>", re.I)
_HEAD_END = re.compile(r"</head>", re.I)


def _json_in_html(value) -> str:
    """JSON that cannot break out of a <script> element."""
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def index_with_theme(html: str) -> str:
    """Start page with the installation default in the <html> tag: the script in index.html reads it before the first
    render (no flicker) and gives precedence only to a valid browser choice. Custom themes: their ids are in the
    <html> tag (data-themes-eigen), names and colors as JSON in the head, the CSS of the default as <style>."""
    t = default_theme()
    st = default_style()
    wi = default_finish()
    customThemes = custom_themes(with_css=True)
    ids = " ".join(e["id"] for e in customThemes)
    sp = installation_language()   # empty: the UI uses the browser language
    tag = (f'<html lang="{sp or "en"}" data-language-default="{sp}" data-theme="{t}" data-theme-default="{t}" data-style="{st}"'
           f' data-style-default="{st}" data-finish="{wi}" data-finish-default="{wi}" data-themes-custom="{ids}">')
    html = _HTML_TAG.sub(tag, html, count=1)
    if customThemes:
        header = f'<script type="application/json" id="metr-custom-themes">{_json_in_html([{x: e[x] for x in ("id", "name", "base", "card", "accent")} for e in customThemes])}</script>'
        defaults = next((e for e in customThemes if e["id"] == t), None)
        if defaults:
            header += f'<style id="metr-default-theme">{defaults["css"]}</style>'
        html = _HEAD_END.sub(lambda m: header + m.group(0), html, count=1)
    return html


class Appearance(BaseModel):
    defaultValue: str
    style: str | None = None
    finish: str | None = None


def _appearance() -> dict:
    return {"defaultValue": default_theme(), "themes": list(THEMES), "style": default_style(), "styles": list(STYLES),
            "finish": default_finish(), "finishes": list(FINISHES),
            "customThemes": custom_themes()}


@router.get("/api/appearance")
def read_appearance():
    return _appearance()


@router.put("/api/appearance")
def set_appearance(d: Appearance):
    if not _theme_valid(d.defaultValue):
        raise HTTPException(422, T("theme_unknown"))
    if d.style is not None and d.style not in STYLES:
        raise HTTPException(422, T("style_unknown"))
    if d.finish is not None and d.finish not in FINISHES:
        raise HTTPException(422, T("finish_unknown"))
    with db.connect() as k:
        set_setting(k, "default_theme", d.defaultValue)
        db.event(k, "default_theme", d.defaultValue)
        if d.style is not None:
            set_setting(k, "default_style", d.style)
            db.event(k, "default_style", d.style)
        if d.finish is not None:
            set_setting(k, "default_finish", d.finish)
            db.event(k, "default_finish", d.finish)
    _theme_buffer.update(time=time.time(), value=d.defaultValue)
    if d.style is not None:
        _style_buffer.update(time=time.time(), value=d.style)
    if d.finish is not None:
        _finish_buffer.update(time=time.time(), value=d.finish)
    return _appearance()


class CustomTheme(BaseModel):
    id: str
    name: str
    base: str
    card: str
    accent: str
    css: str


class CustomThemeChange(BaseModel):
    name: str | None = None
    base: str | None = None
    card: str | None = None
    accent: str | None = None
    css: str | None = None


def _name(n: str) -> str:
    n = " ".join((n or "").split())
    if not 1 <= len(n) <= 40 or any(ord(c) < 32 for c in n):
        raise HTTPException(422, T("theme_name"))
    return n


def _color(f: str) -> str:
    if not HEX_COLOR.match(f or ""):
        raise HTTPException(422, T("theme_color"))
    return f.upper()


def _css(css: str, tid: str) -> str:
    """CSS from the derivation in the browser: only allowed characters (no breaking out of <style>) and only rules for this theme."""
    if not css or len(css) > MAX_CSS or not CSS_CHARS.match(css) or "</" in css:
        raise HTTPException(422, T("theme_css"))
    targets = set(CSS_THEME.findall(css))
    if targets != {tid} or not css.lstrip().startswith(f':root[data-theme="{tid}"]'):
        raise HTTPException(422, T("theme_css"))
    return css


def _save_custom(k, items: list[dict]) -> None:
    set_setting(k, "custom_themes", items)
    _custom_buffer.update(time=time.time(), value=items)


def _public(t: dict) -> dict:
    return {x: t[x] for x in ("id", "name", "base", "card", "accent")}


@router.post("/api/appearance/customThemes", status_code=201)
def create_custom(e: CustomTheme):
    if not CUSTOM_ID.match(e.id):
        raise HTTPException(422, T("theme_id"))
    new_value = {"id": e.id, "name": _name(e.name), "base": _color(e.base), "card": _color(e.card), "accent": _color(e.accent),
           "css": _css(e.css, e.id)}
    with db.connect() as k:
        items = setting(k, "custom_themes", []) or []
        if any(t["id"] == e.id for t in items):
            raise HTTPException(409, T("theme_id_taken"))
        if len(items) >= MAX_CUSTOM:
            raise HTTPException(409, T("theme_too_many", n=MAX_CUSTOM))
        _save_custom(k, [*items, new_value])
        db.event(k, "theme_custom_new", new_value["name"])
    return _public(new_value)


@router.patch("/api/appearance/customThemes/{tid}")
def change_custom(tid: str, e: CustomThemeChange):
    with db.connect() as k:
        items = setting(k, "custom_themes", []) or []
        t = next((x for x in items if x["id"] == tid), None)
        if not t:
            raise HTTPException(404, T("theme_unknown"))
        colors = {f: getattr(e, f) for f in ("base", "card", "accent") if getattr(e, f) is not None}
        if colors and e.css is None:   # new colors only together with the newly derived CSS
            raise HTTPException(422, T("theme_css"))
        new_value = {**t, **({"name": _name(e.name)} if e.name is not None else {}), **{f: _color(v) for f, v in colors.items()},
               **({"css": _css(e.css, tid)} if e.css is not None else {})}
        _save_custom(k, [new_value if x["id"] == tid else x for x in items])
        db.event(k, "theme_custom_changed", new_value["name"])
    return _public(new_value)


@router.delete("/api/appearance/customThemes/{tid}", status_code=204)
def delete_custom(tid: str):
    """Deletes a custom theme. If it was the installation default, Tahini applies again."""
    with db.connect() as k:
        items = setting(k, "custom_themes", []) or []
        t = next((x for x in items if x["id"] == tid), None)
        if not t:
            raise HTTPException(404, T("theme_unknown"))
        _save_custom(k, [x for x in items if x["id"] != tid])
        if setting(k, "default_theme", STANDARD_THEME) == tid:
            set_setting(k, "default_theme", STANDARD_THEME)
            _theme_buffer.update(time=time.time(), value=STANDARD_THEME)
        db.event(k, "theme_custom_deleted", t["name"])


@router.get("/api/info")
def info():
    return {"version": config.version(), "timezone": config.timezone(), "base_url": config.base_url(), "language": installation_language(),
            "default_theme": default_theme(), "default_style": default_style(),
            "default_finish": default_finish(), "login": config.login_enabled(), "update_check": config.update_check() and bool(config.update_repo()),
            "update_button": bool(config.updater_url() and config.updater_token())}


# ---------- Update check ----------
def _check(now: bool = False) -> dict:
    repo = config.update_repo()
    if not config.update_check() or not repo:
        return {"time": 0.0, "latest": None, "error": "", "url": "", "notes": ""}
    with _state_lock:
        if not now and time.time() - _state["time"] < CHECK_GAP and _state["time"]:
            return dict(_state)
        if now and time.time() - _state["time"] < 60:   # "check now" button: at most once per minute
            return dict(_state)
        _state["time"] = time.time()
    try:
        r = httpx.get(f"{config.update_api()}/repos/{repo}/releases/latest", timeout=8, follow_redirects=False,
                      headers={"Accept": "application/vnd.github+json", "User-Agent": PRODUCT})
        if r.status_code == 404:
            new_value = {"latest": None, "error": T("gh_no_version"), "url": "", "notes": ""}
        elif r.status_code != 200:
            new_value = {"latest": None, "error": T("gh_status", status=r.status_code), "url": "", "notes": ""}
        else:
            d = r.json()
            tag = str(d.get("tag_name", ""))[:50]
            new_value = {"latest": tag if semver(tag) else None, "error": "" if semver(tag) else T("gh_unreadable"),
                   "url": str(d.get("html_url", ""))[:300], "notes": str(d.get("body", "") or "")[:4000]}
    except (httpx.HTTPError, ValueError):
        new_value = {"latest": None, "error": T("gh_gone"), "url": "", "notes": ""}
    with _state_lock:
        _state.update(new_value)
        return dict(_state)


@router.get("/api/update")
def update_state(now: bool = False):
    s = _check(now)
    current = config.version()
    latest = (s["latest"] or "").lstrip("v") or None
    return {"current": current, "latest": latest, "available": is_newer(latest, current),
            "check": config.update_check() and bool(config.update_repo()), "error": s["error"],
            "url": s["url"] if s["url"].startswith("https://github.com/") else "", "notes": s["notes"],
            "button": bool(config.updater_url() and config.updater_token())}


def _updater(method: str, path: str) -> dict:
    u, t = config.updater_url(), config.updater_token()
    if not (u and t):
        raise HTTPException(409, T("updater_missing"))
    try:
        r = httpx.request(method, u + path, headers={"Authorization": f"Bearer {t}"}, timeout=10)
    except httpx.HTTPError:
        raise HTTPException(503, T("updater_gone"))
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400:
        raise HTTPException(r.status_code if r.status_code in (401, 409, 423) else 502, str(d.get("error", T("updater_error")))[:300])
    return d


@router.post("/api/update", status_code=202)
def start_update():
    """Starts the update: back up the database, pull new images, restart app and collector.
    The updater accepts no parameters; services and commands are fixed inside it."""
    return _updater("POST", "/update")


@router.get("/api/update/run")
def update_run():
    return _updater("GET", "/state")


# ---------- MCP access ----------
def mcp_state(k) -> dict:
    if config.mcp_no_token():
        return {"mode": "open", "enabled": True, "token_set": False}
    enabled = bool(setting(k, "mcp_enabled", False))
    return {"mode": "token" if enabled else "off", "enabled": enabled, "token_set": bool(setting(k, "mcp_token_hash", ""))}


def mcp_check_token(token: str) -> bool:
    """True if MCP is enabled and the key matches (constant-time comparison)."""
    with db.connect() as k:
        if not setting(k, "mcp_enabled", False):
            return False
        h = setting(k, "mcp_token_hash", "")
    return bool(h) and bool(token) and hmac.compare_digest(h, hashlib.sha256(token.encode()).hexdigest())


@router.get("/api/mcp")
def mcp_get():
    with db.connect() as k:
        return {**mcp_state(k), "address": config.base_url() + "/mcp"}


class McpChange(BaseModel):
    enabled: bool


@router.put("/api/mcp")
def mcp_switch(m: McpChange):
    if config.mcp_no_token():
        raise HTTPException(409, T("mcp_open_fixed"))
    with db.connect() as k:
        set_setting(k, "mcp_enabled", m.enabled)
        response = {**mcp_state(k), "address": config.base_url() + "/mcp"}
        if m.enabled and not setting(k, "mcp_token_hash", ""):   # on first enable, create a key right away
            response["token"] = _token_new(k)
            response["token_set"] = True
        db.event(k, "mcp_enabled" if m.enabled else "mcp_off", "")
    return response


def _token_new(k) -> str:
    t = secrets.token_urlsafe(32)
    set_setting(k, "mcp_token_hash", hashlib.sha256(t.encode()).hexdigest())
    return t


@router.post("/api/mcp/token")
def mcp_renew_token():
    """New access key; the old one stops working immediately. It appears only in this response."""
    if config.mcp_no_token():
        raise HTTPException(409, T("mcp_open_fixed"))
    with db.connect() as k:
        t = _token_new(k)
        db.event(k, "mcp_key_renewed", "")
        return {**mcp_state(k), "token": t, "address": config.base_url() + "/mcp"}
