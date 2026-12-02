"""Home Assistant als Quelle: anlegen, ändern, Verbindung prüfen (typ 'ha' in broker).

- Adresse (http(s)://host[:port]) steht in broker.host, das langlebige Zugangstoken verschlüsselt in broker.passwort_enc
  (Fernet, wie das Broker-Passwort). Keine Antwort enthält das Token, nur token_gesetzt.
- Ändert sich die Adresse ohne neues Token, wird das gespeicherte Token verworfen (sonst ließe es sich an einen fremden
  Host umleiten), wie beim Broker-Passwort.
- Im Add-on (METR_HA_SUPERVISOR=on) legt die App beim Start eine Quelle mit der Supervisor-Adresse an; ihr Token kommt aus
  der Umgebung (SUPERVISOR_TOKEN) und wird nie gespeichert. Adresse und Token dieser Quelle sind nicht änderbar.
Lesen der Quellen: GET /api/broker (Felder url, token_gesetzt, zustaende, supervisor).
"""
import json
import re

import psycopg
from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from .. import db, geheim, konfig
from ..collector.ha import SUPERVISOR_URL, ZUSTAENDE, ist_supervisor, ws_url
from ..texte import t as T

router = APIRouter()
URL = re.compile(r"^https?://[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?(:\d{1,5})?(/[A-Za-z0-9._~\-/]*)?$")
ZUSTAND = re.compile(r"^[a-z0-9_ .\-]{1,40}$")


def url_pruefen(u: str) -> str:
    u = (u or "").strip().rstrip("/")
    m = URL.match(u)
    port = m.group(2) if m else None
    if not m or (port and not 0 < int(port[1:]) < 65536):
        raise HTTPException(422, T("ha_url_ungueltig"))
    return u


def _port(u: str) -> int:
    m = re.match(r"^https?://[^/:]+:(\d+)", u)
    return int(m.group(1)) if m else (443 if u.startswith("https://") else 8123 if not ist_supervisor(u) else 80)


def zustaende_pruefen(z: dict[str, int] | None) -> dict | None:
    if z is None:
        return None
    if len(z) > 50:
        raise HTTPException(422, T("ha_zustaende_ungueltig"))
    aus = {}
    for k, v in z.items():
        k = str(k).strip().lower()
        if not ZUSTAND.match(k) or v not in (0, 1):
            raise HTTPException(422, T("ha_zustaende_ungueltig"))
        aus[k] = int(v)
    return aus


class QuelleNeu(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=8, max_length=300)
    token: str = Field(min_length=20, max_length=1000)
    zustaende: dict[str, int] | None = None
    aktiv: bool = True

    @field_validator("token")
    @classmethod
    def _token(cls, v):
        v = v.strip()
        if any(c.isspace() for c in v):
            raise ValueError("Token ohne Leerzeichen")
        return v


class QuelleAen(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    url: str | None = Field(default=None, max_length=300)
    token: str | None = Field(default=None, max_length=1000)    # None: unverändert
    zustaende: dict[str, int] | None = None                     # {} = Standard
    aktiv: bool | None = None


class Pruefen(BaseModel):
    url: str | None = Field(default=None, max_length=300)
    token: str | None = Field(default=None, max_length=1000)
    quelle_id: int | None = None          # gespeichertes Token dieser Quelle nehmen


def _verschluesseln(t: str) -> bytes:
    try:
        return geheim.verschluesseln(t)
    except geheim.SchluesselFehlt:
        raise HTTPException(503, T("ha_schluessel_fehlt"))


def standard_zustaende() -> dict:
    return dict(ZUSTAENDE)


@router.get("/api/ha/standard")
def standard():
    """Standard-Abbildung der Zustände (für die Oberfläche)."""
    return {"zustaende": standard_zustaende(), "supervisor": konfig.ha_supervisor()}


@router.post("/api/ha/quellen", status_code=201)
def quelle_neu(q: QuelleNeu):
    url = url_pruefen(q.url)
    if ist_supervisor(url):
        raise HTTPException(422, T("ha_supervisor_fest"))
    z = zustaende_pruefen(q.zustaende)
    enc = _verschluesseln(q.token)
    with db.verbinden() as k:
        bid = k.execute("INSERT INTO broker (name, host, port, passwort_enc, aktiv, typ, ha_zustaende) "
                        "VALUES (%s,%s,%s,%s,%s,'ha',%s) RETURNING id",
                        (q.name, url, _port(url), enc, q.aktiv, Jsonb(z) if z else None)).fetchone()[0]
        db.ereignis(k, "broker_angelegt", q.name, bid)
    from .main import broker_holen
    return broker_holen(bid)


@router.patch("/api/ha/quellen/{qid}")
def quelle_aendern(qid: int, q: QuelleAen):
    teile, werte = [], []
    with db.verbinden() as k, k.transaction():
        alt = k.execute("SELECT host, passwort_enc, typ FROM broker WHERE id=%s FOR UPDATE", (qid,)).fetchone()
        if not alt or alt[2] != "ha":
            raise HTTPException(404, T("ha_nicht_gefunden"))
        fest = ist_supervisor(alt[0])
        verworfen = False
        if q.name is not None:
            teile.append("name=%s")
            werte.append(q.name)
        if q.aktiv is not None:
            teile.append("aktiv=%s")
            werte.append(q.aktiv)
        if q.zustaende is not None:
            z = zustaende_pruefen(q.zustaende)
            teile.append("ha_zustaende=%s")
            werte.append(Jsonb(z) if z else None)
        if q.url is not None or q.token is not None:
            if fest:
                raise HTTPException(422, T("ha_supervisor_fest"))
        if q.token is not None:
            t = q.token.strip()
            if t and (len(t) < 20 or any(c.isspace() for c in t)):
                raise HTTPException(422, T("ha_token_ungueltig"))
            teile.append("passwort_enc=%s")
            werte.append(_verschluesseln(t) if t else None)
        if q.url is not None:
            url = url_pruefen(q.url)
            if ist_supervisor(url):
                raise HTTPException(422, T("ha_supervisor_fest"))
            if url != alt[0]:
                teile += ["host=%s", "port=%s"]
                werte += [url, _port(url)]
                if q.token is None and alt[1] is not None:   # neues Ziel ohne neues Token: Token verwerfen
                    teile.append("passwort_enc=NULL")
                    verworfen = True
        if teile:
            name = k.execute(f"UPDATE broker SET {', '.join(teile)}, geaendert=now() WHERE id=%s RETURNING name",
                             (*werte, qid)).fetchone()[0]
            db.ereignis(k, "broker_geaendert", name, qid)
    from .main import broker_holen
    return {**broker_holen(qid), "token_verworfen": verworfen}


@router.post("/api/ha/pruefen")
def pruefen(p: Pruefen):
    """Einmalige Probe: Anmeldung an der WebSocket-API. Antwort: ok, version, anzahl Entitäten oder fehler.
    Das Token erscheint nie in der Antwort."""
    from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI
    from websockets.sync.client import connect
    from ..collector.ha import MAX_NACHRICHT, token_fuer
    token, url = (p.token or "").strip(), p.url
    if p.quelle_id is not None:
        with db.verbinden() as k:
            row = k.execute("SELECT host, passwort_enc, typ FROM broker WHERE id=%s", (p.quelle_id,)).fetchone()
        if not row or row[2] != "ha":
            raise HTTPException(404, T("ha_nicht_gefunden"))
        url = url or row[0]
        if not token:
            if url.rstrip("/") != row[0].rstrip("/"):
                raise HTTPException(422, T("ha_token_noetig"))   # gespeichertes Token nie an eine andere Adresse
            try:
                token = token_fuer({"host": row[0], "passwort_enc": row[1]}) or ""
            except geheim.SchluesselFehlt:
                raise HTTPException(503, T("ha_schluessel_fehlt"))
    url = url_pruefen(url or "") if not ist_supervisor(url or "") else SUPERVISOR_URL
    if not token:
        raise HTTPException(422, T("ha_token_noetig"))
    try:
        with connect(ws_url(url), open_timeout=8, close_timeout=2, max_size=MAX_NACHRICHT, ping_interval=None) as ws:
            if json.loads(ws.recv(timeout=8)).get("type") != "auth_required":
                return {"ok": False, "fehler": T("ha_keine_api")}
            ws.send(json.dumps({"type": "auth", "access_token": token}))
            m = json.loads(ws.recv(timeout=8))
            if m.get("type") != "auth_ok":
                return {"ok": False, "fehler": T("ha_token_falsch")}
            ws.send(json.dumps({"id": 1, "type": "get_states"}))
            r = json.loads(ws.recv(timeout=15))
            n = len(r.get("result") or []) if r.get("success") else None
            return {"ok": True, "version": str(m.get("ha_version", "")), "entitaeten": n}
    except (OSError, ConnectionClosed, InvalidHandshake, InvalidURI, TimeoutError, ValueError) as e:
        return {"ok": False, "fehler": T("ha_nicht_erreichbar", art=type(e).__name__)}


def supervisor_quelle_sichern(k: psycopg.Connection) -> int | None:
    """Add-on: genau eine Quelle mit der Supervisor-Adresse (Token aus SUPERVISOR_TOKEN). Idempotent."""
    if not konfig.ha_supervisor():
        return None
    row = k.execute("SELECT id FROM broker WHERE typ='ha' AND host=%s ORDER BY id LIMIT 1", (SUPERVISOR_URL,)).fetchone()
    if row:
        return row[0]
    bid = k.execute("INSERT INTO broker (name, host, port, typ, aktiv) VALUES (%s,%s,80,'ha',true) RETURNING id",
                    (T("ha_name_standard"), SUPERVISOR_URL)).fetchone()[0]
    db.ereignis(k, "broker_angelegt", T("ha_name_standard"), bid)
    return bid
