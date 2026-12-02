"""MCP-Server: sechs lesende Werkzeuge, erreichbar unter /mcp der App.

Lesen nur über die Rolle `leser` (nur SELECT) in einer schreibgeschützten Sitzung.
Dazu sechs schreibende Werkzeuge in app/mcp_schreiben.py über die eigene Rolle `agent_schreiber`; kein Lösch-Werkzeug.
"""
import functools
import logging
import os

import anyio.to_thread

import psycopg
from psycopg.conninfo import make_conninfo
from mcp.server.mcpserver import MCPServer

from . import auswertung as a, db
from .texte import t as T

log = logging.getLogger("mqtt-statistik.mcp")

# Fest englisch (MCP-Standard): Agenten sprechen Englisch; die Antworten bleiben feldbasiert (deutsche Feldnamen und Werte).
ANLEITUNG = (
    "Statistics of recorded values (heating, Loxone and more) from MQTT brokers and HTTP inputs "
    "(field quelle/quelle_typ per series). To analyze: first reihen_suchen (name, room, tag), then werte_abfragen, "
    "korrelieren, zeitraeume_vergleichen, auffaelligkeiten_finden or kosten_berechnen (consumption and cost of "
    "meters with a price, earnings for generation). Every answer contains the metadata of the "
    "series; all times are Berlin time, and so are inputs without a time zone. "
    "If a value you need for your analysis is missing: topics_durchsuchen (everything that arrives at the broker or the HTTP input; "
    "for HTTP sources the topics are the names that were sent), aufzeichnung_starten "
    "(with your fixed agent name and the zweck), metadaten_setzen (above all the unit), diagramm_anlegen "
    "(returns a link for the user). If you provide a value yourself (virtual output), use "
    "loxone/agent/<purpose>/<quantity> and auf_topic_warten. Values exist only from the start of the recording. "
    "End with aufzeichnung_beenden what you no longer need (only your own). There is no delete; metadata "
    "that the user has set stays; give the user suggestions for it as text. Field names and values in the answers are German "
    "(for example reihe, zeitraum, kosten, ertrag); the tool descriptions are English."
)

def leser_url() -> str:
    """DB-URL der Rolle leser: METR_READER_DB_URL, sonst DB_URL mit Benutzer leser und METR_READER_PASSWORD."""
    u = os.environ.get("METR_READER_DB_URL")
    if u:
        return u
    pw = os.environ.get("METR_READER_PASSWORD")
    if not pw:
        raise RuntimeError(T("leser_fehlt"))
    return make_conninfo(db.url(), user="leser", password=pw)


def _verbinden() -> psycopg.Connection:
    c = psycopg.connect(leser_url(), autocommit=True, connect_timeout=5,
                        options="-c default_transaction_read_only=on -c statement_timeout=20000")
    return c


def _lauf(fn, *args, **kw) -> dict:
    """Führt eine Auswertung aus; Fehler werden zu Text ohne Verbindungsdaten."""
    try:
        with _verbinden() as c:
            return fn(c, *args, **kw)
    except a.Eingabefehler as e:
        return {"fehler": str(e)}
    except psycopg.Error as e:
        log.warning("Datenbankfehler im MCP: %s", type(e).__name__)
        return {"fehler": T("db_fehler", typ=type(e).__name__)}
    except RuntimeError as e:
        return {"fehler": str(e)}
    except (OverflowError, ValueError, ArithmeticError) as e:
        return {"fehler": T("eingabe_nicht_auswertbar", typ=type(e).__name__)}


def reihen_suchen(text: str = "", raum: str = "", tag: str = "", limit: int = 50) -> dict:
    """Finds recorded series by text (alias/name, topic, field, description), room or tag.
    The alias is the display name in the charts (field name, also returned as alias); the user assigns it.
    Returns per series id, name/alias, topic, field, unit, description, room, tags, kind and first and last value."""
    return _lauf(a.reihen_suchen, text, raum, tag, limit)


def werte_abfragen(reihe_id: int, von: str = "", bis: str = "", aufloesung: str = "roh", punkte: int = 0, vergleich: str = "") -> dict:
    """Values of one series. aufloesung: roh (raw), 5min or 15min (per window average, minimum, maximum, count), stunde (hour) or
    tag (day) (plus consumption). Averages are time-weighted (the last value holds until the next; state 0/1: share on).
    punkte (10 to 5000): the whole range condensed to that many windows, as in the user interface.
    At most 5000 rows: if there are more, the newest are returned, plus abgeschnitten=true, anzahl_gesamt and a hint.
    von/bis: ISO time (without time zone = Berlin time); default: last 24 hours.
    vergleich (comparison): vortag, vorwoche, vormonat or vorjahr (previous day, week, month, year) additionally returns the same
    range at the same calendar position before (same resolution) under vergleich, each value with its real zeit and
    zeit_im_zeitraum (its position in the queried range), DST-safe in the time zone of the installation."""
    return _lauf(a.werte_abfragen, reihe_id, von or None, bis or None, aufloesung, punkte, vergleich)


def korrelieren(reihe_a: int, reihe_b: int, von: str = "", bis: str = "", takt: str = "5min") -> dict:
    """Pearson correlation of two series at offset 0 and an offset search up to ±6 hours.
    takt 5min (from raw values, default 72 h) or 1h (from hourly metrics, default 14 days).
    Positive offset: series B follows series A. Answer: correlation at 0, best offset, points, metadata."""
    return _lauf(a.korrelieren, reihe_a, reihe_b, von or None, bis or None, takt)


def zeitraeume_vergleichen(reihe_id: int, von1: str, bis1: str, von2: str, bis2: str) -> dict:
    """Compares the metrics (minimum, maximum, average, count, consumption) of one series in two time ranges of equal
    length; difference = time range 2 minus time range 1, absolute and in percent."""
    return _lauf(a.zeitraeume_vergleichen, reihe_id, von1, bis1, von2, bis2)


def auffaelligkeiten_finden(reihe_id: int, von: str = "", bis: str = "") -> dict:
    """Finds anomalies: deviations (robust z-score against the same hour of the day over the last four weeks),
    gaps (inside, at the start and up to now for silent series; the threshold adapts to the usual interval of the series)
    and jumps. Default: last 7 days."""
    return _lauf(a.auffaelligkeiten_finden, reihe_id, von or None, bis or None)


def kosten_berechnen(reihen: list[int] | None = None, von: str = "", bis: str = "", raster: str = "tag",
                     vergleich: str = "") -> dict:
    """Consumption and cost of meters (read only). reihen: series IDs (empty = all meters with a price); von/bis ISO time
    (without time zone = time zone of the installation; default last 24 hours); raster: stunde, tag, woche (from Monday), monat, jahr.
    Per series and section: verbrauch (sum of increments), kosten (direction bezug) or ertrag (direction erzeugung, e.g.
    PV feed-in) in euros, unrounded; sums with anzeige (commercially rounded to cents). Price fixed or from a price series
    (per hour the average of the price values that arrived in that hour, never forecast prices); hours without a price value
    appear as verbrauch_ohne_preis. vergleich (vortag, vorwoche, vormonat, vorjahr): additionally kennzahlen for today, week,
    month, year up to now against the section of equal length before it."""
    from . import kosten

    def fn(c):
        ids = list(reihen or []) or kosten.preis_reihen(c)
        if not ids:
            raise a.Eingabefehler(T("kosten_keine_reihe"))
        erg = kosten.rechnen(c, ids, von or None, bis or None, raster)
        if vergleich:
            erg["kennzahlen"] = kosten.kennzahlen(c, vergleich, ids)["perioden"]
        return erg
    return _lauf(fn)


WERKZEUGE = (reihen_suchen, werte_abfragen, korrelieren, zeitraeume_vergleichen, auffaelligkeiten_finden, kosten_berechnen)


_LIMIT = None


def _limiter():
    """Eigene Grenze (4 gleichzeitige MCP-Aufrufe), damit der Thread-Pool der /api-Endpunkte frei bleibt."""
    global _LIMIT
    if _LIMIT is None:
        _LIMIT = anyio.CapacityLimiter(4)
    return _LIMIT


def _async(f):
    """Gleiche Signatur und Beschreibung, aber im Thread ausgeführt: Datenbank und Rechnung blockieren
    die Ereignisschleife nicht; gleichzeitig höchstens 4 MCP-Aufrufe."""
    @functools.wraps(f)
    async def w(*args, **kw):
        return await anyio.to_thread.run_sync(functools.partial(f, *args, **kw), limiter=_limiter())
    return w


def http_app():
    """Neue ASGI-App mit eigenem Server (der Sitzungsverwalter läuft nur einmal je Instanz); Pfad /mcp,
    zustandslos, JSON-Antworten. Ohne Zugangsschlüssel (METR_MCP_NO_TOKEN) bleibt der Host-Schutz an und lässt nur
    die Hosts aus METR_MCP_HOSTS, der METR_BASE_URL und Loopback zu. Mit Schlüssel prüft die App den Schlüssel vor jedem
    Aufruf (app/api/main.py); der Host-Schutz ist dann aus, weil Nutzer den MCP unter beliebiger Adresse erreichen."""
    from mcp.server.transport_security import TransportSecuritySettings
    from . import konfig
    server = MCPServer(__import__("app.texte", fromlist=["PRODUKT"]).PRODUKT, instructions=ANLEITUNG)
    from . import mcp_schreiben
    for f in WERKZEUGE + mcp_schreiben.WERKZEUGE:
        server.tool()(_async(f))
    for f in mcp_schreiben.WERKZEUGE_ASYNC:   # wartet selbst asynchron, belegt keinen Thread
        server.tool()(f)
    if konfig.mcp_ohne_token():
        hosts = konfig.mcp_hosts()
        sicherheit = TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=hosts,
            allowed_origins=[f"{s}://{h}" for h in hosts for s in ("http", "https")])
    else:
        sicherheit = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return server.streamable_http_app(
        streamable_http_path="/mcp", json_response=True, stateless_http=True, transport_security=sicherheit)
