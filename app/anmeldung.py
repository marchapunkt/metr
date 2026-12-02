"""Anmeldung an der Oberfläche (METR_LOGIN=on, Standard einer neuen Installation).

- Ein Benutzer `admin` mit Passwort `admin` entsteht beim ersten Start. Er muss das Passwort bei der ersten Anmeldung
  ändern; bis dahin antwortet jede /api-Anfrage außer der Anmeldung mit 403.
- Passwörter als argon2id-Hash. Sitzung als Zufallswert im Cookie (HttpOnly, SameSite=Strict, Secure bei https);
  gespeichert ist nur sein SHA-256. Ablauf nach 30 Tagen.
- Schutz gegen Durchprobieren: nach 5 Fehlversuchen in 15 Minuten je Absender-Adresse (und je Benutzername) 429.
- Außerhalb des Logins: /eingang/* (eigener Schlüssel je Quelle) und /mcp (eigener Zugangsschlüssel), die Weboberfläche
  selbst (statische Dateien, sie zeigt die Anmeldemaske) und GET /api/anmeldung (Zustand).
- METR_LOGIN=off: alles wie vor dem Login (Schutz ist die Netzgrenze).
- Home-Assistant-Add-on (METR_INGRESS=on): Anfragen, deren Absender (TCP-Gegenstelle, nie X-Forwarded-For) der
  Ingress-Proxy des Supervisors ist (METR_INGRESS_PROXY, Standard 172.30.32.2), gelten als angemeldet. HA hat den Benutzer
  dann schon geprüft (Ingress-Sitzung); sein Name kommt aus X-Remote-User-Display-Name/-Name. Dieselben Kopfzeilen von
  jedem anderen Absender werden ignoriert, dort gilt der Login wie sonst. Schreibende Anfragen über Ingress: Origin
  muss zu X-Forwarded-Host passen (den setzt der Supervisor auf den Host, unter dem HA aufgerufen wurde).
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

from . import db, konfig
from .texte import PRODUKT, t as T

router = APIRouter()
COOKIE = PRODUKT.replace("-", "_") + "_sitzung"
LAUFZEIT = timedelta(days=30)
FEHL_MAX, FEHL_FENSTER = 5, 15 * 60
PW_MIN = 10
_ph = PasswordHasher()

# Wege, die ohne Sitzung gehen (Rest von /api braucht eine)
OFFEN = {("GET", "/api/anmeldung"), ("POST", "/api/anmeldung"), ("POST", "/api/abmeldung")}
# Wege, die mit Sitzung auch vor dem Passwortwechsel gehen
VOR_WECHSEL = OFFEN | {("POST", "/api/anmeldung/passwort")}


def _sha(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def hash_passwort(pw: str) -> str:
    return _ph.hash(pw)


def einrichten(c) -> None:
    """Legt admin/admin an, wenn es noch keinen Benutzer gibt (idempotent); räumt abgelaufene Sitzungen auf."""
    if c.execute("SELECT count(*) FROM benutzer").fetchone()[0] == 0:
        c.execute("INSERT INTO benutzer (name, hash, muss_wechseln) VALUES ('admin', %s, true) ON CONFLICT DO NOTHING",
                  (hash_passwort("admin"),))
    c.execute("DELETE FROM sitzung WHERE ablauf < now()")


# ---------- Fehlversuche ----------
class _Sperre:
    def __init__(self):
        self.lock = threading.Lock()
        self.fehler: dict[str, deque] = {}

    def _aufraeumen(self, k: str, jetzt: float) -> deque:
        d = self.fehler.setdefault(k, deque())
        while d and jetzt - d[0] > FEHL_FENSTER:
            d.popleft()
        return d

    def gesperrt(self, *schluessel: str) -> int:
        """Sekunden bis zum nächsten Versuch (0 = frei)."""
        jetzt = time.monotonic()
        with self.lock:
            rest = 0
            for k in schluessel:
                d = self._aufraeumen(k, jetzt)
                if len(d) >= FEHL_MAX:
                    rest = max(rest, int(FEHL_FENSTER - (jetzt - d[0])) + 1)
            return rest

    def fehlschlag(self, *schluessel: str) -> None:
        jetzt = time.monotonic()
        with self.lock:
            for k in schluessel:
                self._aufraeumen(k, jetzt).append(jetzt)
            if len(self.fehler) > 10_000:      # Speicher begrenzen
                for k in [k for k, d in self.fehler.items() if not d][:5000]:
                    self.fehler.pop(k, None)

    def erfolg(self, *schluessel: str) -> None:
        with self.lock:
            for k in schluessel:
                self.fehler.pop(k, None)


sperre = _Sperre()


def _adresse(request: Request) -> str:
    return request.client.host if request.client else "?"


def ingress_benutzer(scope) -> str | None:
    """Name des HA-Benutzers, wenn die Anfrage vom Ingress-Proxy kommt (METR_INGRESS=on), sonst None."""
    if not konfig.ingress_an():
        return None
    client = scope.get("client") or (None, None)
    if client[0] not in konfig.ingress_proxies():
        return None
    kopf = dict(scope.get("headers") or [])
    for k in (b"x-remote-user-display-name", b"x-remote-user-name"):
        v = kopf.get(k, b"").decode("utf-8", "replace").strip()
        if v:
            return v[:100]
    return "homeassistant"


# ---------- Sitzung ----------
def sitzung_lesen(token: str | None):
    """(benutzer_id, name, muss_wechseln) oder None."""
    if not token or len(token) > 200:
        return None
    with db.verbinden() as k:
        return k.execute("SELECT b.id, b.name, b.muss_wechseln FROM sitzung s JOIN benutzer b ON b.id = s.benutzer_id "
                         "WHERE s.token_hash=%s AND s.ablauf > now()", (_sha(token),)).fetchone()


def _cookie_lesen(headers) -> str | None:
    for k, v in headers:
        if k == b"cookie":
            for teil in v.decode("latin-1").split(";"):
                n, _, w = teil.strip().partition("=")
                if n == COOKIE:
                    return w
    return None


def _sicher(request: Request) -> bool:
    return konfig.basis_url().startswith("https://") or request.headers.get("x-forwarded-proto", "") == "https"


def _cookie_setzen(resp: Response, request: Request, token: str) -> None:
    resp.set_cookie(COOKIE, token, max_age=int(LAUFZEIT.total_seconds()), httponly=True, samesite="strict",
                    secure=_sicher(request), path="/")


def _neue_sitzung(k, bid: int) -> str:
    token = secrets.token_urlsafe(32)
    k.execute("INSERT INTO sitzung (token_hash, benutzer_id, ablauf) VALUES (%s,%s,%s)",
              (_sha(token), bid, datetime.now(timezone.utc) + LAUFZEIT))
    return token


class Anmelden(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    passwort: str = Field(min_length=1, max_length=500)


class Wechsel(BaseModel):
    alt: str = Field(min_length=1, max_length=500)
    neu: str = Field(min_length=1, max_length=500)


@router.get("/api/anmeldung")
def zustand(request: Request):
    ib = ingress_benutzer(request.scope)
    if ib is not None:
        return {"login": True, "angemeldet": True, "benutzer": ib, "muss_wechseln": False, "ingress": True}
    if not konfig.login_an():
        return {"login": False, "angemeldet": True, "benutzer": None, "muss_wechseln": False}
    s = sitzung_lesen(request.cookies.get(COOKIE))
    return {"login": True, "angemeldet": bool(s), "benutzer": s[1] if s else None, "muss_wechseln": bool(s and s[2])}


@router.post("/api/anmeldung")
def anmelden(a: Anmelden, request: Request, response: Response):
    if not konfig.login_an():
        return {"login": False, "angemeldet": True, "muss_wechseln": False}
    ip, nutzer = "ip:" + _adresse(request), "name:" + a.name.lower()
    rest = sperre.gesperrt(ip, nutzer)
    if rest:
        raise HTTPException(429, T("zu_viele_versuche", minuten=(rest + 59) // 60),
                            headers={"Retry-After": str(rest)})
    with db.verbinden() as k:
        row = k.execute("SELECT id, hash, muss_wechseln FROM benutzer WHERE name=%s", (a.name,)).fetchone()
        try:
            ok = row is not None and _ph.verify(row[1], a.passwort)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            ok = False
        if not ok:
            if row is None:   # gleiche Rechenzeit wie bei falschem Passwort (Benutzernamen nicht erraten lassen)
                try:
                    _ph.verify(_DUMMY, a.passwort)
                except (VerifyMismatchError, VerificationError, InvalidHashError):
                    pass
            sperre.fehlschlag(ip, nutzer)
            raise HTTPException(401, T("anmeldung_falsch"))
        sperre.erfolg(ip, nutzer)
        if _ph.check_needs_rehash(row[1]):
            k.execute("UPDATE benutzer SET hash=%s WHERE id=%s", (hash_passwort(a.passwort), row[0]))
        token = _neue_sitzung(k, row[0])
    _cookie_setzen(response, request, token)
    return {"login": True, "angemeldet": True, "benutzer": a.name, "muss_wechseln": row[2]}


@router.post("/api/abmeldung")
def abmelden(request: Request, response: Response):
    t = request.cookies.get(COOKIE)
    if t:
        with db.verbinden() as k:
            k.execute("DELETE FROM sitzung WHERE token_hash=%s", (_sha(t),))
    response.delete_cookie(COOKIE, path="/")
    return {"angemeldet": False}


@router.post("/api/anmeldung/passwort")
def passwort_aendern(w: Wechsel, request: Request, response: Response):
    if not konfig.login_an():
        raise HTTPException(409, T("login_aus"))
    s = sitzung_lesen(request.cookies.get(COOKIE))
    if not s:
        raise HTTPException(401, T("anmeldung_noetig"))
    if len(w.neu) < PW_MIN:
        raise HTTPException(422, T("pw_zu_kurz", n=PW_MIN))
    if w.neu == w.alt or w.neu.lower() in {"admin", s[1].lower()}:
        raise HTTPException(422, T("pw_gleich"))
    ip = "ip:" + _adresse(request)
    if sperre.gesperrt(ip):
        raise HTTPException(429, T("zu_viele_versuche_kurz"))
    with db.verbinden() as k, k.transaction():
        h = k.execute("SELECT hash FROM benutzer WHERE id=%s FOR UPDATE", (s[0],)).fetchone()[0]
        try:
            _ph.verify(h, w.alt)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            sperre.fehlschlag(ip)
            raise HTTPException(403, T("pw_alt_falsch"))
        k.execute("UPDATE benutzer SET hash=%s, muss_wechseln=false, geaendert=now() WHERE id=%s", (hash_passwort(w.neu), s[0]))
        k.execute("DELETE FROM sitzung WHERE benutzer_id=%s", (s[0],))   # alle alten Sitzungen enden
        token = _neue_sitzung(k, s[0])
    _cookie_setzen(response, request, token)
    return {"angemeldet": True, "benutzer": s[1], "muss_wechseln": False}


_DUMMY = _ph.hash(secrets.token_urlsafe(16))


# ---------- Schutz aller /api-Wege (reine ASGI-Schicht, damit der Live-Strom unverändert streamt) ----------
async def _antwort(send, status: int, text: str, extra: list | None = None):
    body = json.dumps({"detail": text}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())] + (extra or [])})
    await send({"type": "http.response.body", "body": body})


class Schutz:
    """1) Eigener Eingangs-Port (METR_INGEST_PORT_INTERNAL): dort nur /eingang/*.
    2) METR_LOGIN=on: /api/* nur mit gültiger Sitzung; vor dem Passwortwechsel nur die Anmeldung.
       Schreibende Anfragen mit fremdem Origin werden abgewiesen (zusätzlich zu SameSite=Strict)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        pfad, methode = scope.get("path", ""), scope.get("method", "GET")
        ep = konfig.eingang_port()
        server = scope.get("server") or (None, None)
        if ep and server[1] == ep and not pfad.startswith("/eingang/"):
            return await _antwort(send, 404, T("nur_eingang"))
        if not pfad.startswith("/api/"):
            return await self.app(scope, receive, send)
        ib = ingress_benutzer(scope)
        if ib is not None:   # Ingress: HA hat angemeldet; Herkunft gegen den Host prüfen, unter dem HA aufgerufen wurde
            if methode not in ("GET", "HEAD", "OPTIONS"):
                kopf = dict(scope.get("headers") or [])
                origin = kopf.get(b"origin", b"").decode("latin-1")
                host = (kopf.get(b"x-forwarded-host") or kopf.get(b"host", b"")).decode("latin-1")
                if origin and origin.split("://", 1)[-1] != host:
                    return await _antwort(send, 403, T("fremde_herkunft"))
            scope.setdefault("state", {})["benutzer"] = ib
            return await self.app(scope, receive, send)
        if not konfig.login_an():
            return await self.app(scope, receive, send)
        if methode not in ("GET", "HEAD", "OPTIONS"):
            kopf = dict(scope.get("headers") or [])
            origin, host = kopf.get(b"origin", b"").decode("latin-1"), kopf.get(b"host", b"").decode("latin-1")
            if origin and origin.split("://", 1)[-1] != host:
                return await _antwort(send, 403, T("fremde_herkunft"))
        if (methode, pfad) in OFFEN:
            return await self.app(scope, receive, send)
        s = await anyio.to_thread.run_sync(sitzung_lesen, _cookie_lesen(scope.get("headers") or []))
        if not s:
            return await _antwort(send, 401, T("anmeldung_noetig"))
        if s[2] and (methode, pfad) not in VOR_WECHSEL:
            return await _antwort(send, 403, T("pw_erst_aendern"))
        scope.setdefault("state", {})["benutzer"] = s[1]
        return await self.app(scope, receive, send)
