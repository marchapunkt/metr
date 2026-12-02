#!/usr/bin/env python3
"""Hilfsskript für web/dev/screenshots.mjs: bereitet die Test-Datenbank vor und füllt sie mit neutralen Beispieldaten.

Aufruf (aus dem Projektordner, mit der Python-Umgebung der Tests):
  python web/dev/screenshots-daten.py init      --db <URL> --schluessel <Datei>
  python web/dev/screenshots-daten.py befuellen --db <URL> --api <URL> --mqtt <host:port>
`init` setzt das Schema der Wegwerf-Datenbank neu auf und legt den Schlüssel an (nie gegen eine echte Datenbank aufrufen).
`befuellen` legt Broker, Reihen, fünfzehn Tage Verlauf, Preisreihe, zwei Dashboards an und schreibt die letzten Werte
als JSON auf die Standardausgabe (damit die Live-Nachrichten dort anschließen).
Alle Namen, Topics und Adressen sind erfunden (Beispieladressen nur aus 192.0.2.0/24).
"""
import argparse
import json
import math
import os
import pathlib
import random
import sys
from datetime import datetime, timedelta, timezone

PROJEKT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJEKT))

TAGE = 15   # 7 Tage sichtbar plus Vorwoche für den Vergleich


def glatt(t, periode_h, phase_h=0.0):
    return math.sin((t.timestamp() / 3600 - phase_h) / periode_h * 2 * math.pi)


def tageszeit(t_lokal_h, spitze, breite):
    """Glockenkurve um die Stunde `spitze` (0..1)."""
    d = min(abs(t_lokal_h - spitze), 24 - abs(t_lokal_h - spitze))
    return math.exp(-(d / breite) ** 2)


def verlauf(ende, schritt_min):
    n = TAGE * 24 * 60 // schritt_min
    return [ende - timedelta(minutes=k * schritt_min) for k in range(n, -1, -1)]


def lokal_h(t):
    from zoneinfo import ZoneInfo
    l = t.astimezone(ZoneInfo("Europe/Berlin"))
    return l.hour + l.minute / 60


def tag_index(t, ende):
    return int((ende - t).total_seconds() // 86400)


def erzeuge(ende):
    """Alle Reihen als Liste von (zeit, wert, delta)."""
    zufall = random.Random(42)
    wetter = [zufall.uniform(-3, 3) for _ in range(TAGE + 2)]            # Tagesversatz der Außentemperatur
    wolken = [0.9, 0.25, 0.8, 1.0, 0.5, 0.95, 0.7, 0.85, 0.6]              # Sonnenanteil je Tag

    # Außentemperatur: 10-Minuten-Raster
    aussen, wohnzimmer, solar, wp = [], [], [], []
    for t in verlauf(ende, 10):
        h, i = lokal_h(t), tag_index(t, ende)
        aussen.append((t, round(5 + wetter[i] + 5.5 * tageszeit(h, 15, 6) - 2 + 0.3 * glatt(t, 1.7), 2), None))
        # Wohnzimmer: Heizung hält 20 bis 22 Grad, abends etwas wärmer, Sonne am Nachmittag
        wohnzimmer.append((t, round(20.4 + 0.9 * tageszeit(h, 19, 3.5) + 0.5 * tageszeit(h, 14, 3) + 0.12 * glatt(t, 0.9), 2), None))
        sonne = max(0.0, math.sin((h - 7.5) / 9.5 * math.pi)) if 7.5 < h < 17 else 0.0
        solar.append((t, round(max(0.0, 4200 * sonne ** 1.3 * wolken[i % len(wolken)] * (1 + 0.1 * glatt(t, 0.6))), 0), None))
        # Wärmepumpe: Taktbetrieb, morgens und abends stärker, bei Kälte mehr
        last = 0.25 + 0.55 * tageszeit(h, 6.5, 2.2) + 0.45 * tageszeit(h, 19, 3) + 0.04 * max(0, 8 - wetter[i])
        an = glatt(t, 1.1) > 0.9 - 1.4 * last
        wp.append((t, round(1200 + 700 * last + 80 * glatt(t, 0.4), 0) if an else round(35 + 6 * glatt(t, 0.3), 0), None))

    # Zähler stündlich (Verbrauch in kWh je Stunde = Wärmepumpe plus Grundlast)
    wp_stunde = {}
    for t, w, _ in wp:
        wp_stunde.setdefault(t.replace(minute=0, second=0, microsecond=0), []).append(w)
    zaehler, stand, erster = [], 14230.0, True
    for t in [ende.replace(minute=0, second=0, microsecond=0) - timedelta(hours=k) for k in range(TAGE * 24, -1, -1)]:
        h = lokal_h(t)
        verbrauch = 0.18 + 0.35 * tageszeit(h, 19, 3) + 0.15 * tageszeit(h, 7, 1.5) + sum(wp_stunde.get(t, [60])) / len(wp_stunde.get(t, [60])) / 1000
        verbrauch = round(verbrauch + 0.03 * glatt(t, 3), 3)
        stand = round(stand + verbrauch, 3)
        zaehler.append((t, stand, None if erster else verbrauch))
        erster = False

    # Preisreihe: ct je kWh, stündlich, Abendspitze, täglich etwas anders
    preis = []
    for t in [ende.replace(minute=0, second=0, microsecond=0) - timedelta(hours=k) for k in range(TAGE * 24, -1, -1)]:
        h, i = lokal_h(t), tag_index(t, ende)
        preis.append((t, round(27 + 4 * wetter[i] / 3 + 7 * tageszeit(h, 18.5, 2.5) - 4 * tageszeit(h, 13, 2.5), 2), None))
    return {"outdoor": aussen, "living": wohnzimmer, "solar": solar, "hp": wp, "meter": zaehler, "price": preis}


REIHEN = [
    # schluessel, topic, name, einheit, art, raum, tags
    ("living", "home/living-room/temperature", "Living room temperature", "°C", "momentwert", "Living room", ["climate"]),
    ("hp", "home/heat-pump/power", "Heat pump power", "W", "momentwert", "Utility room", ["heating", "energy"]),
    ("meter", "home/meter/energy", "Energy meter", "kWh", "zaehler", "Utility room", ["energy"]),
    ("outdoor", "home/outdoor/temperature", "Outdoor temperature", "°C", "momentwert", "Outdoors", ["climate"]),
    ("solar", "home/solar/power", "Solar generation", "W", "momentwert", "Roof", ["energy"]),
    ("price", "home/tariff/price", "Electricity price", "ct", "momentwert", "Utility room", ["energy"]),
]
# weitere Topics nur für den Topic-Baum (ohne Reihe), werden live veröffentlicht
BAUM_TOPICS = ["home/living-room/humidity", "home/bedroom/temperature", "home/bedroom/humidity", "home/kitchen/temperature",
               "home/heat-pump/state", "home/heat-pump/flow-temperature", "home/meter/voltage", "home/meter/power",
               "home/outdoor/humidity", "home/outdoor/wind-speed", "home/solar/energy-today", "home/garden/soil-moisture"]


def init(a):
    os.environ["METR_DB_URL"] = a.db
    from app import db, geheim
    db.zuruecksetzen()
    db.anwenden()
    if not pathlib.Path(a.schluessel).exists():
        geheim.neu(a.schluessel)
    print("init ok")


def befuellen(a):
    import httpx
    import psycopg
    api = httpx.Client(base_url=a.api, timeout=30)
    host, port = a.mqtt.split(":")
    b = api.post("/api/broker", json={"name": "Home broker", "host": host, "port": int(port)})
    b.raise_for_status()
    bid = b.json()["id"]
    ende = datetime.now(timezone.utc) - timedelta(minutes=2)
    daten = erzeuge(ende)
    ids = {}
    for k, topic, name, einheit, art, raum, tags in REIHEN:
        r = api.post("/api/auswahl", json={"broker_id": bid, "muster": topic, "feld": "", "art": art})
        r.raise_for_status()
        rid = r.json()["reihe_id"]
        api.patch(f"/api/reihen/{rid}", json={"name": name, "einheit": einheit, "art": art, "raum": raum, "tags": tags,
                                                "beschreibung": ""}).raise_for_status()
        ids[k] = rid
    # Zähler: Bezug, Preis aus der Preisreihe (Cent je kWh)
    api.patch(f"/api/reihen/{ids['meter']}", json={"richtung": "bezug", "preis_art": "reihe", "preis_reihe": ids["price"],
                                                    "preis_einheit": "ct"}).raise_for_status()
    with psycopg.connect(a.db, autocommit=True) as c:
        c.execute("SET session_replication_role = replica")           # ohne Zeilen-Trigger (schnell), Vorgänger danach mengenbasiert
        for k, punkte in daten.items():
            c.cursor().executemany("INSERT INTO messwert (reihe_id, zeit, wert, delta) VALUES (%s,%s,%s,%s)",
                                   [(ids[k], z, w, d) for z, w, d in punkte])
        c.execute("SET session_replication_role = DEFAULT")
        alle = list(ids.values())
        c.execute("UPDATE messwert m SET vorher_wert = x.pw, vorher_zeit = x.pz FROM (SELECT reihe_id, zeit, lag(wert) OVER w AS pw, "
                  "lag(zeit) OVER w AS pz FROM messwert WHERE reihe_id = ANY(%s) WINDOW w AS (PARTITION BY reihe_id ORDER BY zeit)) x "
                  "WHERE m.reihe_id = x.reihe_id AND m.zeit = x.zeit AND m.reihe_id = ANY(%s) AND m.vorher_zeit IS DISTINCT FROM x.pz",
                  (alle, alle))
        for v in ("kennzahl_stunde", "kennzahl_tag"):
            c.execute(f"CALL refresh_continuous_aggregate('{v}', NULL, now() - interval '1 hour')")
    # Dashboards (Namen und Titel englisch)
    for d in api.get("/api/dashboards").json():
        api.delete(f"/api/dashboards/{d['id']}")
    f = lambda k, i, art=None, achse="auto", glatt=False: {"reiheId": str(ids[k]), "farbe": f"var(--diagramm-{i})", "achse": achse,  # noqa: E731
                                                       "glatt": glatt, **({"art": art} if art else {})}
    api.post("/api/dashboards", json={"name": "Home", "layout": {
        "kennzahlen": [str(ids[k]) for k in ("living", "hp", "outdoor", "solar")],
        "kacheln": [
            {"id": "k1", "titel": "Temperatures", "breit": True, "vergleich": False, "reihen": [f("living", 1, glatt=True), f("outdoor", 2, glatt=True)]},
            {"id": "k2", "titel": "Heat pump and solar power", "breit": True, "vergleich": False, "reihen": [f("hp", 3), f("solar", 4)]},
            {"id": "k3", "titel": "Energy consumption", "breit": False, "vergleich": False, "reihen": [f("meter", 5, "verbrauch")]},
            {"id": "k4", "titel": "Energy cost", "breit": False, "vergleich": False, "reihen": [f("meter", 6, "kosten")]},
        ]}}).raise_for_status()
    api.post("/api/dashboards", json={"name": "Comparison", "layout": {
        "kennzahlen": [str(ids[k]) for k in ("outdoor", "living", "hp")],
        "kacheln": [
            {"id": "k5", "titel": "Heat pump power", "breit": True, "vergleich": True, "reihen": [f("hp", 3, glatt=True)]},
            {"id": "k6", "titel": "Outdoor temperature", "breit": True, "vergleich": True, "reihen": [f("outdoor", 2, glatt=True)]},
        ]}}).raise_for_status()
    letzte = {k: punkte[-1][1] for k, punkte in daten.items()}
    print(json.dumps({"broker": bid, "ids": ids, "letzte": letzte, "baum": BAUM_TOPICS,
                      "topics": {k: t for k, t, *_ in REIHEN}}))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("befehl", choices=["init", "befuellen"])
    p.add_argument("--db", required=True)
    p.add_argument("--schluessel")
    p.add_argument("--api")
    p.add_argument("--mqtt")
    a = p.parse_args()
    init(a) if a.befehl == "init" else befuellen(a)
