"""System-API: Version und Einstellungen der Installation, Update-Prüfung und Update per Knopf, MCP-Zugang.

Update-Prüfung: eine GET-Anfrage an die GitHub-Releases-API (https://api.github.com/repos/<METR_UPDATE_REPO>/releases/latest),
höchstens alle 6 Stunden, abschaltbar mit METR_UPDATE_CHECK=off. Gesendet wird nur die Anfrage selbst (kein Zähler,
keine Kennung, keine Version). Aktualisieren übernimmt der Updater-Dienst im Compose (updater/updater.py);
die App kennt nur seine Adresse und den gemeinsamen Schlüssel (METR_UPDATER_URL, METR_UPDATER_TOKEN).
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

from .. import db, konfig
from ..texte import PRODUKT, sprache_installation, t as T

router = APIRouter()
PRUEF_ABSTAND = 6 * 3600
_stand = {"zeit": 0.0, "neueste": None, "fehler": "", "url": "", "notizen": ""}
_stand_lock = threading.Lock()
SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.\-]+))?$")


def semver(t: str):
    """(major, minor, patch, ist_endfassung) oder None. Vorabversionen (1.2.0-rc1) sind kleiner als 1.2.0."""
    m = SEMVER.match((t or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) is None


def neuer(neueste: str | None, aktuell: str) -> bool:
    a, n = semver(aktuell), semver(neueste or "")
    return bool(a and n and n > a)


# ---------- Einstellungen in der Datenbank ----------
def einstellung(k, schluessel: str, standard=None):
    r = k.execute("SELECT wert FROM einstellung WHERE schluessel=%s", (schluessel,)).fetchone()
    return r[0] if r else standard


def einstellung_setzen(k, schluessel: str, wert) -> None:
    k.execute("INSERT INTO einstellung (schluessel, wert) VALUES (%s,%s) ON CONFLICT (schluessel) "
              "DO UPDATE SET wert=EXCLUDED.wert, geaendert=now()", (schluessel, Jsonb(wert)))


# ---------- Darstellung: Standard-Farbschema der Installation und eigene Themes ----------
# Gleiche Liste wie web/src/darstellung.ts (THEMES). Die Wahl im Browser (localStorage) hat Vorrang vor diesem Standard.
THEMES = ("tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory")
STANDARD_THEME = THEMES[0]
STILE = ("offen", "glas", "kacheln")   # gleiche Liste wie web/src/darstellung.ts (STILE)
STANDARD_STIL = STILE[0]
# Wirkung (Licht, Tiefe, Charakter über Theme und Stil): gleiche Liste wie web/src/darstellung.ts (WIRKUNGEN); Standard Messgerät (02.12.2026)
WIRKUNGEN = ("flach", "ebenen", "material", "messgeraet")
STANDARD_WIRKUNG = "messgeraet"
_wirkung_puffer = {"zeit": 0.0, "wert": None}
_theme_puffer = {"zeit": 0.0, "wert": None}
_stil_puffer = {"zeit": 0.0, "wert": None}
_eigene_puffer = {"zeit": 0.0, "wert": None}

# Eigene Themes (Theme-Designer): drei Farben nach 60-30-10 und das daraus abgeleitete CSS. Das CSS rechnet der Browser
# mit web/src/theme/ableitung.mjs; der Server prüft es nur (Zeichenvorrat ohne < und \, nur Regeln für die eigene Id)
# und bettet es für den Standard der Installation in index.html ein (kein Flackern beim ersten Laden).
EIGEN_ID = re.compile(r"^eigen-[a-z0-9]{6,16}$")
HEXFARBE = re.compile(r"^#[0-9A-Fa-f]{6}$")
CSS_ZEICHEN = re.compile(r'^[A-Za-z0-9\s#:;.,()%\-\[\]="{}@*+_/!>]*$')
CSS_THEME = re.compile(r'data-theme="([^"]*)"')
MAX_EIGENE = 40
MAX_CSS = 60000


def eigene_themes(mit_css: bool = False) -> list[dict]:
    """Eigene Themes der Installation (gepuffert wie das Farbschema). Ohne Datenbank: die zuletzt gelesene Liste."""
    if _eigene_puffer["wert"] is None or time.time() - _eigene_puffer["zeit"] >= 10:
        try:
            with db.verbinden() as k:
                w = einstellung(k, "eigene_themes", [])
            _eigene_puffer.update(zeit=time.time(), wert=w if isinstance(w, list) else [])
        except Exception:
            pass
    liste = _eigene_puffer["wert"] or []
    return [dict(t) if mit_css else {x: t[x] for x in ("id", "name", "grund", "karte", "akzent")} for t in liste]


def _theme_gueltig(t: str) -> bool:
    return t in THEMES or any(e["id"] == t for e in eigene_themes())


def theme_standard() -> str:
    """Standard-Farbschema der Installation; kurz gepuffert, weil jede Startseite es braucht. Ohne Datenbank: tahini."""
    if _theme_puffer["wert"] and time.time() - _theme_puffer["zeit"] < 10:
        return _theme_puffer["wert"]
    try:
        with db.verbinden() as k:
            w = einstellung(k, "theme_standard", STANDARD_THEME)
    except Exception:
        return _theme_puffer["wert"] or STANDARD_THEME
    w = w if isinstance(w, str) and _theme_gueltig(w) else STANDARD_THEME
    _theme_puffer.update(zeit=time.time(), wert=w)
    return w


def stil_standard() -> str:
    """Standard-Stil der Installation (offen oder glas); gepuffert wie das Farbschema."""
    if _stil_puffer["wert"] and time.time() - _stil_puffer["zeit"] < 10:
        return _stil_puffer["wert"]
    try:
        with db.verbinden() as k:
            w = einstellung(k, "stil_standard", STANDARD_STIL)
    except Exception:
        return _stil_puffer["wert"] or STANDARD_STIL
    w = w if w in STILE else STANDARD_STIL
    _stil_puffer.update(zeit=time.time(), wert=w)
    return w


def wirkung_standard() -> str:
    """Standard-Wirkung der Installation; gepuffert wie Farbschema und Stil. Ohne Eintrag (auch bestehende Installationen): Messgerät."""
    if _wirkung_puffer["wert"] and time.time() - _wirkung_puffer["zeit"] < 10:
        return _wirkung_puffer["wert"]
    try:
        with db.verbinden() as k:
            w = einstellung(k, "wirkung_standard", STANDARD_WIRKUNG)
    except Exception:
        return _wirkung_puffer["wert"] or STANDARD_WIRKUNG
    w = w if w in WIRKUNGEN else STANDARD_WIRKUNG
    _wirkung_puffer.update(zeit=time.time(), wert=w)
    return w


_HTML_TAG = re.compile(r"<html\b[^>]*>", re.I)
_HEAD_ENDE = re.compile(r"</head>", re.I)


def _json_im_html(wert) -> str:
    """JSON, das in einem <script>-Element nicht ausbrechen kann."""
    return json.dumps(wert, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def index_mit_theme(html: str) -> str:
    """Startseite mit dem Standard der Installation im <html>-Tag: das Skript in index.html liest ihn vor dem ersten
    Rendern (kein Flackern) und nimmt nur eine gültige Browserwahl vorrangig. Eigene Themes: ihre Ids stehen im
    <html>-Tag (data-themes-eigen), Namen und Farben als JSON im Kopf, das CSS des Standards als <style>."""
    t = theme_standard()
    st = stil_standard()
    wi = wirkung_standard()
    eigene = eigene_themes(mit_css=True)
    ids = " ".join(e["id"] for e in eigene)
    sp = sprache_installation()   # leer: die Oberfläche nimmt die Browser-Sprache
    tag = (f'<html lang="{sp or "en"}" data-sprache-standard="{sp}" data-theme="{t}" data-theme-standard="{t}" data-stil="{st}"'
           f' data-stil-standard="{st}" data-wirkung="{wi}" data-wirkung-standard="{wi}" data-themes-eigen="{ids}">')
    html = _HTML_TAG.sub(tag, html, count=1)
    if eigene:
        kopf = f'<script type="application/json" id="metr-eigene-themes">{_json_im_html([{x: e[x] for x in ("id", "name", "grund", "karte", "akzent")} for e in eigene])}</script>'
        std = next((e for e in eigene if e["id"] == t), None)
        if std:
            kopf += f'<style id="metr-standard-theme">{std["css"]}</style>'
        html = _HEAD_ENDE.sub(lambda m: kopf + m.group(0), html, count=1)
    return html


class Darstellung(BaseModel):
    standard: str
    stil: str | None = None
    wirkung: str | None = None


def _darstellung() -> dict:
    return {"standard": theme_standard(), "themes": list(THEMES), "stil": stil_standard(), "stile": list(STILE),
            "wirkung": wirkung_standard(), "wirkungen": list(WIRKUNGEN),
            "eigene": eigene_themes()}


@router.get("/api/darstellung")
def darstellung_lesen():
    return _darstellung()


@router.put("/api/darstellung")
def darstellung_setzen(d: Darstellung):
    if not _theme_gueltig(d.standard):
        raise HTTPException(422, T("theme_unbekannt"))
    if d.stil is not None and d.stil not in STILE:
        raise HTTPException(422, T("stil_unbekannt"))
    if d.wirkung is not None and d.wirkung not in WIRKUNGEN:
        raise HTTPException(422, T("wirkung_unbekannt"))
    with db.verbinden() as k:
        einstellung_setzen(k, "theme_standard", d.standard)
        db.ereignis(k, "theme_standard", d.standard)
        if d.stil is not None:
            einstellung_setzen(k, "stil_standard", d.stil)
            db.ereignis(k, "stil_standard", d.stil)
        if d.wirkung is not None:
            einstellung_setzen(k, "wirkung_standard", d.wirkung)
            db.ereignis(k, "wirkung_standard", d.wirkung)
    _theme_puffer.update(zeit=time.time(), wert=d.standard)
    if d.stil is not None:
        _stil_puffer.update(zeit=time.time(), wert=d.stil)
    if d.wirkung is not None:
        _wirkung_puffer.update(zeit=time.time(), wert=d.wirkung)
    return _darstellung()


class EigenesTheme(BaseModel):
    id: str
    name: str
    grund: str
    karte: str
    akzent: str
    css: str


class EigenesThemeAen(BaseModel):
    name: str | None = None
    grund: str | None = None
    karte: str | None = None
    akzent: str | None = None
    css: str | None = None


def _name(n: str) -> str:
    n = " ".join((n or "").split())
    if not 1 <= len(n) <= 40 or any(ord(c) < 32 for c in n):
        raise HTTPException(422, T("theme_name"))
    return n


def _farbe(f: str) -> str:
    if not HEXFARBE.match(f or ""):
        raise HTTPException(422, T("theme_farbe"))
    return f.upper()


def _css(css: str, tid: str) -> str:
    """CSS aus der Ableitung im Browser: nur erlaubte Zeichen (kein Ausbruch aus <style>) und nur Regeln für dieses Theme."""
    if not css or len(css) > MAX_CSS or not CSS_ZEICHEN.match(css) or "</" in css:
        raise HTTPException(422, T("theme_css"))
    ziele = set(CSS_THEME.findall(css))
    if ziele != {tid} or not css.lstrip().startswith(f':root[data-theme="{tid}"]'):
        raise HTTPException(422, T("theme_css"))
    return css


def _eigene_speichern(k, liste: list[dict]) -> None:
    einstellung_setzen(k, "eigene_themes", liste)
    _eigene_puffer.update(zeit=time.time(), wert=liste)


def _oeffentlich(t: dict) -> dict:
    return {x: t[x] for x in ("id", "name", "grund", "karte", "akzent")}


@router.post("/api/darstellung/eigene", status_code=201)
def eigenes_anlegen(e: EigenesTheme):
    if not EIGEN_ID.match(e.id):
        raise HTTPException(422, T("theme_id"))
    neu = {"id": e.id, "name": _name(e.name), "grund": _farbe(e.grund), "karte": _farbe(e.karte), "akzent": _farbe(e.akzent),
           "css": _css(e.css, e.id)}
    with db.verbinden() as k:
        liste = einstellung(k, "eigene_themes", []) or []
        if any(t["id"] == e.id for t in liste):
            raise HTTPException(409, T("theme_id_vergeben"))
        if len(liste) >= MAX_EIGENE:
            raise HTTPException(409, T("theme_zu_viele", n=MAX_EIGENE))
        _eigene_speichern(k, [*liste, neu])
        db.ereignis(k, "theme_eigen_neu", neu["name"])
    return _oeffentlich(neu)


@router.patch("/api/darstellung/eigene/{tid}")
def eigenes_aendern(tid: str, e: EigenesThemeAen):
    with db.verbinden() as k:
        liste = einstellung(k, "eigene_themes", []) or []
        t = next((x for x in liste if x["id"] == tid), None)
        if not t:
            raise HTTPException(404, T("theme_unbekannt"))
        farben = {f: getattr(e, f) for f in ("grund", "karte", "akzent") if getattr(e, f) is not None}
        if farben and e.css is None:   # neue Farben nur zusammen mit dem neu abgeleiteten CSS
            raise HTTPException(422, T("theme_css"))
        neu = {**t, **({"name": _name(e.name)} if e.name is not None else {}), **{f: _farbe(v) for f, v in farben.items()},
               **({"css": _css(e.css, tid)} if e.css is not None else {})}
        _eigene_speichern(k, [neu if x["id"] == tid else x for x in liste])
        db.ereignis(k, "theme_eigen_geaendert", neu["name"])
    return _oeffentlich(neu)


@router.delete("/api/darstellung/eigene/{tid}", status_code=204)
def eigenes_loeschen(tid: str):
    """Löscht ein eigenes Theme. War es der Standard der Installation, gilt wieder Tahini."""
    with db.verbinden() as k:
        liste = einstellung(k, "eigene_themes", []) or []
        t = next((x for x in liste if x["id"] == tid), None)
        if not t:
            raise HTTPException(404, T("theme_unbekannt"))
        _eigene_speichern(k, [x for x in liste if x["id"] != tid])
        if einstellung(k, "theme_standard", STANDARD_THEME) == tid:
            einstellung_setzen(k, "theme_standard", STANDARD_THEME)
            _theme_puffer.update(zeit=time.time(), wert=STANDARD_THEME)
        db.ereignis(k, "theme_eigen_geloescht", t["name"])


@router.get("/api/info")
def info():
    return {"version": konfig.version(), "zeitzone": konfig.zeitzone(), "basis_url": konfig.basis_url(), "sprache": sprache_installation(),
            "theme_standard": theme_standard(), "stil_standard": stil_standard(),
            "wirkung_standard": wirkung_standard(), "login": konfig.login_an(), "update_pruefen": konfig.update_pruefen() and bool(konfig.update_repo()),
            "update_knopf": bool(konfig.updater_url() and konfig.updater_token())}


# ---------- Update-Prüfung ----------
def _pruefen(jetzt: bool = False) -> dict:
    repo = konfig.update_repo()
    if not konfig.update_pruefen() or not repo:
        return {"zeit": 0.0, "neueste": None, "fehler": "", "url": "", "notizen": ""}
    with _stand_lock:
        if not jetzt and time.time() - _stand["zeit"] < PRUEF_ABSTAND and _stand["zeit"]:
            return dict(_stand)
        if jetzt and time.time() - _stand["zeit"] < 60:   # Knopf „jetzt prüfen“: höchstens einmal je Minute
            return dict(_stand)
        _stand["zeit"] = time.time()
    try:
        r = httpx.get(f"{konfig.update_api()}/repos/{repo}/releases/latest", timeout=8, follow_redirects=False,
                      headers={"Accept": "application/vnd.github+json", "User-Agent": PRODUKT})
        if r.status_code == 404:
            neu = {"neueste": None, "fehler": T("gh_keine_version"), "url": "", "notizen": ""}
        elif r.status_code != 200:
            neu = {"neueste": None, "fehler": T("gh_status", status=r.status_code), "url": "", "notizen": ""}
        else:
            d = r.json()
            tag = str(d.get("tag_name", ""))[:50]
            neu = {"neueste": tag if semver(tag) else None, "fehler": "" if semver(tag) else T("gh_unlesbar"),
                   "url": str(d.get("html_url", ""))[:300], "notizen": str(d.get("body", "") or "")[:4000]}
    except (httpx.HTTPError, ValueError):
        neu = {"neueste": None, "fehler": T("gh_weg"), "url": "", "notizen": ""}
    with _stand_lock:
        _stand.update(neu)
        return dict(_stand)


@router.get("/api/update")
def update_stand(jetzt: bool = False):
    s = _pruefen(jetzt)
    aktuell = konfig.version()
    neueste = (s["neueste"] or "").lstrip("v") or None
    return {"aktuell": aktuell, "neueste": neueste, "verfuegbar": neuer(neueste, aktuell),
            "pruefen": konfig.update_pruefen() and bool(konfig.update_repo()), "fehler": s["fehler"],
            "url": s["url"] if s["url"].startswith("https://github.com/") else "", "notizen": s["notizen"],
            "knopf": bool(konfig.updater_url() and konfig.updater_token())}


def _updater(methode: str, pfad: str) -> dict:
    u, t = konfig.updater_url(), konfig.updater_token()
    if not (u and t):
        raise HTTPException(409, T("updater_fehlt"))
    try:
        r = httpx.request(methode, u + pfad, headers={"Authorization": f"Bearer {t}"}, timeout=10)
    except httpx.HTTPError:
        raise HTTPException(503, T("updater_weg"))
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400:
        raise HTTPException(r.status_code if r.status_code in (401, 409, 423) else 502, str(d.get("fehler", T("updater_fehler")))[:300])
    return d


@router.post("/api/update", status_code=202)
def update_starten():
    """Startet das Update: Sicherung der Datenbank, neue Images holen, App und Collector neu starten.
    Der Updater nimmt keine Parameter an; Dienste und Befehle sind in ihm fest."""
    return _updater("POST", "/aktualisieren")


@router.get("/api/update/lauf")
def update_lauf():
    return _updater("GET", "/stand")


# ---------- MCP-Zugang ----------
def mcp_zustand(k) -> dict:
    if konfig.mcp_ohne_token():
        return {"modus": "offen", "an": True, "token_gesetzt": False}
    an = bool(einstellung(k, "mcp_an", False))
    return {"modus": "token" if an else "aus", "an": an, "token_gesetzt": bool(einstellung(k, "mcp_token_hash", ""))}


def mcp_token_pruefen(token: str) -> bool:
    """True, wenn MCP eingeschaltet ist und der Schlüssel stimmt (Vergleich in konstanter Zeit)."""
    with db.verbinden() as k:
        if not einstellung(k, "mcp_an", False):
            return False
        h = einstellung(k, "mcp_token_hash", "")
    return bool(h) and bool(token) and hmac.compare_digest(h, hashlib.sha256(token.encode()).hexdigest())


@router.get("/api/mcp")
def mcp_holen():
    with db.verbinden() as k:
        return {**mcp_zustand(k), "adresse": konfig.basis_url() + "/mcp"}


class McpAen(BaseModel):
    an: bool


@router.put("/api/mcp")
def mcp_schalten(m: McpAen):
    if konfig.mcp_ohne_token():
        raise HTTPException(409, T("mcp_offen_fest"))
    with db.verbinden() as k:
        einstellung_setzen(k, "mcp_an", m.an)
        antwort = {**mcp_zustand(k), "adresse": konfig.basis_url() + "/mcp"}
        if m.an and not einstellung(k, "mcp_token_hash", ""):   # beim ersten Einschalten gleich einen Schlüssel erzeugen
            antwort["token"] = _token_neu(k)
            antwort["token_gesetzt"] = True
        db.ereignis(k, "mcp_an" if m.an else "mcp_aus", "")
    return antwort


def _token_neu(k) -> str:
    t = secrets.token_urlsafe(32)
    einstellung_setzen(k, "mcp_token_hash", hashlib.sha256(t.encode()).hexdigest())
    return t


@router.post("/api/mcp/token")
def mcp_token_erneuern():
    """Neuer Zugangsschlüssel; der alte gilt sofort nicht mehr. Er steht nur in dieser Antwort."""
    if konfig.mcp_ohne_token():
        raise HTTPException(409, T("mcp_offen_fest"))
    with db.verbinden() as k:
        t = _token_neu(k)
        db.ereignis(k, "mcp_schluessel_erneuert", "")
        return {**mcp_zustand(k), "token": t, "adresse": konfig.basis_url() + "/mcp"}
