"""Verbrauch und Kosten von Zählern. Die Rechnung läuft in der Datenbank und ist reproduzierbar:

- Verbrauch einer Stunde = Summe der Zuwächse (delta) des Zählers in dieser Stunde (kennzahl_stunde.verbrauch).
  Rücksetzungen (Tageszähler um Mitternacht) und Ausreißer behandelt schon die Plausibilitätsprüfung
  (collector/wert.zaehler_schritt); ein Zuwachs gehört zu der Stunde, in der der neue Zählerstand ankam.
- Preis einer Stunde: fest (preis_fest, Euro je Einheit des Zählers) oder aus einer Preisreihe. Aus einer Preisreihe gilt
  das Mittel der Preiswerte, die in genau dieser Stunde ankamen (kennzahl_stunde.mittel_werte). Eine Preisreihe wie
  relprices/0/total meldet den Preis der laufenden Stunde; ein Wert gilt daher nur für die Stunde, in der er ankam.
  Vorschau-Preise (relprices/1, 2, …) und Werte anderer Stunden zählen nie, auch nicht rückwirkend. Kam in einer Stunde
  kein Preiswert, bleiben ihre Kosten offen (verbrauch_ohne_preis, stunden_ohne_preis) statt einen fremden Preis anzunehmen.
- Betrag einer Stunde = Verbrauch × Preis (Preisreihe in Cent: geteilt durch 100). Raster Tag, Woche (ab Montag), Monat
  und Jahr summieren die Stunden in der Zeitzone der Installation.
- Richtung bezug: der Betrag sind Kosten; Richtung erzeugung (Erzeugung oder Einspeisung, z. B. PV): der Betrag ist Ertrag
  zum eigenen Vergütungspreis. netto = Kosten minus Ertrag. Währung immer Euro.
- Annahme zur Einheit einer Preisreihe: Viele Stromtarif-Quellen senden den Bruttopreis (Energie plus Steuern und Abgaben)
  für die laufende Stunde in Cent je kWh (z. B. 46), andere in Euro je kWh (z. B. 0,46). Daher ist der Standard für
  preis_einheit ct; wählbar ist eur, falls die Quelle Euro sendet. Gemeint ist immer die Preisreihe der laufenden Stunde.
- Keine Rundung in der Rechnung. Kaufmännisch auf Cent gerundet wird nur für die Anzeige (anzeige()).
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

import psycopg

from .auswertung import Eingabefehler, zeit_lesen
from .texte import t as T
from .collector import wert as w
from .zeit import ZONE, berlin

log = logging.getLogger("mqtt-statistik.kosten")
RASTER = ("stunde", "tag", "woche", "monat", "jahr")
_PG = {"stunde": "hour", "tag": "day", "woche": "week", "monat": "month", "jahr": "year"}
MAX_TAGE = 3700            # zehn Jahre Stundenkennzahlen je Abfrage
MAX_REIHEN = 40
WAEHRUNG = "EUR"

_REIHE_SQL = ("SELECT id, name, einheit, art, typ, richtung, preis_art, preis_fest, preis_reihe, preis_einheit, topic, feld "
              "FROM reihe WHERE id = ANY(%s)")


def anzeige(betrag: float | None) -> str | None:
    """Euro-Betrag kaufmännisch auf Cent gerundet (0,005 aufwärts, negativ spiegelbildlich), deutsches Format."""
    if betrag is None:
        return None
    d = Decimal(repr(float(betrag))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if d == 0:
        d = Decimal("0.00")
    ganz, _, rest = f"{abs(d):.2f}".partition(".")
    gruppen = []
    while len(ganz) > 3:
        gruppen.insert(0, ganz[-3:])
        ganz = ganz[:-3]
    gruppen.insert(0, ganz)
    return ("−" if d < 0 else "") + ".".join(gruppen) + "," + rest + " €"


def _einstellung(row) -> dict:
    rid, name, einheit, art, typ, richtung, p_art, p_fest, p_reihe, p_einheit, topic, feld = row
    preis = {"art": p_art}
    if p_art == "fest":
        preis.update({"betrag_eur": p_fest, "je": einheit or "Einheit"})
    elif p_art == "reihe":
        preis.update({"reihe_id": p_reihe, "einheit": "ct" if p_einheit == "ct" else "eur",
                      "faktor_eur": 0.01 if p_einheit == "ct" else 1.0})
    return {"id": rid, "name": name, "einheit": einheit, "art": art, "typ": typ, "richtung": richtung,
            "topic": topic, "feld": feld, "preis": preis}


def einstellungen(c, ids: list[int]) -> dict[int, dict]:
    return {r[0]: _einstellung(r) for r in c.execute(_REIHE_SQL, (list(ids),)).fetchall()}


def _preis_parameter(e: dict) -> dict:
    p = e["preis"]
    if p["art"] == "fest" and p.get("betrag_eur") is not None:
        return {"part": "fest", "fest": float(p["betrag_eur"]), "pr": None, "faktor": 1.0}
    if p["art"] == "reihe" and p.get("reihe_id"):
        return {"part": "reihe", "fest": None, "pr": int(p["reihe_id"]), "faktor": float(p["faktor_eur"])}
    return {"part": "ohne", "fest": None, "pr": None, "faktor": 1.0}


# Eine Abfrage je Reihe: Stunden der Reihe, Preis derselben Stunde (fest oder Mittel der Preiswerte dieser Stunde),
# dann je Raster summiert. mittel: zeitgewichtetes Mittel (für Momentwerte als Balken).
_ZEILEN_SQL = """
WITH s AS (
  SELECT bucket, verbrauch, integral, abdeckung FROM kennzahl_stunde
   WHERE reihe_id = %(r)s AND bucket >= %(v)s AND bucket < %(b)s),
p AS (
  SELECT bucket, mittel_werte AS preis FROM kennzahl_stunde
   WHERE reihe_id = %(pr)s AND bucket >= %(v)s AND bucket < %(b)s),
x AS (
  SELECT s.bucket, s.verbrauch, s.integral, s.abdeckung,
         CASE %(part)s WHEN 'fest' THEN %(fest)s::float8 WHEN 'reihe' THEN p.preis * %(faktor)s::float8 END AS preis
    FROM s LEFT JOIN p ON p.bucket = s.bucket)
SELECT CASE WHEN %(raster)s = 'stunde' THEN bucket
            ELSE date_trunc(%(pg)s, bucket AT TIME ZONE %(z)s) AT TIME ZONE %(z)s END AS t,
       sum(verbrauch) AS verbrauch,
       sum(verbrauch * preis) AS betrag,
       COALESCE(sum(verbrauch) FILTER (WHERE preis IS NULL AND verbrauch > 0), 0) AS ohne_preis,
       count(*) FILTER (WHERE preis IS NULL AND verbrauch > 0) AS stunden_ohne_preis,
       sum(integral) / NULLIF(sum(abdeckung), 0) AS mittel,
       min(preis) AS preis_min, max(preis) AS preis_max, count(*) AS stunden
  FROM x GROUP BY 1 ORDER BY 1
"""


# Momentwerte als Balken: zeitgewichtetes Mittel je Abschnitt (ab Raster Tag aus den Tageskennzahlen: der letzte Wert gilt
# bis zum nächsten, auch über Stunden ohne Wert).
_MITTEL_SQL = """
SELECT CASE WHEN %(raster)s = 'stunde' THEN bucket
            ELSE date_trunc(%(pg)s, bucket AT TIME ZONE %(z)s) AT TIME ZONE %(z)s END AS t,
       NULL::float8, NULL::float8, 0::float8, 0::bigint, sum(integral) / NULLIF(sum(abdeckung), 0),
       NULL::float8, NULL::float8, count(*)
  FROM {tab} WHERE reihe_id = %(r)s AND bucket >= %(v)s AND bucket < %(b)s GROUP BY 1 ORDER BY 1
"""


def zeilen(c, e: dict, v: datetime, b: datetime, raster: str) -> list[tuple]:
    """Je Rasterabschnitt (Beginn als timestamptz): verbrauch, betrag, ohne_preis, stunden_ohne_preis, mittel,
    preis_min, preis_max (Euro je Einheit), stunden. Momentwerte: nur mittel."""
    if e["art"] != "zaehler":
        tab = "kennzahl_stunde" if raster == "stunde" else "kennzahl_tag"
        return c.execute(_MITTEL_SQL.format(tab=tab), {"r": e["id"], "v": v, "b": b, "raster": raster, "pg": _PG[raster], "z": ZONE}).fetchall()
    return c.execute(_ZEILEN_SQL, {"r": e["id"], "v": v, "b": b, "raster": raster, "pg": _PG[raster], "z": ZONE,
                                   **_preis_parameter(e)}).fetchall()


def _zeitraum(von, bis) -> tuple[datetime, datetime]:
    jetzt = datetime.now(timezone.utc)
    b = zeit_lesen(bis, jetzt)
    v = zeit_lesen(von, b - timedelta(days=1))
    v = v.replace(minute=0, second=0, microsecond=0)   # stundengenau: ganze Stunden ab Beginn
    if v >= b:
        raise Eingabefehler(T("von_vor_bis"))
    if b - v > timedelta(days=MAX_TAGE):
        raise Eingabefehler(T("zeitraum_lang", n=MAX_TAGE))
    return v, b


def _ids(reihen) -> list[int]:
    if isinstance(reihen, (int, str)):
        reihen = [reihen]
    try:
        ids = list(dict.fromkeys(int(x) for x in (reihen or [])))
    except (TypeError, ValueError):
        raise Eingabefehler(T("reihen_liste"))
    if not 1 <= len(ids) <= MAX_REIHEN:
        raise Eingabefehler(T("reihen_anzahl", max=MAX_REIHEN))
    return ids


def rechnen(c, reihen, von=None, bis=None, raster: str = "tag") -> dict:
    """Verbrauch und Kosten (bzw. Ertrag) je Reihe und Rasterabschnitt im Zeitraum [von, bis), dazu Summen."""
    if raster not in RASTER:
        raise Eingabefehler("raster: " + ", ".join(RASTER))
    ids = _ids(reihen)
    v, b = _zeitraum(von, bis)
    cfg = einstellungen(c, ids)
    fehlt = [i for i in ids if i not in cfg]
    if fehlt:
        raise Eingabefehler(T("reihen_fehlen", fehlt=fehlt))
    aus, kosten, ertrag, offen = [], 0.0, 0.0, False
    for rid in ids:
        e = cfg[rid]
        rows = zeilen(c, e, v, b, raster)
        mit_preis = _preis_parameter(e)["part"] != "ohne" and e["art"] == "zaehler"
        feld = "ertrag" if e["richtung"] == "erzeugung" else "kosten"
        z = []
        for t, verb, betrag, ohne, n_ohne, mittel, pmin, pmax, n in rows:
            eintrag = {"zeit": berlin(t), "verbrauch": verb, feld: betrag if mit_preis else None,
                       "stunden": n, "preis_min": pmin, "preis_max": pmax}
            if e["art"] != "zaehler":
                eintrag["mittel"] = mittel
            if mit_preis and n_ohne:
                eintrag.update({"verbrauch_ohne_preis": ohne, "stunden_ohne_preis": n_ohne})
            z.append(eintrag)
        s_verb = sum(r[1] or 0.0 for r in rows) if e["art"] == "zaehler" else None
        s_betrag = sum(r[2] or 0.0 for r in rows) if mit_preis else None
        s_ohne = sum(r[3] or 0.0 for r in rows)
        s_n_ohne = sum(r[4] or 0 for r in rows)
        if s_betrag is not None:
            if feld == "kosten":
                kosten += s_betrag
            else:
                ertrag += s_betrag
            offen = offen or s_n_ohne > 0
        summe = {"verbrauch": s_verb, feld: s_betrag, "anzeige": anzeige(s_betrag)}
        if mit_preis:
            summe.update({"verbrauch_ohne_preis": s_ohne, "stunden_ohne_preis": s_n_ohne})
        aus.append({"reihe": {k: e[k] for k in ("id", "name", "einheit", "art", "topic", "feld")},
                    "richtung": e["richtung"], "preis": e["preis"], "zeilen": z, "summe": summe})
    erg = {"zeitzone": ZONE, "von": berlin(v), "bis": berlin(b), "raster": raster, "waehrung": WAEHRUNG,
           "reihen": aus,
           "summe": {"kosten": kosten, "ertrag": ertrag, "netto": kosten - ertrag,
                     "anzeige": {"kosten": anzeige(kosten), "ertrag": anzeige(ertrag), "netto": anzeige(kosten - ertrag)}},
           "regel": T("kosten_regel")}
    if offen:
        erg["hinweis"] = T("kosten_hinweis_luecke")
    if not any(_preis_parameter(cfg[i])["part"] != "ohne" and cfg[i]["art"] == "zaehler" for i in ids):
        erg["hinweis"] = T("kosten_hinweis_kein_preis")
    return erg


# ---------- Kennzahlen: heute, Woche, Monat, Jahr mit Vergleich ----------
PERIODEN = ("heute", "woche", "monat", "jahr")
_PERIODE_PG = {"heute": "day", "woche": "week", "monat": "month", "jahr": "year"}
VERGLEICHE = ("vortag", "vorwoche", "vormonat", "vorjahr")
_RUECK = ("1 day", "7 days", "1 month", "1 year")   # Rang 0 bis 3, wie PERIODEN und VERGLEICHE


def vergleich_fuer(periode: str, vergleich: str) -> str:
    """Rücksprung für den Vergleich einer Periode: der gewählte Vergleich, mindestens aber die Periode selbst
    (Monat gegen Vortag ergäbe fast denselben Zeitraum: dann gilt der Vormonat)."""
    return _RUECK[max(PERIODEN.index(periode), VERGLEICHE.index(vergleich))]


def preis_reihen(c) -> list[int]:
    return [r[0] for r in c.execute("SELECT id FROM reihe WHERE art='zaehler' AND (preis_art='fest' AND preis_fest IS NOT NULL "
                                    "OR preis_art='reihe' AND preis_reihe IS NOT NULL) ORDER BY id")]


def kennzahlen(c, vergleich: str = "vortag", reihen=None) -> dict:
    """Kosten, Ertrag und netto für heute, diese Woche (ab Montag), diesen Monat und dieses Jahr bis jetzt, je mit dem
    gleich langen Abschnitt davor laut Vergleich (gleiche Wanduhrzeit in der Zeitzone der Installation)."""
    if vergleich not in VERGLEICHE:
        raise Eingabefehler("vergleich: " + ", ".join(VERGLEICHE))
    ids = _ids(reihen) if reihen else preis_reihen(c)
    cfg = einstellungen(c, ids) if ids else {}
    perioden = []
    for p in PERIODEN:
        rueck = vergleich_fuer(p, vergleich)
        a, e, va, ve = c.execute(
            "SELECT date_trunc(%(e)s, now() AT TIME ZONE %(z)s) AT TIME ZONE %(z)s, now(), "
            "(date_trunc(%(e)s, now() AT TIME ZONE %(z)s) - %(r)s::interval) AT TIME ZONE %(z)s, "
            "((now() AT TIME ZONE %(z)s) - %(r)s::interval) AT TIME ZONE %(z)s",
            {"e": _PERIODE_PG[p], "z": ZONE, "r": rueck}).fetchone()
        jetzt_teil, vor_teil = _summen(c, cfg, a, e), _summen(c, cfg, va, ve)
        perioden.append({"periode": p, "von": berlin(a), "bis": berlin(e), **jetzt_teil,
                         "vergleich": {"von": berlin(va), "bis": berlin(ve), "rueck": rueck, **vor_teil},
                         "differenz_netto": jetzt_teil["netto"] - vor_teil["netto"]})
    return {"zeitzone": ZONE, "waehrung": WAEHRUNG, "vergleich": vergleich, "reihen": ids, "perioden": perioden,
            "regel": T("kosten_regel_kennzahlen") + T("kosten_regel")}


def _summen(c, cfg: dict, v: datetime, b: datetime) -> dict:
    kosten = ertrag = ohne = 0.0
    je = {}
    for rid, e in cfg.items():
        if _preis_parameter(e)["part"] == "ohne" or e["art"] != "zaehler":
            continue
        rows = zeilen(c, e, v, b, "jahr")
        betrag = sum(r[2] or 0.0 for r in rows)
        ohne += sum(r[4] or 0 for r in rows)
        je[str(rid)] = betrag
        if e["richtung"] == "erzeugung":
            ertrag += betrag
        else:
            kosten += betrag
    return {"kosten": kosten, "ertrag": ertrag, "netto": kosten - ertrag, "je_reihe": je, "stunden_ohne_preis": int(ohne)}


# ---------- Zuwächse neu rechnen, wenn sich die Art ändert ----------
def zaehler_neu_rechnen(c, reihe_id: int) -> dict:
    """Setzt delta aller vorhandenen Rohwerte passend zur Art der Reihe: Zähler wie im Collector (zaehler_schritt mit
    Rücksetzung, Ausreißer und max_sprung; ein verworfener Ausreißer bleibt als Rohwert, zählt aber nichts), Momentwert
    ohne delta. Gibt die Zahl geänderter Werte und den frühesten geänderten Zeitpunkt zurück."""
    r = c.execute("SELECT art, max_sprung FROM reihe WHERE id=%s", (reihe_id,)).fetchone()
    if not r:
        raise Eingabefehler(T("reihe_unbekannt", rid=reihe_id))
    art, max_sprung = r
    if art != "zaehler":
        x = c.execute("UPDATE messwert SET delta = NULL WHERE reihe_id=%s AND delta IS NOT NULL RETURNING zeit",
                      (reihe_id,)).fetchall()
        return {"geaendert": len(x), "ab": min((z for (z,) in x), default=None)}
    rows = c.execute("SELECT zeit, wert FROM messwert WHERE reihe_id=%s ORDER BY zeit", (reihe_id,)).fetchall()
    zustand: dict = {"vor": None, "verdacht": None}
    delta: dict = {}
    for zeit, wert in rows:
        raus, _ = w.zaehler_schritt(zustand, zeit, float(wert), max_sprung)
        for zt, _wt, d in raus:
            delta[zt] = d
    zeiten = [z for z, _ in rows]
    werte = [delta.get(z, 0.0) if i else None for i, z in enumerate(zeiten)]
    x = c.execute("UPDATE messwert m SET delta = u.d FROM unnest(%s::timestamptz[], %s::float8[]) AS u(z, d) "
                  "WHERE m.reihe_id = %s AND m.zeit = u.z AND m.delta IS DISTINCT FROM u.d RETURNING m.zeit",
                  (zeiten, werte, reihe_id)).fetchall()
    return {"geaendert": len(x), "ab": min((z for (z,) in x), default=None)}


def kennzahlen_auffrischen(c, ab: datetime) -> None:
    """Stunden- und Tageskennzahlen ab `ab` neu rechnen (Verbrauch nach geänderten Zuwächsen). Nur Abschnitte, deren
    Rohwerte vollständig vorhanden sind (nach der Aufbewahrung gelöschte Rohwerte ließen sonst Kennzahlen schrumpfen)."""
    # Hat die Aufbewahrung schon Rohwerte gelöscht (Kennzahlen reichen weiter zurück als die Rohwerte), beginnt das Fenster
    # erst am ersten vollständigen Abschnitt nach dem ältesten Rohwert; sonst am Abschnitt, in dem `ab` liegt.
    geloescht = c.execute("SELECT EXISTS (SELECT 1 FROM kennzahl_stunde WHERE bucket < (SELECT min(zeit) FROM messwert))").fetchone()[0]
    for view, breite in (("kennzahl_stunde", "1 hour"), ("kennzahl_tag", "1 day")):
        start = c.execute(
            "WITH g AS (SELECT min(zeit) AS g FROM messwert), "
            "b AS (SELECT time_bucket(%(br)s::interval, g, %(z)s) AS b, g FROM g) "
            "SELECT CASE WHEN NOT %(gel)s THEN time_bucket(%(br)s::interval, %(ab)s::timestamptz, %(z)s) "
            "ELSE greatest(time_bucket(%(br)s::interval, %(ab)s::timestamptz, %(z)s), "
            "  CASE WHEN b = g THEN b ELSE ((b AT TIME ZONE %(z)s) + %(br)s::interval) AT TIME ZONE %(z)s END) END FROM b",
            {"br": breite, "ab": ab, "z": ZONE, "gel": geloescht}).fetchone()[0]
        if start is None or start + timedelta(hours=1 if breite == "1 hour" else 23) > datetime.now(timezone.utc):
            continue   # nichts Abgeschlossenes zu rechnen; die laufende Stunde rechnet die Echtzeit-Abfrage
        for versuch in range(10):   # ein Timescale-Hintergrundjob kann gleichzeitig sperren
            try:
                c.execute(f"CALL refresh_continuous_aggregate('{view}', %s::timestamptz, now())", (start,))
                break
            except (psycopg.errors.LockNotAvailable, psycopg.errors.InternalError_):
                if versuch == 9:
                    raise
                time.sleep(2)
            except psycopg.errors.InvalidParameterValue:
                break   # Fenster kleiner als ein Abschnitt


def art_geaendert(reihe_id: int, verbinden, warten: bool = False) -> threading.Thread | None:
    """Nach einem Wechsel der Art: Zuwächse neu rechnen und Kennzahlen auffrischen. Läuft im Hintergrund (bei langen
    Reihen dauert es Sekunden); warten=True wartet darauf (Tests, MCP)."""
    def lauf():
        try:
            with verbinden() as c:
                erg = zaehler_neu_rechnen(c, reihe_id)
                if erg["ab"] is not None:
                    kennzahlen_auffrischen(c, erg["ab"])
        except psycopg.Error as e:   # die Richtlinie frischt später auf (bis 80 Tage zurück); Zuwächse fehlen dann noch
            log.warning("Zuwächse der Reihe %s nicht neu gerechnet: %s", reihe_id, type(e).__name__)
    t = threading.Thread(target=lauf, daemon=True, name=f"art-{reihe_id}")
    t.start()
    if warten:
        t.join(120)
    return t
