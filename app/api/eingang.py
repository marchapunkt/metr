"""HTTP-Eingang: Werte direkt per HTTP senden (z. B. Loxone Miniserver, virtueller Ausgang), ohne MQTT-Gateway.

Eine Quelle ist ein Eintrag in `broker` mit typ='http'. Gesendete Namen werden wie Topics behandelt: sie erscheinen im
Baum der Quelle (Tabelle eingang_name), aufgezeichnet wird nur, was eine Auswahl erfasst (Kandidat) - oder sofort,
wenn die Quelle "direkt" erlaubt. Reihen, Kennzahlen, Diagramme und MCP bleiben unverändert.

Loxone-Befehle (Beispiel):  GET  /eingang/<schluessel>/heizung/vorlauf?wert=<v>
                            POST /eingang/<schluessel>/heizung/vorlauf   Body: <v>
Sicherheit: Schlüssel je Quelle (nur SHA-256 gespeichert), erlaubte Absender-Adressen, Rate-Limit je Quelle,
nur Zahlen und Zustände, Längengrenzen. Der Schlüssel steht in der URL und wird im Zugriffslog maskiert.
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

from .. import db, konfig, metadaten
from ..collector import wert as w
from ..texte import t as T
from ..zeit import berlin

router = APIRouter()
log = logging.getLogger("mqtt-statistik.eingang")

NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,64}(/[A-Za-z0-9_.\-]{1,64}){0,7}$")   # keine MQTT-Platzhalter + # $
NAME_MAX, WERT_MAX, NAMEN_JE_QUELLE = 200, 64, 1000
SCHLUESSEL = re.compile(r"^[A-Za-z0-9_\-]{20,100}$")
_ZAHL_EINHEIT = re.compile(r"^([+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)(?:[eE][+-]?\d+)?)\s*([^\d\s+\-.,][^\x00-\x1f\d]{0,9})$")
# Vorbelegung der erlaubten Absender (METR_INGEST_DEFAULT_IPS), Proxies (METR_INGEST_PROXIES: nur von dort zählt
# X-Forwarded-For) und die Adresse in der Beispiel-URL (METR_INGEST_URL) kommen aus der Umgebung (app/konfig.py).


# ---------- Zugriffslog: Schlüssel nie im Klartext ----------
_MASKE = re.compile(r"(?<![A-Za-z0-9_.\-])(/eingang/)[^/?#\s\"]+")   # nur Pfade, die mit /eingang/ beginnen


def maskieren(text: str) -> str:
    return _MASKE.sub(r"\1***", text)


class _LogMaske(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = maskieren(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(maskieren(a) if isinstance(a, str) else a for a in record.args)
        return True


for _n in ("uvicorn.access", "uvicorn.error", "uvicorn", "fastapi"):
    logging.getLogger(_n).addFilter(_LogMaske())


# ---------- Hilfen ----------
def hash_von(schluessel: str) -> str:
    return hashlib.sha256(schluessel.encode()).hexdigest()


def neuer_schluessel() -> str:
    return secrets.token_urlsafe(24)          # 32 Zeichen, 192 Bit


def beispiel(schluessel: str | None) -> dict:
    s = schluessel or "<schluessel>"
    adresse = konfig.eingang_adresse()
    return {"adresse": adresse, "befehl_get": f"/eingang/{s}/<name>?wert=<v>",
            "befehl_post": f"/eingang/{s}/<name>", "body_post": "<v>",
            "url": f"{adresse}/eingang/{s}/<name>?wert=<v>"}


def wert_lesen(text: str):
    """Loxone-tolerant: '21.5', '21,5', '21.5°', '1500 W', 'on'/'aus'. -> (typ, wert, einheit_hinweis) oder None."""
    t = (text or "").strip()
    if not t or len(t) > WERT_MAX:
        return None
    s = w.skalar(t)
    if s:
        return s[0], s[1], ""
    m = _ZAHL_EINHEIT.match(t)
    if not m:
        return None
    try:
        v = float(m.group(1).replace(",", "."))
    except ValueError:
        return None
    if not math.isfinite(v):
        return None
    e = m.group(2).strip()
    return "zahl", v, ("°C" if e == "°" else e)


def _netze(liste: list[str]) -> list:
    out = []
    for x in liste:
        try:
            out.append(ipaddress.ip_network(x.strip(), strict=False))
        except ValueError:
            pass
    return out


def absender(request: Request) -> str:
    """Absender-Adresse. Nur hinter einem bekannten Proxy zählt der rechte Eintrag von X-Forwarded-For."""
    peer = request.client.host if request.client else ""
    proxies = konfig.eingang_proxies()
    if peer in proxies or ip_erlaubt(peer, list(proxies)):   # Einzeladressen oder Netze (Docker-Gateway)
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            return xff.split(",")[-1].strip()
    return peer


def ip_erlaubt(ip: str, liste: list[str]) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(a in n for n in _netze(liste))      # leere Liste: niemand


class _Eimer:
    """Rate-Limit je Quelle (Token-Eimer): pro_minute Anfragen, Stoß bis pro_minute."""

    def __init__(self):
        self.lock = threading.Lock()
        self.stand: dict[int, tuple[float, float]] = {}

    def nehmen(self, bid: int, pro_minute: int) -> bool:
        jetzt = time.monotonic()
        with self.lock:
            t, s = self.stand.get(bid, (float(pro_minute), jetzt))
            t = min(float(pro_minute), t + (jetzt - s) * pro_minute / 60.0)
            if t < 1.0:
                self.stand[bid] = (t, jetzt)
                return False
            self.stand[bid] = (t - 1.0, jetzt)
            return True


eimer = _Eimer()
_protokoll: dict[int, deque] = {}
_prot_lock = threading.Lock()
# Zähler-Plausibilität wie im Collector (wert.zaehler_schritt): zurückgehaltene Werte je Reihe im Speicher dieses
# Prozesses; verworfene Ausreißer zählen in /api/status unter "verworfen" mit.
_zaehler_verdacht: dict[int, tuple] = {}
_zaehler_lock = threading.Lock()
verworfen = 0


def _merke(bid: int, name: str, wert: str, ergebnis: str):
    with _prot_lock:
        _protokoll.setdefault(bid, deque(maxlen=50)).appendleft(
            {"zeit": berlin(datetime.now(timezone.utc)), "name": name[:NAME_MAX], "wert": wert[:WERT_MAX], "ergebnis": ergebnis})


# ---------- Status und Baum (für /api/broker, /api/live, Topic-Baum) ----------
def status_http(k) -> dict:
    rows = k.execute("SELECT b.id, b.aktiv, (SELECT max(zeit) FROM eingang_name e WHERE e.broker_id=b.id), "
                     "(SELECT count(*) FROM eingang_name e WHERE e.broker_id=b.id) FROM broker b WHERE b.typ='http'").fetchall()
    return {str(i): {"status": "bereit" if a else "inaktiv", "seit": None, "hinweis": "",
                     "letzte_nachricht": berlin(z), "topics": n} for i, a, z, n in rows}


def baum(k, bid: int, praefix: str = "") -> list[dict]:
    rows = k.execute("SELECT name, letzter, typ, zeit, anzahl FROM eingang_name WHERE broker_id=%s AND starts_with(name, %s) "
                     "ORDER BY name", (bid, praefix)).fetchall()
    return [{"topic": n, "wert": l, "zeit": berlin(z), "typ": t, "felder": None, "anzahl": a} for n, l, t, z, a in rows]


# ---------- Verwaltung der Quellen ----------
def _ips_pruefen(v: list[str]) -> list[str]:
    v = [x.strip() for x in v if x.strip()]
    if len(v) > 20:
        raise ValueError(T("ips_max"))
    for x in v:
        try:
            ipaddress.ip_network(x, strict=False)
        except ValueError:
            raise ValueError(T("ip_ungueltig", x=x[:50]))
    return v


class QuelleNeu(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    erlaubte_ips: list[str] = Field(default_factory=konfig.eingang_standard_ips)
    direkt: bool = False
    rate_pro_minute: int = Field(default=600, ge=1, le=6000)

    @field_validator("erlaubte_ips")
    @classmethod
    def _ips(cls, v):
        return _ips_pruefen(v)


class QuelleAen(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    erlaubte_ips: list[str] | None = None
    direkt: bool | None = None
    rate_pro_minute: int | None = Field(default=None, ge=1, le=6000)
    aktiv: bool | None = None

    @field_validator("erlaubte_ips")
    @classmethod
    def _ips(cls, v):
        return None if v is None else _ips_pruefen(v)


def _quelle_holen(k, qid: int):
    if not k.execute("SELECT 1 FROM broker WHERE id=%s AND typ='http'", (qid,)).fetchone():
        raise HTTPException(404, T("quelle_fehlt"))


@router.post("/api/eingang/quellen", status_code=201)
def quelle_neu(q: QuelleNeu):
    from .main import broker_holen
    s = neuer_schluessel()
    with db.verbinden() as k:
        qid = k.execute("INSERT INTO broker (name, host, port, typ, schluessel_hash, schluessel_erneuert, erlaubte_ips, direkt, "
                        "rate_pro_minute) VALUES (%s,'',0,'http',%s,now(),%s,%s,%s) RETURNING id",
                        (q.name, hash_von(s), q.erlaubte_ips, q.direkt, q.rate_pro_minute)).fetchone()[0]
        db.ereignis(k, "quelle_angelegt", q.name, qid)
    with _prot_lock:
        _protokoll.pop(qid, None)        # Id kann nach Löschen wiederkehren
    # Der Schlüssel steht nur in dieser Antwort; gespeichert ist nur sein Hash.
    return {**broker_holen(qid), "schluessel": s, "beispiel": beispiel(s)}


@router.patch("/api/eingang/quellen/{qid}")
def quelle_aendern(qid: int, q: QuelleAen):
    from .main import broker_holen
    teile, wert = [], []
    for f in ("name", "erlaubte_ips", "direkt", "rate_pro_minute", "aktiv"):
        v = getattr(q, f)
        if v is not None:
            teile.append(f"{f}=%s")
            wert.append(v)
    with db.verbinden() as k:
        _quelle_holen(k, qid)
        if teile:
            k.execute(f"UPDATE broker SET {', '.join(teile)}, geaendert=now() WHERE id=%s", (*wert, qid))
            db.ereignis(k, "quelle_geaendert", "", qid)
    return broker_holen(qid)


@router.post("/api/eingang/quellen/{qid}/schluessel")
def schluessel_erneuern(qid: int):
    """Neuer Schlüssel; der alte gilt sofort nicht mehr. Der neue steht nur in dieser Antwort."""
    s = neuer_schluessel()
    with db.verbinden() as k:
        _quelle_holen(k, qid)
        k.execute("UPDATE broker SET schluessel_hash=%s, schluessel_erneuert=now(), geaendert=now() WHERE id=%s", (hash_von(s), qid))
        db.ereignis(k, "schluessel_erneuert", "", qid)
    return {"id": qid, "schluessel": s, "beispiel": beispiel(s)}


@router.get("/api/eingang/quellen/{qid}/protokoll")
def protokoll(qid: int):
    """Letzte Eingänge (höchstens 50, seit dem letzten Start der App), neueste zuerst."""
    with db.verbinden() as k:
        _quelle_holen(k, qid)
    with _prot_lock:
        return list(_protokoll.get(qid, ()))


# ---------- Eingang ----------
def _vorbelegen(k, rid: int, name: str, einheit: str, beschreibung: str, hinweis: str):
    """Leere Metadaten füllen: Abfrage-Parameter vor Einheit im Wert vor Ableitung aus dem Namen (app/metadaten.py).
    Felder, die der Nutzer je geändert hat (meta_manuell), bleiben unberührt."""
    row = k.execute("SELECT einheit, beschreibung, meta_auto, meta_manuell, meta_quelle FROM reihe WHERE id=%s", (rid,)).fetchone()
    if not row:
        return
    akt_e, akt_b, auto, manuell, quelle = row
    neu, aus_eingang = {}, False
    if not akt_e and "einheit" not in manuell:
        e = einheit or hinweis or metadaten.einheit_ableiten(name, "")
        if e:
            neu["einheit"] = e
            aus_eingang = bool(einheit or hinweis)
    if not akt_b and "beschreibung" not in manuell:
        neu["beschreibung"] = beschreibung or metadaten.beschreibung_ableiten(name, "")
        aus_eingang = aus_eingang or bool(beschreibung)
    if neu:
        k.execute(f"UPDATE reihe SET {', '.join(f + '=%s' for f in neu)}, meta_auto=%s, meta_quelle=%s WHERE id=%s",
                  (*neu.values(), sorted(set(auto) | set(neu)), "eingang" if aus_eingang else (quelle or "ableitung"), rid))


def _speichern(k, bid: int, direkt: bool, name: str, typ: str, wert: float, roh: str,
               einheit: str, beschreibung: str, hinweis: str) -> str:
    with k.transaction():
        neu_name = k.execute("SELECT 1 FROM eingang_name WHERE broker_id=%s AND name=%s", (bid, name)).fetchone() is None
        if neu_name and k.execute("SELECT count(*) FROM eingang_name WHERE broker_id=%s", (bid,)).fetchone()[0] >= NAMEN_JE_QUELLE:
            raise HTTPException(422, T("namen_zu_viele", n=NAMEN_JE_QUELLE))
        k.execute("INSERT INTO eingang_name (broker_id, name, letzter, typ, zeit, anzahl) VALUES (%s,%s,%s,%s,now(),1) "
                  "ON CONFLICT (broker_id, name) DO UPDATE SET letzter=EXCLUDED.letzter, typ=EXCLUDED.typ, zeit=now(), "
                  "anzahl=eingang_name.anzahl+1", (bid, name, roh[:WERT_MAX], typ))
        treffer = [a for a in k.execute("SELECT id, muster, aktiv, art FROM auswahl WHERE broker_id=%s AND feld='' ORDER BY id",
                                        (bid,)).fetchall() if w.passt(a[1], name)]
        if not treffer and direkt:
            k.execute("INSERT INTO auswahl (broker_id, muster, feld) VALUES (%s,%s,'') ON CONFLICT DO NOTHING", (bid, name))
            treffer = k.execute("SELECT id, muster, aktiv, art FROM auswahl WHERE broker_id=%s AND muster=%s AND feld=''",
                                (bid, name)).fetchall()
        aktiv = [a for a in treffer if a[2]]
        if not aktiv:
            return "pausiert" if treffer else "kandidat"
        einzel = [a for a in aktiv if not w.ist_muster(a[1])] or aktiv
        a = einzel[0]
        rid, rtyp, art, max_sprung = k.execute(
            "INSERT INTO reihe (broker_id, auswahl_id, topic, feld, typ, art, name) VALUES (%s,%s,%s,'',%s,%s,%s) "
            "ON CONFLICT (broker_id, topic, feld) DO UPDATE SET auswahl_id = COALESCE(reihe.auswahl_id, EXCLUDED.auswahl_id) "
            "RETURNING id, typ, art, max_sprung", (bid, a[0], name, typ, a[3], name)).fetchone()
        if rtyp == "auto":
            k.execute("UPDATE reihe SET typ=%s WHERE id=%s AND typ='auto'", (typ, rid))
        if art == "zaehler":
            global verworfen
            vor = k.execute("SELECT wert FROM messwert WHERE reihe_id=%s ORDER BY zeit DESC LIMIT 1", (rid,)).fetchone()
            with _zaehler_lock:
                z = {"vor": vor[0] if vor else None, "verdacht": _zaehler_verdacht.pop(rid, None)}
                schreiben, n = w.zaehler_schritt(z, datetime.now(timezone.utc), wert, max_sprung)
                verworfen += n
                if z["verdacht"] is not None:
                    _zaehler_verdacht[rid] = z["verdacht"]
            for zeit, wt, delta in schreiben:
                k.execute("INSERT INTO messwert (reihe_id, zeit, wert, delta) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                          (rid, zeit, wt, delta))
        else:
            k.execute("INSERT INTO messwert (reihe_id, zeit, wert, delta) VALUES (%s, now(), %s, NULL) ON CONFLICT DO NOTHING",
                      (rid, wert))
        _vorbelegen(k, rid, name, einheit, beschreibung, hinweis)
    return "aufgezeichnet"


def _eingang(request: Request, schluessel: str, name: str, roh: str | None) -> PlainTextResponse:
    if not SCHLUESSEL.match(schluessel or ""):
        raise HTTPException(401, T("schluessel_fehlt"))
    with db.verbinden() as k:
        q = k.execute("SELECT id, aktiv, erlaubte_ips, direkt, rate_pro_minute FROM broker WHERE typ='http' AND schluessel_hash=%s",
                      (hash_von(schluessel),)).fetchone()
        if not q:
            raise HTTPException(401, T("schluessel_unbekannt"))
        bid, aktiv, ips, direkt, rate = q
        ip = absender(request)
        if not ip_erlaubt(ip, ips):
            _merke(bid, name, "", f"abgelehnt: Absender {ip[:45]} nicht erlaubt")
            raise HTTPException(403, T("absender_nicht_erlaubt"))
        if not aktiv:
            raise HTTPException(403, T("quelle_aus"))
        if not eimer.nehmen(bid, rate):
            raise HTTPException(429, T("zu_viele_anfragen"))
        if len(name) > NAME_MAX or not NAME.match(name):
            _merke(bid, name, "", "abgelehnt: Name ungültig")
            raise HTTPException(422, T("name_ungueltig"))
        roh = (roh or "").strip()
        erg = wert_lesen(roh)
        if erg is None:
            _merke(bid, name, roh, "abgelehnt: keine Zahl und kein Zustand")
            raise HTTPException(422, T("wert_ungueltig"))
        typ, wert, hinweis = erg
        p = request.query_params
        einheit, beschreibung = p.get("einheit", "")[:40].strip(), p.get("beschreibung", "")[:2000].strip()
        ergebnis = _speichern(k, bid, direkt, name, typ, wert, roh, einheit, beschreibung, hinweis)
    _merke(bid, name, roh, ergebnis)
    return PlainTextResponse("OK " + ergebnis, status_code=200 if ergebnis == "aufgezeichnet" else 202)


@router.get("/eingang/{schluessel}/{name:path}")
def eingang_get(request: Request, schluessel: str, name: str, wert: str | None = None):
    return _eingang(request, schluessel, name, wert)


@router.post("/eingang/{schluessel}/{name:path}")
async def eingang_post(request: Request, schluessel: str, name: str):
    """Body ist der Wert als Text ('<v>'). Loxone sendet je nach Version text/xml; der Content-Type wird ignoriert.
    Auch 'wert=<v>' (Formular) und ?wert= in der URL werden angenommen."""
    roh = (await request.body())[:WERT_MAX * 4].decode("utf-8", "replace").strip()
    if roh.startswith("wert="):
        roh = roh[5:]
    if not roh:
        roh = request.query_params.get("wert", "")
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_eingang, request, schluessel, name, roh)
