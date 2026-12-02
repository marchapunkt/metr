"""Grund-API: Broker, Status, Topic-Baum (aus dem RAM des Collectors), Auswahl, Reihen."""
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

from .. import anmeldung, db, farben, geheim, konfig, mcp_server
from . import eingang, homeassistant, system, zusatz
from ..texte import PRODUKT, Sprache, t as T, t_installation
from ..collector import wert as w
from ..zeit import berlin

_log = logging.getLogger("app")
_db_problem: tuple[str, dict] | None = None   # last failed database start check (shown in /api/status)


def _db_setup() -> bool:
    """Check the database server, then apply the schema and roles. On a problem: clear message in the log and in
    /api/status instead of a crash loop; the caller retries."""
    global _db_problem
    problem = db.check()
    if problem is None:
        try:
            db.anwenden(os.environ.get("METR_READER_PASSWORD"))
            with db.verbinden() as k:
                anmeldung.einrichten(k)
                homeassistant.supervisor_quelle_sichern(k)   # nur im Add-on (METR_HA_SUPERVISOR=on)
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
async def _lebenszyklus(a):
    a.state.db_retry_stop = threading.Event()   # ends the retry when the app stops
    if os.environ.get("METR_APPLY_SCHEMA", "1") == "1":
        try:
            db.warten(20)   # bundled database: may still be starting
        except psycopg.OperationalError:
            pass
        if not _db_setup():
            threading.Thread(target=_db_retry, args=(a.state.db_retry_stop,), daemon=True).start()
    a.state.mcp = mcp_server.http_app()
    try:
        async with a.state.mcp.router.lifespan_context(a.state.mcp):  # startet den MCP-Sitzungsverwalter
            yield
    finally:
        a.state.db_retry_stop.set()


app = FastAPI(title=PRODUKT, docs_url=None, redoc_url=None, lifespan=_lebenszyklus)


class _McpWeiter:
    """MCP unter /mcp. METR_MCP_NO_TOKEN=on: offen (Schutz ist die Netzgrenze, Host-Prüfung an). Sonst nur, wenn in den
    Einstellungen eingeschaltet, und nur mit dem Zugangsschlüssel als Bearer-Token."""
    async def __call__(self, scope, receive, send):
        from starlette.responses import JSONResponse, PlainTextResponse
        mcp = getattr(app.state, "mcp", None)
        if not konfig.mcp_erlaubt():   # per Umgebung ganz abgeschaltet (z. B. Option im Home-Assistant-Add-on)
            await JSONResponse({"detail": T("mcp_gesperrt")}, status_code=404)(scope, receive, send)
            return
        if mcp is None:  # App ohne Lifespan gestartet
            await PlainTextResponse(T("mcp_nicht_bereit"), status_code=503)(scope, receive, send)
            return
        if not konfig.mcp_ohne_token():
            kopf = dict(scope.get("headers") or []).get(b"authorization", b"").decode("latin-1")
            token = kopf[7:].strip() if kopf[:7].lower() == "bearer " else ""
            import anyio.to_thread
            if not await anyio.to_thread.run_sync(system.mcp_token_pruefen, token):
                await JSONResponse({"detail": T("mcp_zu")}, status_code=401,
                                   headers={"WWW-Authenticate": f'Bearer realm="{PRODUKT}"'})(scope, receive, send)
                return
        await mcp(scope, receive, send)


app.router.routes.append(Route("/mcp", _McpWeiter()))  # genau der Pfad /mcp, kein Catch-all
HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?$")
FELD = re.compile(r"^[A-Za-z0-9_.\-]{0,200}$")


def collector(pfad: str):
    url = os.environ.get("METR_COLLECTOR_URL", "http://mqtt-statistik-collector:8096")
    try:
        r = httpx.get(url + pfad, timeout=3)
        return r.status_code, r.json()
    except (httpx.HTTPError, ValueError):
        return 503, None


def conn():
    return db.verbinden()


# ---------- Broker ----------
class BrokerNeu(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    host: str
    port: int = Field(default=1883, ge=1, le=65535)
    benutzer: str = Field(default="", max_length=200)
    passwort: str | None = Field(default=None, max_length=500)
    aktiv: bool = True


class BrokerAen(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    benutzer: str | None = Field(default=None, max_length=200)
    passwort: str | None = Field(default=None, max_length=500)  # None: unverändert, "": entfernen
    aktiv: bool | None = None


def _broker(row, status=None) -> dict:
    s = (status or {}).get(str(row[0]), {})
    typ = row[8] if len(row) > 8 else "mqtt"
    d = {"id": row[0], "name": row[1], "host": row[2], "port": row[3], "benutzer": row[4],
         "passwort_gesetzt": row[5] is not None, "aktiv": row[6], "erstellt": berlin(row[7]),
         "status": s.get("status", "getrennt" if row[6] else "inaktiv"), "hinweis": s.get("hinweis", ""),
         "status_seit": s.get("seit"), "letzte_nachricht": s.get("letzte_nachricht"),
         "topics": s.get("topics", 0), "typ": typ}
    if typ == "ha":     # Home Assistant: nie das Token, nur ob eines gesetzt ist (Supervisor: aus der Umgebung)
        from ..collector.ha import ist_supervisor, zustaende_lesen
        sup = ist_supervisor(row[2])
        d.update({"url": row[2], "token_gesetzt": row[5] is not None or (sup and bool(os.environ.get("SUPERVISOR_TOKEN"))),
                  "supervisor": sup, "zustaende": {k: int(v) for k, v in zustaende_lesen(row[14]).items()},
                  "zustaende_eigen": bool(row[14])})
    if typ == "http":   # HTTP-Eingang: nie den Schlüssel, nur ob einer gesetzt ist
        d.update({"erlaubte_ips": list(row[9] or []), "direkt": row[10], "rate_pro_minute": row[11],
                  "schluessel_gesetzt": bool(row[12]), "schluessel_erneuert": berlin(row[13]),
                  "beispiel": eingang.beispiel(None)})
    return d


BROKER_SQL = ("SELECT id, name, host, port, benutzer, passwort_enc, aktiv, erstellt, typ, erlaubte_ips, direkt, rate_pro_minute, "
              "schluessel_hash IS NOT NULL, schluessel_erneuert, ha_zustaende FROM broker")


def _alle_status(c) -> dict:
    """Status aus dem Collector (MQTT) und aus der Datenbank (HTTP-Eingang)."""
    out = dict((c or {}).get("brokers", {}))
    try:
        with conn() as k:
            out.update(eingang.status_http(k))
    except psycopg.Error:
        pass
    return out


def _pruefe_host(h: str):
    if not HOST.match(h):
        raise HTTPException(422, T("host_ungueltig"))


def _verschluesseln(pw: str) -> bytes:
    try:
        return geheim.verschluesseln(pw)
    except geheim.SchluesselFehlt:
        raise HTTPException(503, T("schluesseldatei"))


@app.get("/api/status")
def status():
    code, c = collector("/status")
    try:
        with conn() as k:
            k.execute("SELECT 1")
        dbs = "ok"
    except psycopg.Error:
        dbs = "fehler"
    return {"app": "ok", "datenbank": dbs,
            "datenbank_problem": T(_db_problem[0], **_db_problem[1]) if _db_problem else None, "collector": "ok" if c else "nicht erreichbar",
            "schluessel_vorhanden": geheim.vorhanden(), "schluessel_modus_ok": geheim.modus_ok(),
            "brokers": _alle_status(c),
            # verworfen: Collector (Text, Fehler, Zähler-Ausreißer) plus Zähler-Ausreißer des HTTP-Eingangs
            "verworfen": None if c is None else (c.get("verworfen") or 0) + eingang.verworfen,
            "puffer": (c or {}).get("puffer")}


@app.get("/api/broker")
def broker_liste():
    _, c = collector("/status")
    with conn() as k:
        rows = k.execute(BROKER_SQL + " ORDER BY id").fetchall()
    st = _alle_status(c)
    return [_broker(r, st) for r in rows]


@app.post("/api/broker", status_code=201)
def broker_neu(b: BrokerNeu):
    _pruefe_host(b.host)
    enc = _verschluesseln(b.passwort) if b.passwort else None
    with conn() as k:
        row = k.execute(
            "INSERT INTO broker (name, host, port, benutzer, passwort_enc, aktiv) VALUES (%s,%s,%s,%s,%s,%s) "
            "RETURNING id, name, host, port, benutzer, passwort_enc, aktiv, erstellt",
            (b.name, b.host, b.port, b.benutzer, enc, b.aktiv)).fetchone()
        db.ereignis(k, "broker_angelegt", b.name, row[0])
    return _broker(row)


@app.get("/api/broker/{bid}")
def broker_holen(bid: int):
    _, c = collector("/status")
    with conn() as k:
        row = k.execute(BROKER_SQL + " WHERE id=%s", (bid,)).fetchone()
    if not row:
        raise HTTPException(404, T("broker_fehlt"))
    return _broker(row, _alle_status(c))


@app.patch("/api/broker/{bid}")
def broker_aendern(bid: int, b: BrokerAen):
    felder, wert = [], []
    for f in ("name", "host", "port", "benutzer", "aktiv"):
        v = getattr(b, f)
        if v is not None:
            if f == "host":
                _pruefe_host(v)
            felder.append(f"{f}=%s")
            wert.append(v)
    if not felder and b.passwort is None:
        return broker_holen(bid)
    # Lesen, Entscheiden und Schreiben in einer Transaktion: FOR UPDATE sperrt die Zeile, sonst könnte ein
    # zweiter Aufruf zwischen Prüfung und UPDATE das Passwort oder das Ziel ändern.
    with conn() as k, k.transaction():
        alt = k.execute("SELECT host, port, passwort_enc, typ FROM broker WHERE id=%s FOR UPDATE", (bid,)).fetchone()
        if not alt:
            raise HTTPException(404, T("broker_fehlt"))
        if alt[3] == "ha" and (b.host is not None or b.port is not None or b.benutzer is not None or b.passwort is not None):
            raise HTTPException(422, T("ha_ueber_eigene_api"))
        if alt[3] == "http" and (b.host is not None or b.port is not None or b.benutzer is not None or b.passwort is not None):
            raise HTTPException(422, T("http_quelle_felder"))
        verworfen = False
        if b.passwort is not None:
            felder.append("passwort_enc=%s")
            wert.append(_verschluesseln(b.passwort) if b.passwort else None)
        elif (b.host is not None and b.host != alt[0]) or (b.port is not None and b.port != alt[1]):
            # Ziel ändert sich ohne neues Passwort: gespeichertes Passwort verwerfen, sonst ließe es sich an einen
            # fremden Host umleiten. Gleiche Werte lassen es unangetastet.
            felder.append("passwort_enc=%s")
            wert.append(None)
            verworfen = alt[2] is not None
        row = k.execute(f"UPDATE broker SET {', '.join(felder)}, geaendert=now() WHERE id=%s "
                        "RETURNING id, name, host, port, benutzer, passwort_enc, aktiv, erstellt", (*wert, bid)).fetchone()
        db.ereignis(k, "broker_geaendert", row[1], bid)
    # Hinweis für die Oberfläche: das Passwort wurde wegen Zieländerung entfernt (nicht stillschweigend)
    return {**broker_holen(bid), "passwort_verworfen": verworfen}


@app.delete("/api/broker/{bid}", status_code=204)
def broker_loeschen(bid: int):
    with conn() as k:
        row = k.execute("SELECT name FROM broker WHERE id=%s", (bid,)).fetchone()
        if not row:
            raise HTTPException(404, T("broker_fehlt"))
        k.execute("DELETE FROM messwert WHERE reihe_id IN (SELECT id FROM reihe WHERE broker_id=%s)", (bid,))
        k.execute("DELETE FROM broker WHERE id=%s", (bid,))
        db.ereignis(k, "broker_geloescht", row[0], None)


@app.get("/api/broker/{bid}/baum")
def baum(bid: int, praefix: str = Query("", max_length=500)):
    with conn() as k:
        t = k.execute("SELECT typ FROM broker WHERE id=%s", (bid,)).fetchone()
        if t and t[0] == "http":   # HTTP-Eingang: gesendete Namen aus der Datenbank
            return {"topics": eingang.baum(k, bid, praefix)}
    code, d = collector(f"/baum/{bid}?" + urlencode({"praefix": praefix}))
    if d is None:
        raise HTTPException(503, T("collector_weg"))
    if code != 200:
        raise HTTPException(code, d.get("fehler", T("fehler_allg")))
    return d


# ---------- Auswahl ----------
class AuswahlNeu(BaseModel):
    broker_id: int
    muster: str = Field(min_length=1, max_length=500)
    feld: str = ""
    typ: Literal["auto", "zahl", "zustand"] = "auto"
    art: Literal["momentwert", "zaehler"] = "momentwert"


def _muster_gueltig(m: str) -> bool:
    teile = m.split("/")
    for i, t in enumerate(teile):
        if "#" in t and (t != "#" or i != len(teile) - 1):
            return False
        if "+" in t and t != "+":
            return False
    return "\x00" not in m and not m.startswith("$")


@app.get("/api/auswahl")
def auswahl_liste(broker_id: int | None = None):
    with conn() as k:
        rows = k.execute("SELECT id, broker_id, muster, feld, typ, art, aktiv, angelegt_von, zweck FROM auswahl "
                         "WHERE (%s::int IS NULL OR broker_id=%s) ORDER BY id", (broker_id, broker_id)).fetchall()
    return [dict(zip(("id", "broker_id", "muster", "feld", "typ", "art", "aktiv", "angelegt_von", "zweck"), r)) for r in rows]


@app.post("/api/auswahl", status_code=201)
def auswahl_neu(a: AuswahlNeu):
    if not _muster_gueltig(a.muster):
        raise HTTPException(422, T("muster_ungueltig"))
    if not FELD.match(a.feld):
        raise HTTPException(422, T("json_feld_ungueltig"))
    with conn() as k:
        if not k.execute("SELECT 1 FROM broker WHERE id=%s", (a.broker_id,)).fetchone():
            raise HTTPException(404, T("broker_fehlt"))
        try:
            aid = k.execute("INSERT INTO auswahl (broker_id, muster, feld, typ, art) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                            (a.broker_id, a.muster, a.feld, a.typ, a.art)).fetchone()[0]
        except psycopg.errors.UniqueViolation:
            raise HTTPException(409, T("auswahl_doppelt"))
        reihe_id = None
        if not w.ist_muster(a.muster):   # einzelnes Topic: Reihe entsteht sofort
            name = f"{a.muster} · {a.feld}" if a.feld else a.muster
            reihe_id = k.execute(
                "INSERT INTO reihe (broker_id, auswahl_id, topic, feld, typ, art, name) VALUES (%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (broker_id, topic, feld) DO UPDATE SET auswahl_id = EXCLUDED.auswahl_id "
                "RETURNING id", (a.broker_id, aid, a.muster, a.feld, a.typ, a.art, name)).fetchone()[0]
    return {"id": aid, **a.model_dump(), "aktiv": True, "reihe_id": reihe_id}


class AuswahlAen(BaseModel):
    aktiv: bool


@app.patch("/api/auswahl/{aid}")
def auswahl_aendern(aid: int, a: AuswahlAen):
    """Pausiert oder setzt die Aufzeichnung fort (gilt für alle Reihen dieser Auswahl)."""
    with conn() as k:
        if k.execute("UPDATE auswahl SET aktiv=%s WHERE id=%s RETURNING id", (a.aktiv, aid)).fetchone() is None:
            raise HTTPException(404, T("auswahl_fehlt"))
    return {"id": aid, "aktiv": a.aktiv}


@app.delete("/api/auswahl/{aid}", status_code=204)
def auswahl_loeschen(aid: int):
    """Beendet die Aufzeichnung; bereits gespeicherte Reihen und Werte bleiben."""
    with conn() as k:
        if k.execute("DELETE FROM auswahl WHERE id=%s RETURNING id", (aid,)).fetchone() is None:
            raise HTTPException(404, T("auswahl_fehlt"))


# ---------- Reihen ----------
REIHE_SQL = ("SELECT r.id, r.broker_id, r.topic, r.feld, r.typ, r.art, r.name, r.einheit, r.beschreibung, r.raum, r.tags, "
             "r.erstellt, (SELECT max(zeit) FROM messwert m WHERE m.reihe_id=r.id), r.auswahl_id, r.meta_quelle, r.meta_auto, "
             "r.angelegt_von, r.zweck, r.meta_agent, r.farbe, r.max_sprung, r.richtung, r.preis_art, r.preis_fest, r.preis_reihe, "
             "r.preis_einheit, r.meta_manuell FROM reihe r")


def _auswahl_zu(k) -> dict[int, list[tuple]]:
    """Auswahlen je Broker; eine Reihe wird von jeder erfasst, deren Muster und Feld passen (Einzel-Auswahl und Muster können zugleich gelten)."""
    out: dict[int, list[tuple]] = {}
    for a in k.execute("SELECT id, broker_id, muster, feld, aktiv FROM auswahl ORDER BY id"):
        out.setdefault(a[1], []).append(a)
    return out


def _reihe(r, auswahl: dict[int, list[tuple]]) -> dict:
    treffer = [a for a in auswahl.get(r[1], ()) if a[3] == r[3] and w.passt(a[2], r[2])]
    einzel = [a for a in treffer if not w.ist_muster(a[2])]
    erste = (einzel or treffer or [None])[0]
    return {"id": r[0], "broker_id": r[1], "topic": r[2], "feld": r[3], "typ": r[4], "art": r[5], "name": r[6],
            "einheit": r[7], "beschreibung": r[8], "raum": r[9], "tags": r[10], "erstellt": berlin(r[11]),
            "letzter_wert_zeit": berlin(r[12]),
            # meta_auto: Felder, die automatisch vorbelegt sind (Vorschlag); eine Nutzer-Änderung nimmt das Feld heraus.
            "meta_quelle": r[14], "meta_auto": r[15],
            # Kennzeichnung: nutzer oder agent/<name>, dazu der Zweck; meta_agent: von einem Agenten gesetzte Felder.
            "angelegt_von": r[16], "zweck": r[17], "meta_agent": r[18], "farbe": r[19], "max_sprung": r[20],
            # Verbrauch und Kosten (app/kosten.py): richtung bezug/erzeugung, Preis ohne, fest (Euro je Einheit) oder aus einer Preisreihe (ct oder eur je Einheit)
            "richtung": r[21], "preis_art": r[22], "preis_fest": r[23], "preis_reihe": r[24], "preis_einheit": r[25], "meta_manuell": r[26],
            # beendet: keine Auswahl erfasst die Reihe mehr, Werte bleiben; pausiert: alle erfassenden Auswahlen sind ausgeschaltet.
            # auswahl_id/auswahl_muster: die Einzel-Auswahl, sonst das erste Muster; auswahl_mehrere: noch eine weitere erfasst sie.
            "auswahl_id": erste[0] if erste else None, "auswahl_muster": erste[2] if erste else None,
            "auswahl_mehrere": len(treffer) > 1, "beendet": not treffer, "pausiert": bool(treffer) and not any(a[4] for a in treffer)}


class ReiheAen(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    einheit: str | None = Field(default=None, max_length=40)
    beschreibung: str | None = Field(default=None, max_length=2000)
    raum: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = Field(default=None, max_length=30)
    art: Literal["momentwert", "zaehler"] | None = None
    # Linienfarbe aus der Palette (Name oder Hex); "auto" setzt zurück auf die Reihenfolge im Diagramm
    farbe: str | None = Field(default=None, max_length=20)
    # Zähler: größter erlaubter Sprung je Wert (größere Sprünge gelten bis zur Bestätigung als Ausreißer); 0 = aus
    max_sprung: float | None = Field(default=None, ge=0, le=1e15)
    # Verbrauch und Kosten: Richtung (bezug = Kosten, erzeugung = Ertrag) und Preis eines Zählers. Währung immer Euro.
    richtung: Literal["bezug", "erzeugung"] | None = None
    preis_art: Literal["ohne", "fest", "reihe"] | None = None
    preis_fest: float | None = Field(default=None, ge=0, le=1000)      # Euro je Einheit des Zählers
    preis_reihe: int | None = Field(default=None, ge=1)                # Reihe mit dem Preis je Stunde
    preis_einheit: Literal["ct", "eur"] | None = None                  # Werte der Preisreihe in Cent oder Euro je Einheit


@app.get("/api/reihen")
def reihen_liste(broker_id: int | None = None):
    with conn() as k:
        rows = k.execute(REIHE_SQL + " WHERE (%s::int IS NULL OR r.broker_id=%s) ORDER BY r.id", (broker_id, broker_id)).fetchall()
        auswahl = _auswahl_zu(k)
    return [_reihe(r, auswahl) for r in rows]


@app.get("/api/reihen/{rid}")
def reihe_holen(rid: int):
    with conn() as k:
        r = k.execute(REIHE_SQL + " WHERE r.id=%s", (rid,)).fetchone()
        auswahl = _auswahl_zu(k)
    if not r:
        raise HTTPException(404, T("reihe_fehlt"))
    return _reihe(r, auswahl)


@app.patch("/api/reihen/{rid}")
def reihe_aendern(rid: int, a: ReiheAen, warten: bool = False):
    """Metadaten, Linienfarbe, Art, Richtung und Preis. Ein Wechsel der Art rechnet die Zuwächse der vorhandenen Rohwerte
    neu (Zähler: wie im Collector, mit Rücksetzung und Ausreißern; Momentwert: ohne) und frischt die Kennzahlen auf, im
    Hintergrund (warten=true: erst danach antworten)."""
    from .. import kosten
    teile, wert = [], []
    for f in ("name", "einheit", "beschreibung", "raum", "tags", "art", "richtung", "preis_art", "preis_einheit"):
        v = getattr(a, f)
        if v is not None:
            teile.append(f"{f}=%s")
            wert.append(v)
    farbe = None
    if a.farbe is not None:
        try:
            farbe = farben.farbe_lesen(a.farbe)
        except ValueError as e:
            raise HTTPException(422, str(e))
        teile.append("farbe=%s")
        wert.append(farbe)
    if a.max_sprung is not None:
        teile.append("max_sprung=%s")
        wert.append(a.max_sprung or None)
    if a.preis_fest is not None:
        teile.append("preis_fest=%s")
        wert.append(a.preis_fest)
    if a.preis_reihe is not None:
        teile.append("preis_reihe=%s")
        wert.append(a.preis_reihe)
    art_neu = False
    if teile:
        with conn() as k, k.transaction():
            alt = k.execute("SELECT name, einheit, beschreibung, raum, tags, meta_auto, meta_manuell, meta_agent, farbe, art, "
                            "preis_art, preis_fest, preis_reihe FROM reihe WHERE id=%s FOR UPDATE", (rid,)).fetchone()
            if alt is None:
                raise HTTPException(404, T("reihe_fehlt"))
            art = a.art or alt[9]
            # Momentwert ohne ausdrücklichen Preis: der Preis entfällt (unten); geprüft wird nur, was der Aufruf am Preis ändert
            preis_art = a.preis_art or ("ohne" if art != "zaehler" else alt[10])
            preis_geaendert = any(x is not None for x in (a.preis_art, a.preis_fest, a.preis_reihe))
            if preis_geaendert and preis_art != "ohne" and art != "zaehler":
                raise HTTPException(422, T("preis_nur_zaehler"))
            if preis_geaendert and preis_art == "fest" and (a.preis_fest if a.preis_fest is not None else alt[11]) is None:
                raise HTTPException(422, T("preis_fest"))
            if preis_geaendert and preis_art == "reihe":
                pr = a.preis_reihe if a.preis_reihe is not None else alt[12]
                if pr is None:
                    raise HTTPException(422, T("preis_reihe_waehlen"))
                if pr == rid:
                    raise HTTPException(422, T("preis_reihe_selbst"))
                p = k.execute("SELECT art FROM reihe WHERE id=%s", (pr,)).fetchone()
                if p is None:
                    raise HTTPException(422, T("preis_reihe_fehlt", pr=pr))
                if p[0] == "zaehler":
                    raise HTTPException(422, T("preis_reihe_momentwert"))
            # Eine Nutzer-Änderung hat Vorrang: das Feld ist danach weder "automatisch" noch "vom Agenten" und wird nie wieder überschrieben.
            geaendert = [f for f, o in zip(("name", "einheit", "beschreibung", "raum", "tags"), alt[:5]) if getattr(a, f) is not None and getattr(a, f) != o]
            if a.farbe is not None and farbe != alt[8]:
                geaendert.append("farbe")
            if a.art is not None and a.art != alt[9]:
                geaendert.append("art")
                art_neu = True
            auto = [f for f in alt[5] if f not in geaendert]
            manuell = set(alt[6]) | set(geaendert)
            if a.farbe is not None and farbe is None:
                manuell.discard("farbe")   # zurück auf automatisch: die Farbe gehört wieder niemandem
            manuell = sorted(manuell)
            agent = [f for f in alt[7] if f not in geaendert]
            k.execute(f"UPDATE reihe SET {', '.join(teile)}, meta_auto=%s, meta_manuell=%s, meta_agent=%s, "
                      "meta_quelle = CASE WHEN cardinality(%s::text[]) = 0 THEN '' ELSE meta_quelle END WHERE id=%s",
                      (*wert, auto, manuell, agent, auto, rid))
            if a.art == "momentwert":   # kein Zähler mehr: Preis entfällt (sonst rechnete die Auswertung mit einem Momentwert)
                k.execute("UPDATE reihe SET preis_art='ohne' WHERE id=%s", (rid,))
    if art_neu:
        kosten.art_geaendert(rid, db.verbinden, warten=warten)
    return reihe_holen(rid)


@app.delete("/api/reihen/{rid}", status_code=204)
def reihe_loeschen(rid: int):
    with conn() as k:
        k.execute("DELETE FROM messwert WHERE reihe_id=%s", (rid,))
        if k.execute("DELETE FROM reihe WHERE id=%s RETURNING id", (rid,)).fetchone() is None:
            raise HTTPException(404, T("reihe_fehlt"))


@app.get("/api/reihen/{rid}/werte")
def werte(rid: int, von: datetime | None = None, bis: datetime | None = None,
          ebene: Literal["roh", "stunde", "tag"] = "roh", limit: int = Query(5000, ge=1, le=100000),
          punkte: int | None = Query(None, ge=10, le=20000)):
    """Roh oder als Kennzahl je Stunde/Tag. Zeiten ohne Versatz gelten als Berliner Zeit.
    `punkte` (nur roh, mit von und bis): höchstens so viele Werte über den ganzen Zeitraum, je Zeitfenster das
    zeitgewichtete Mittel (der letzte Wert gilt bis zum nächsten), bei Zuständen der letzte Wert. Damit füllt eine Reihe
    mit Sekundentakt nicht das Limit mit den ältesten Werten. Kennzahlen: mittel zeitgewichtet, mittel_werte
    arithmetisch (jeder Rohwert zählt gleich)."""
    from ..auswertung import verdichten
    from ..zeit import BERLIN
    von = von.replace(tzinfo=BERLIN) if von and von.tzinfo is None else von
    bis = bis.replace(tzinfo=BERLIN) if bis and bis.tzinfo is None else bis
    with conn() as k:
        if not k.execute("SELECT 1 FROM reihe WHERE id=%s", (rid,)).fetchone():
            raise HTTPException(404, T("reihe_fehlt"))
        if ebene == "roh" and punkte is not None:
            if von is None or bis is None or bis <= von:
                raise HTTPException(422, T("punkte_von_bis"))
            breite = max((bis - von) / punkte, timedelta(seconds=1))
            zustand = k.execute("SELECT typ FROM reihe WHERE id=%s", (rid,)).fetchone()[0] == "zustand"
            rows = verdichten(k, rid, von, bis, breite, zustand=zustand)
            return [{"zeit": berlin(r[0]), "wert": r[1], "delta": None} for r in rows]
        if ebene == "roh":
            rows = k.execute("SELECT zeit, wert, delta FROM messwert WHERE reihe_id=%s AND (%s::timestamptz IS NULL OR zeit>=%s) "
                             "AND (%s::timestamptz IS NULL OR zeit<%s) ORDER BY zeit LIMIT %s",
                             (rid, von, von, bis, bis, limit)).fetchall()
            return [{"zeit": berlin(z), "wert": v, "delta": d} for z, v, d in rows]
        tab = "kennzahl_stunde" if ebene == "stunde" else "kennzahl_tag"
        rows = k.execute(f"SELECT bucket, minimum, maximum, mittel, anzahl, verbrauch, mittel_werte FROM {tab} WHERE reihe_id=%s "
                         "AND (%s::timestamptz IS NULL OR bucket>=%s) AND (%s::timestamptz IS NULL OR bucket<%s) "
                         "ORDER BY bucket LIMIT %s", (rid, von, von, bis, bis, limit)).fetchall()
        return [{"zeit": berlin(b), "minimum": a, "maximum": m, "mittel": mi, "anzahl": n, "verbrauch": v, "mittel_werte": mw}
                for b, a, m, mi, n, v, mw in rows]


WERTE_REIHEN_MAX = 100


@app.get("/api/werte")
def werte_mehrere(reihen: str = Query(min_length=1, max_length=800), von: datetime | None = None, bis: datetime | None = None,
                  ebene: Literal["stunde", "tag"] = "tag"):
    """Stunden- oder Tageskennzahlen mehrerer Reihen in einer Abfrage (Diagramme über lange Zeiträume).
    Antwort je Reihe: Zeilen [Abschnittsbeginn, mittel, minimum, maximum]; mittel zeitgewichtet (bei Zuständen Anteil „ein“).
    Zeiten in der Zeitzone der Installation; Zeiten ohne Versatz gelten als solche. Unbekannte Reihen fehlen in der Antwort."""
    from ..zeit import BERLIN
    try:
        ids = list(dict.fromkeys(int(x) for x in reihen.split(",") if x.strip()))
    except ValueError:
        raise HTTPException(422, T("reihen_liste"))
    if not 1 <= len(ids) <= WERTE_REIHEN_MAX:
        raise HTTPException(422, T("reihen_anzahl", max=WERTE_REIHEN_MAX))
    von = von.replace(tzinfo=BERLIN) if von and von.tzinfo is None else von
    bis = bis.replace(tzinfo=BERLIN) if bis and bis.tzinfo is None else bis
    if ebene == "stunde" and (von is None or bis is None or bis - von > timedelta(days=400)):
        raise HTTPException(422, T("ebene_stunde"))
    from ..zeit import ZONE
    tab = "kennzahl_stunde" if ebene == "stunde" else "kennzahl_tag"
    with conn() as k:
        # Die Datenbank baut die Antwort selbst (Zeit als ISO-Text mit Versatz in der Zeitzone der Installation):
        # bei 40 Reihen über ein Jahr ein Vielfaches schneller als Zeile für Zeile in Python.
        k.execute("SELECT set_config('TimeZone', %s, false)", (ZONE,))
        text = k.execute(
            "SELECT COALESCE(json_object_agg(r.id, COALESCE(x.z, '[]'::json)), '{}'::json)::text "
            "FROM (SELECT id FROM reihe WHERE id = ANY(%s)) r LEFT JOIN ("
            "  SELECT reihe_id, json_agg(json_build_array(to_char(bucket, 'YYYY-MM-DD\"T\"HH24:MI:SSTZH:TZM'), mittel, minimum, maximum) "
            f"         ORDER BY bucket) AS z FROM {tab} WHERE reihe_id = ANY(%s) "
            "    AND (%s::timestamptz IS NULL OR bucket>=%s) AND (%s::timestamptz IS NULL OR bucket<%s) GROUP BY reihe_id"
            ") x ON x.reihe_id = r.id", (ids, ids, von, von, bis, bis)).fetchone()[0]
    return Response(text, media_type="application/json")


@app.get("/api/ereignisse")
def ereignisse(limit: int = Query(100, ge=1, le=1000)):
    with conn() as k:
        rows = k.execute("SELECT zeit, broker_id, art, text FROM ereignis ORDER BY id DESC LIMIT %s", (limit,)).fetchall()
    return [{"zeit": berlin(z), "broker_id": b, "art": a, "text": t} for z, b, a, t in rows]


# ---------- Oberfläche: Dashboards, Live, Export; danach die gebaute Weboberfläche ----------
app.include_router(zusatz.router)
app.include_router(eingang.router)
app.include_router(homeassistant.router)
app.include_router(anmeldung.router)
app.include_router(system.router)
app.add_middleware(anmeldung.Schutz)   # Login (METR_LOGIN=on) und eigener Eingangs-Port; /eingang und /mcp schützen sich selbst
app.add_middleware(Sprache)            # zuletzt hinzugefügt = außen: Sprache je Anfrage, auch für die Texte von Schutz
_WEB = os.environ.get("METR_WEB_DIST", "/srv/web/dist")
if os.path.isdir(_WEB):   # zuletzt, damit /api und /mcp Vorrang haben
    from fastapi.responses import HTMLResponse
    from fastapi.staticfiles import StaticFiles

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def startseite():
        """index.html mit dem Standard-Farbschema der Installation (Theme vor dem ersten Rendern, ohne Flackern)."""
        with open(os.path.join(_WEB, "index.html"), encoding="utf-8") as f:
            html = f.read()
        return HTMLResponse(system.index_mit_theme(html), headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=_WEB, html=True), name="web")
