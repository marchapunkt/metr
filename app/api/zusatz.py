"""Oberflächen-API: Dashboards, Live-Strom (SSE), CSV-Export, Übersicht, Aufbewahrung.

Nur lesend gegenüber den Brokern; geschrieben wird allein in die eigene Datenbank.
"""
import asyncio
import csv
import io
import json
import re
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import quote

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .. import db
from . import eingang
from ..texte import sprache, t as T
from ..zeit import BERLIN, ZONE, berlin

router = APIRouter()
LAYOUT_MAX = 50_000   # Zeichen; ein Dashboard-Layout ist klein. Bleibt unter 64 KiB, der Grenze des Speicherns beim Schließen der Seite (fetch keepalive)


def conn():
    return db.verbinden()


# ---------- Dashboards ----------
class DashboardIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    layout: dict = Field(default_factory=dict)


def _dashboard(r) -> dict:
    return {"id": r[0], "name": r[1], "layout": r[2], "geaendert": berlin(r[3]), "angelegt_von": r[4], "zweck": r[5]}


D_SQL = "id, name, layout, geaendert, angelegt_von, zweck"


def _pruefe_layout(layout: dict) -> None:
    if len(json.dumps(layout)) > LAYOUT_MAX:
        raise HTTPException(413, T("layout_gross"))


@router.get("/api/dashboards")
def dashboards_liste():
    with conn() as k:
        return [_dashboard(r) for r in k.execute(f"SELECT {D_SQL} FROM dashboard ORDER BY id")]


@router.post("/api/dashboards", status_code=201)
def dashboard_neu(d: DashboardIn):
    _pruefe_layout(d.layout)
    with conn() as k:
        r = k.execute(f"INSERT INTO dashboard (name, layout) VALUES (%s,%s) RETURNING {D_SQL}",
                      (d.name, Jsonb(d.layout))).fetchone()
    return _dashboard(r)


@router.put("/api/dashboards/{did}")
def dashboard_speichern(did: int, d: DashboardIn):
    _pruefe_layout(d.layout)
    with conn() as k:
        r = k.execute("UPDATE dashboard SET name=%s, layout=%s, geaendert=now() WHERE id=%s "
                      f"RETURNING {D_SQL}", (d.name, Jsonb(d.layout), did)).fetchone()
    if not r:
        raise HTTPException(404, T("dashboard_fehlt"))
    return _dashboard(r)


@router.delete("/api/dashboards/{did}", status_code=204)
def dashboard_loeschen(did: int):
    with conn() as k:
        if k.execute("DELETE FROM dashboard WHERE id=%s RETURNING id", (did,)).fetchone() is None:
            raise HTTPException(404, T("dashboard_fehlt"))


# ---------- Live-Strom (SSE) ----------
LIVE_TAKT = 2.0
LIVE_MAX = 50          # gleichzeitige Ströme; darüber 503 (kein Login, daher eine Obergrenze)
_live = {"offen": 0, "stand": 0.0, "daten": None}
_live_sperre = asyncio.Lock()


def _tick(collector) -> dict:
    code, c = collector("/status")
    with conn() as k:
        rows = k.execute("SELECT r.id, m.zeit, m.wert FROM reihe r CROSS JOIN LATERAL "
                         "(SELECT zeit, wert FROM messwert WHERE reihe_id=r.id ORDER BY zeit DESC LIMIT 1) m").fetchall()
        http = eingang.status_http(k)   # HTTP-Eingang: Status aus der Datenbank, nicht vom Collector
    return {"zeit": berlin(datetime.now(timezone.utc)),
            "collector": "ok" if c else "nicht erreichbar",
            "brokers": {**(c or {}).get("brokers", {}), **http},
            "reihen": {str(i): {"zeit": berlin(z), "wert": w} for i, z, w in rows}}


async def _geteilt(collector) -> dict:
    """Eine Messung je Takt für alle Ströme; die Datenbankverbindung lebt nur für die Dauer der Abfrage."""
    async with _live_sperre:
        if _live["daten"] is None or time.monotonic() - _live["stand"] >= LIVE_TAKT * 0.75:
            _live["daten"] = await asyncio.to_thread(_tick, collector)
            _live["stand"] = time.monotonic()
        return _live["daten"]


@router.get("/api/live")
async def live(request: Request):
    """Server-Sent Events: alle 2 s ein Ereignis `tick` mit Broker-Status und dem letzten Wert je Reihe."""
    from starlette.background import BackgroundTask
    from . import main   # späte Einbindung: main bindet diesen Router
    if _live["offen"] >= LIVE_MAX:
        raise HTTPException(503, T("live_zu_viele"))
    _live["offen"] += 1   # sofort zählen (Prüfung und Zählen ohne Pause dazwischen), Freigabe genau einmal
    frei = {"ja": False}

    def freigeben():
        if not frei["ja"]:
            frei["ja"] = True
            _live["offen"] -= 1

    async def strom():
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    daten = await _geteilt(main.collector)
                    yield f"event: tick\ndata: {json.dumps(daten, ensure_ascii=False)}\n\n"
                except psycopg.Error:
                    yield "event: fehler\ndata: {\"datenbank\": \"fehler\"}\n\n"
                await asyncio.sleep(LIVE_TAKT)
        finally:
            freigeben()

    return StreamingResponse(strom(), media_type="text/event-stream", background=BackgroundTask(freigeben),
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- Übersicht: letzter Wert, Kennzahlen der letzten Stunde, Verlauf ----------
UEBERSICHT_TTL = 5.0   # Sekunden; alle offenen Tabs teilen eine Berechnung
_uebersicht = {"stand": 0.0, "daten": None}
_uebersicht_sperre = threading.Lock()


@router.get("/api/uebersicht")
def uebersicht():
    with _uebersicht_sperre:
        if _uebersicht["daten"] is None or time.monotonic() - _uebersicht["stand"] >= UEBERSICHT_TTL:
            _uebersicht["daten"] = _uebersicht_rechnen()
            _uebersicht["stand"] = time.monotonic()
        return _uebersicht["daten"]


def _uebersicht_rechnen():
    with conn() as k:
        rows = k.execute(
            "SELECT r.id, l.zeit, l.wert, s.minimum, s.maximum, s.mittel, s.anzahl, s.verbrauch FROM reihe r "
            "LEFT JOIN LATERAL (SELECT zeit, wert FROM messwert WHERE reihe_id=r.id ORDER BY zeit DESC LIMIT 1) l ON true "
            "LEFT JOIN LATERAL (SELECT min(wert) minimum, max(wert) maximum, avg(wert) mittel, count(*) anzahl, "
            "sum(delta) verbrauch FROM messwert WHERE reihe_id=r.id AND zeit >= now() - interval '1 hour') s ON true "
            "ORDER BY r.id").fetchall()
        verlauf: dict[int, list[float]] = {}
        # Verlauf aus den Stundenkennzahlen (klein), nicht aus den Rohwerten
        for rid, wert in k.execute("SELECT reihe_id, mittel FROM kennzahl_stunde WHERE bucket >= now() - interval '12 hours' ORDER BY reihe_id, bucket"):
            verlauf.setdefault(rid, []).append(wert)
    return [{"reihe_id": i, "letzter_zeit": berlin(z), "letzter_wert": w, "stunde": {
                "minimum": mi, "maximum": ma, "mittel": me, "anzahl": n, "verbrauch": v},
             "verlauf": verlauf.get(i, [])} for i, z, w, mi, ma, me, n, v in rows]


# ---------- Kennzahlen (Kacheln oben im Dashboard): Vergleich zu gestern zur gleichen Uhrzeit, Auffälligkeit ----------
KENNZAHL_MAX = 12
SCHWELLE_SIGMA = 2.0       # auffällig ab 2 Standardabweichungen der letzten 7 Tage zur gleichen Uhrzeit (Tagesmittel im Fenster plus/minus 30 Minuten)
SCHWELLE_SPANNE = 0.10     # Rückfall bei weniger als 3 Tagen Daten: Abweichung zu gestern über 10 % der Spanne der letzten 24 Stunden


VERGLEICH_INTERVALL = {"vortag": "1 day", "vorwoche": "7 days", "vormonat": "1 month", "vorjahr": "1 year"}


def _referenz(k, rid: int, vergleich: str) -> tuple:
    """Wert zur gleichen Kalenderlage (Wanduhrzeit in der Zeitzone der Installation) einen Tag, eine Woche, einen Monat
    oder ein Jahr früher: nächster Rohwert in plus/minus 30 Minuten, sonst (Rohwerte nach 90 Tagen gelöscht) das
    Stundenmittel dieser Stunde. Gibt (wert, zeit, quelle) oder (None, None, None)."""
    ref = "WITH r AS (SELECT ((now() AT TIME ZONE %s) - %s::interval) AT TIME ZONE %s AS t) "
    teile = (ZONE, VERGLEICH_INTERVALL[vergleich], ZONE, rid)
    g = k.execute(ref + "SELECT m.zeit, m.wert FROM messwert m, r WHERE m.reihe_id=%s "
                  "AND m.zeit BETWEEN r.t - interval '30 minutes' AND r.t + interval '30 minutes' "
                  "ORDER BY abs(extract(epoch FROM m.zeit - r.t)) LIMIT 1", teile).fetchone()
    if g:
        return g[1], berlin(g[0]), "roh"
    h = k.execute(ref + "SELECT s.bucket, s.mittel FROM kennzahl_stunde s, r WHERE s.reihe_id=%s "
                  "AND s.bucket = time_bucket(interval '1 hour', r.t) AND s.mittel IS NOT NULL", teile).fetchone()
    return (h[1], berlin(h[0]), "stunde") if h else (None, None, None)


def _kennzahl(k, rid: int, typ: str, vergleich: str = "vortag") -> dict:
    jetzt = k.execute("SELECT zeit, wert FROM messwert WHERE reihe_id=%s ORDER BY zeit DESC LIMIT 1", (rid,)).fetchone()
    erg = {"reihe_id": rid, "zeit": berlin(jetzt[0]) if jetzt else None, "wert": jetzt[1] if jetzt else None,
           "gestern": None, "gestern_zeit": None, "vergleich": vergleich, "referenz": None, "referenz_zeit": None, "referenz_quelle": None,
           "seit": None, "auffaellig": False, "z": None, "grund": ""}
    if not jetzt:
        return erg
    if typ == "zustand":
        # Zustände ohne Differenz: seit wann gilt der aktuelle Zustand
        s = k.execute("SELECT min(zeit) FROM messwert WHERE reihe_id=%s AND zeit > COALESCE((SELECT max(zeit) FROM messwert "
                      "WHERE reihe_id=%s AND wert <> %s), '-infinity'::timestamptz)", (rid, rid, jetzt[1])).fetchone()[0]
        erg["seit"] = berlin(s) if s else None
        return erg
    g = k.execute("SELECT zeit, wert FROM messwert WHERE reihe_id=%s AND zeit BETWEEN now() - interval '24 hours 30 minutes' "
                  "AND now() - interval '23 hours 30 minutes' ORDER BY abs(extract(epoch FROM zeit - (now() - interval '24 hours'))) "
                  "LIMIT 1", (rid,)).fetchone()
    if g:
        erg["gestern"], erg["gestern_zeit"] = g[1], berlin(g[0])
    erg["referenz"], erg["referenz_zeit"], erg["referenz_quelle"] = _referenz(k, rid, vergleich)
    tage = [w for (w,) in k.execute(
        "WITH f AS (SELECT now() - k * interval '1 day' AS t FROM generate_series(1, 7) k) SELECT avg(m.wert) FROM f JOIN messwert m "
        "ON m.reihe_id=%s AND m.zeit BETWEEN f.t - interval '30 minutes' AND f.t + interval '30 minutes' GROUP BY f.t", (rid,)) if w is not None]
    if len(tage) >= 3:
        mittel = sum(tage) / len(tage)
        sd = (sum((x - mittel) ** 2 for x in tage) / (len(tage) - 1)) ** 0.5
        if sd > 0:
            erg["z"] = (jetzt[1] - mittel) / sd
            erg["auffaellig"] = abs(erg["z"]) > SCHWELLE_SIGMA
            erg["grund"] = T("auff_sigma", abw=f"{abs(erg['z']):.1f}", n=len(tage))
            return erg
    if g:
        lo, hi = k.execute("SELECT min(wert), max(wert) FROM messwert WHERE reihe_id=%s AND zeit >= now() - interval '24 hours'", (rid,)).fetchone()
        if hi is not None and hi > lo and abs(jetzt[1] - g[1]) > SCHWELLE_SPANNE * (hi - lo):
            erg["auffaellig"], erg["grund"] = True, T("auff_spanne")
    return erg


@router.get("/api/kennzahlen")
def kennzahlen(reihen: str = Query("", max_length=300), vergleich: Literal["vortag", "vorwoche", "vormonat", "vorjahr"] = "vortag"):
    """Kennzahlen je Reihe: letzter Wert, gestern (24 Stunden zuvor, wie bisher) und referenz zum gewählten Vergleich
    (gleiche Kalenderlage einen Tag, eine Woche, einen Monat oder ein Jahr früher), Auffälligkeit, bei Zuständen „seit“."""
    try:
        ids = [int(x) for x in reihen.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(422, T("reihen_liste"))
    out = []
    with conn() as k:
        for rid in list(dict.fromkeys(ids))[:KENNZAHL_MAX]:
            r = k.execute("SELECT typ FROM reihe WHERE id=%s", (rid,)).fetchone()
            if r:
                out.append(_kennzahl(k, rid, r[0], vergleich))
    return out


# ---------- Aufbewahrung ----------
@router.get("/api/aufbewahrung")
def aufbewahrung():
    with conn() as k:
        gesamt = k.execute("SELECT pg_database_size(current_database())").fetchone()[0]
        roh = k.execute("SELECT coalesce(hypertable_size('messwert'), 0)").fetchone()[0]
        kz = k.execute(
            "SELECT coalesce(sum(hypertable_size(format('%I.%I', materialization_hypertable_schema, "
            "materialization_hypertable_name)::regclass)), 0) FROM timescaledb_information.continuous_aggregates").fetchone()[0]
        frist = k.execute("SELECT config->>'drop_after' FROM timescaledb_information.jobs "
                          "WHERE proc_name='policy_retention' AND hypertable_name='messwert'").fetchone()
    m = re.match(r"(\d+) days?", frist[0]) if frist and frist[0] else None
    return {"roh_tage": int(m.group(1)) if m else None, "kennzahlen": "unbegrenzt",
            "datenbank_bytes": int(gesamt), "roh_bytes": int(roh), "kennzahl_bytes": int(kz),
            # Messung im Dateisystem des App-Containers; im Compose liegt es auf demselben Laufwerk wie das Datenverzeichnis der Datenbank
            "frei_bytes": shutil.disk_usage("/").free}


# ---------- CSV-Export (Zeitstempel Berliner Zeit) ----------
CSV_ZEILEN_MAX = 200_000   # Zeilen aus der Datenbank je Export, über alle Reihen zusammen
DATEINAME = re.compile(r"[^\w\-]+", re.UNICODE)


def _zahl(v, dezimal: str = "komma") -> str:
    if v is None:
        return ""
    z = repr(float(v)).removesuffix(".0")
    return z.replace(".", ",") if dezimal == "komma" else z


def _formelfrei(text: str) -> str:
    """Tabellenprogramme führen Zellen, die mit = + - @ beginnen, als Formel aus: Reihennamen können Topics sein."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _sek(z: datetime) -> str:
    return z.astimezone(BERLIN).strftime("%Y-%m-%d %H:%M:%S")


@router.get("/api/export.csv")
def export_csv(reihen: str = Query(min_length=1, max_length=300), von: datetime | None = None, bis: datetime | None = None,
               ebene: Literal["roh", "stunde", "tag"] = "roh", name: str = Query("export", max_length=80),
               trenner: Literal["semikolon", "komma", "tab"] | None = None, dezimal: Literal["komma", "punkt"] | None = None):
    """Eine Spalte je Reihe (Kennzahl-Ebenen: Minimum, Maximum, Mittel), UTF-8 mit BOM. Standard nach Sprache der Anfrage:
    de = Trennzeichen `;` und Dezimalkomma, en = Trennzeichen `,` und Dezimalpunkt; trenner und dezimal überschreiben."""
    de = sprache() == "de"
    trenner = trenner or ("semikolon" if de else "komma")
    dezimal = dezimal or ("komma" if de else "punkt")
    try:
        ids = [int(x) for x in reihen.split(",")]
    except ValueError:
        raise HTTPException(422, T("reihen_zahlen"))
    if len(ids) > 12:
        raise HTTPException(422, T("reihen_max12"))
    von = von.replace(tzinfo=BERLIN) if von and von.tzinfo is None else von
    bis = bis.replace(tzinfo=BERLIN) if bis and bis.tzinfo is None else bis
    kopf, zeilen, gelesen = [T("csv_zeit", zone=ZONE)], {}, 0
    with conn() as k:
        for spalte, rid in enumerate(ids):
            r = k.execute("SELECT name, einheit, art FROM reihe WHERE id=%s", (rid,)).fetchone()
            if not r:
                raise HTTPException(404, T("reihe_id_fehlt", rid=rid))
            titel = r[0] + (f" [{r[1]}]" if r[1] else "")
            if ebene == "roh":
                felder = [("", "wert")]
                rows = k.execute("SELECT zeit, wert FROM messwert WHERE reihe_id=%s AND (%s::timestamptz IS NULL OR zeit>=%s) "
                                 "AND (%s::timestamptz IS NULL OR zeit<%s) ORDER BY zeit LIMIT %s",
                                 (rid, von, von, bis, bis, CSV_ZEILEN_MAX + 1 - gelesen)).fetchall()
            else:
                tab = "kennzahl_stunde" if ebene == "stunde" else "kennzahl_tag"
                felder = [(" " + T("csv_minimum"), "minimum"), (" " + T("csv_maximum"), "maximum"), (" " + T("csv_mittel"), "mittel")]
                sel = "bucket, minimum, maximum, mittel"
                if r[2] == "zaehler":
                    felder.append((" " + T("csv_verbrauch"), "verbrauch"))
                    sel += ", verbrauch"
                rows = k.execute(f"SELECT {sel} FROM {tab} WHERE reihe_id=%s AND (%s::timestamptz IS NULL OR bucket>=%s) "
                                 "AND (%s::timestamptz IS NULL OR bucket<%s) ORDER BY bucket LIMIT %s",
                                 (rid, von, von, bis, bis, CSV_ZEILEN_MAX + 1 - gelesen)).fetchall()
            gelesen += len(rows)
            if gelesen > CSV_ZEILEN_MAX:    # insgesamt über alle Reihen, die Ausgabe entsteht im Arbeitsspeicher
                raise HTTPException(413, T("csv_zu_viele"))
            kopf.extend(titel + f[0] for f in felder)
            for row in rows:
                z = zeilen.setdefault(row[0].astimezone(timezone.utc), {})
                for n in range(len(felder)):
                    z[len(kopf) - len(felder) + n] = row[1 + n]
    ausgabe = io.StringIO()
    w = csv.writer(ausgabe, delimiter={"semikolon": ";", "komma": ",", "tab": "\t"}[trenner], lineterminator="\n")
    w.writerow([_formelfrei(h) for h in kopf])
    for zeit in sorted(zeilen):   # nach dem genauen Zeitpunkt (UTC) geordnet und zusammengeführt; Anzeige in Berliner Zeit
        w.writerow([_sek(zeit)] + [_zahl(zeilen[zeit].get(i), dezimal) for i in range(1, len(kopf))])
    dateiname = "diagramm-" + (DATEINAME.sub("-", name).strip("-") or "export") + ".csv"
    ascii_name = dateiname.encode("ascii", "replace").decode().replace("?", "_")
    return Response("\ufeff" + ausgabe.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(dateiname)}"})


# ---------- Verbrauch und Kosten (Balken, Kennzahlen, Summen; Rechnung in app/kosten.py) ----------
def _eingabe(f):
    from ..auswertung import Eingabefehler
    try:
        return f()
    except Eingabefehler as e:
        raise HTTPException(422, str(e))


@router.get("/api/verbrauch")
def verbrauch(reihen: str = Query(min_length=1, max_length=400), von: datetime | None = None, bis: datetime | None = None,
              raster: Literal["stunde", "tag", "woche", "monat", "jahr"] = "tag"):
    """Je Reihe und Rasterabschnitt (Beginn in der Zeitzone der Installation): Zähler mit Verbrauch und Betrag (Kosten oder,
    bei Erzeugung, Ertrag; null ohne Preis), Momentwerte mit zeitgewichtetem Mittel. Kompakt für die Balken:
    zeilen = [[beginn, verbrauch, betrag, mittel, verbrauch_ohne_preis]]. Zeiten ohne Versatz gelten als Zeit der Installation."""
    from .. import kosten
    ids = _eingabe(lambda: kosten._ids(reihen.split(",")))
    with conn() as k:
        erg = _eingabe(lambda: kosten.rechnen(k, ids, von, bis, raster))
    aus = {}
    for r in erg["reihen"]:
        feld = "ertrag" if r["richtung"] == "erzeugung" else "kosten"
        aus[str(r["reihe"]["id"])] = {
            "richtung": r["richtung"], "preis_art": r["preis"]["art"], "summe": r["summe"],
            "zeilen": [[z["zeit"], z["verbrauch"], z.get(feld), z.get("mittel"), z.get("verbrauch_ohne_preis", 0)] for z in r["zeilen"]]}
    return {"raster": raster, "von": erg["von"], "bis": erg["bis"], "waehrung": "EUR", "reihen": aus, "summe": erg["summe"]}


@router.get("/api/kosten/kennzahlen")
def kosten_kennzahlen(vergleich: Literal["vortag", "vorwoche", "vormonat", "vorjahr"] = "vortag"):
    """Kosten, Ertrag und netto aller Zähler mit Preis: heute, diese Woche, diesen Monat, dieses Jahr bis jetzt, je gegen
    den gleich langen Abschnitt davor (gewählter Vergleich, mindestens die Periode selbst)."""
    from .. import kosten
    with conn() as k:
        return _eingabe(lambda: kosten.kennzahlen(k, vergleich))
