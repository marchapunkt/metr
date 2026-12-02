"""Oberflächen-API (Dashboards, Live-Strom, CSV, Übersicht, Aufbewahrung) und die Bedienmuster im Browser
gegen einen echten Stack (Test-Datenbank, Test-Broker, Collector, API mit ausgelieferter Oberfläche)."""
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx
import paho.mqtt.client as mqtt
import psycopg
import pytest

from conftest import (DB_URL, MQTT, MQTT_HOST, MQTT_PORT, PROJEKT, WRAPPER, bereit, broker_anlegen, freier_port,
                      sql, verbunden, warte)

WEB = PROJEKT / "web"


# ---------- Hilfen ----------
def _reihe(api, topic="o/eins", feld="", art="momentwert", name=None):
    b = api.get("/api/broker").json()
    bid = b[0]["id"] if b else broker_anlegen(api)["id"]
    r = api.post("/api/auswahl", json={"broker_id": bid, "muster": topic, "feld": feld, "art": art}).json()
    if name:
        api.patch(f"/api/reihen/{r['reihe_id']}", json={"name": name})
    return r["reihe_id"]


def _werte(rid, punkte):
    """punkte: [(zeit, wert, delta)]"""
    import psycopg
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.cursor().executemany("INSERT INTO messwert (reihe_id, zeit, wert, delta) VALUES (%s,%s,%s,%s)",
                               [(rid, z, w, d) for z, w, d in punkte])


def _ohne_aufbewahrung():
    """Die Richtlinie "Rohwerte 90 Tage" (app/schema.sql, add_retention_policy) löscht Rohwerte mit festem Datum, sobald sie
    älter sind; ihr erster Lauf trifft den Test zufällig. Tests mit festen Daten schalten sie in ihrer Wegwerf-Datenbank ab.
    Die Richtlinie selbst prüft test_collector.py (Aufbewahrung)."""
    sql("SELECT remove_retention_policy('messwert', if_exists => true)", fetch=False)


# ---------- Dashboards ----------
def test_dashboards_anlegen_lesen_aendern_loeschen(api):
    assert api.get("/api/dashboards").json() == []
    layout = {"kacheln": [{"id": "k1", "titel": "Ä ö ü", "reihen": [{"reiheId": "7", "farbe": "var(--diagramm-1)"}]}]}
    d = api.post("/api/dashboards", json={"name": "Übersicht", "layout": layout}).json()
    assert d["name"] == "Übersicht" and d["layout"] == layout and d["geaendert"].endswith(("+01:00", "+02:00"))
    assert api.get("/api/dashboards").json()[0]["layout"] == layout
    d2 = api.put(f"/api/dashboards/{d['id']}", json={"name": "Neu", "layout": {"kacheln": []}}).json()
    assert d2["name"] == "Neu" and d2["layout"] == {"kacheln": []}
    assert api.put("/api/dashboards/9999", json={"name": "x", "layout": {}}).status_code == 404
    assert api.post("/api/dashboards", json={"name": "", "layout": {}}).status_code == 422
    assert api.post("/api/dashboards", json={"name": "x", "layout": {"a": "x" * 250_000}}).status_code == 413
    assert api.delete(f"/api/dashboards/{d['id']}").status_code == 204
    assert api.delete(f"/api/dashboards/{d['id']}").status_code == 404
    assert api.get("/api/dashboards").json() == []


# ---------- Kennzahlen: Vergleich zu gestern, Auffälligkeit, Zustand ----------
def test_kennzahlen_vergleich_gestern_auffaellig_zustand_und_layout(api):
    jetzt = datetime.now(timezone.utc)
    auffaellig, ruhig, ohne, zustand = (_reihe(api, topic=f"k/{n}", name=n) for n in ("auffaellig", "ruhig", "ohne", "pumpe"))
    sql("UPDATE reihe SET typ='zustand' WHERE id=%s", (zustand,), fetch=False)
    # sieben Tage Verlauf zur gleichen Uhrzeit: Mittel um 20, kleine Streuung
    tage = [(jetzt - timedelta(days=k), 20.0 + 0.2 * (k % 3), None) for k in range(1, 8)]
    _werte(auffaellig, tage + [(jetzt - timedelta(minutes=2), 25.0, None)])
    _werte(ruhig, tage + [(jetzt - timedelta(minutes=2), 20.1, None)])
    _werte(ohne, [(jetzt - timedelta(minutes=2), 3.0, None)])
    _werte(zustand, [(jetzt - timedelta(hours=3), 0, None), (jetzt - timedelta(hours=2), 1, None), (jetzt - timedelta(hours=1), 1, None)])
    erg = {x["reihe_id"]: x for x in api.get("/api/kennzahlen", params={"reihen": f"{auffaellig},{ruhig},{ohne},{zustand},99999"}).json()}
    assert set(erg) == {auffaellig, ruhig, ohne, zustand}                       # unbekannte Reihe entfällt
    a = erg[auffaellig]
    assert a["wert"] == 25.0 and abs(a["gestern"] - 20.2) < 1e-9 and a["gestern_zeit"].endswith(("+01:00", "+02:00"))
    assert a["auffaellig"] is True and a["z"] > 2 and "Standardabweichungen" in a["grund"]
    assert erg[ruhig]["auffaellig"] is False and erg[ruhig]["gestern"] is not None
    assert erg[ohne]["gestern"] is None and erg[ohne]["auffaellig"] is False    # kein Wert von gestern: keine Differenz
    z = erg[zustand]
    assert z["wert"] == 1 and z["gestern"] is None and z["auffaellig"] is False and z["seit"].endswith(("+01:00", "+02:00"))
    assert abs((datetime.fromisoformat(z["seit"]) - (jetzt - timedelta(hours=2))).total_seconds()) < 5   # seit der letzten Änderung, nicht seit der letzten Messung
    assert api.get("/api/kennzahlen", params={"reihen": "a,b"}).status_code == 422
    # Auswahl und Reihenfolge der Kennzahlen liegen im Layout des Dashboards (Server)
    d = api.post("/api/dashboards", json={"name": "K", "layout": {"kacheln": [], "kennzahlen": [str(zustand), str(auffaellig)]}}).json()
    assert api.get("/api/dashboards").json()[0]["layout"]["kennzahlen"] == [str(zustand), str(auffaellig)]
    api.put(f"/api/dashboards/{d['id']}", json={"name": "K", "layout": {"kacheln": [], "kennzahlen": [str(auffaellig)]}})
    assert api.get("/api/dashboards").json()[0]["layout"]["kennzahlen"] == [str(auffaellig)]


def _kennzahlen_auffrischen():
    """Fortlaufende Aggregate über alles neu rechnen (in der Installation macht das die Richtlinie alle paar Minuten)."""
    for v in ("kennzahl_stunde", "kennzahl_tag"):
        sql(f"CALL refresh_continuous_aggregate('{v}', NULL, now() - interval '1 hour')", fetch=False)


def _langer_verlauf(rids, tage, schritt="1 hour", zustand=False, basis=10.0, jahr=8.0, tag=4.0, ende="2 minutes"):
    """Werte im Abstand `schritt` über `tage` Tage bis vor `ende`, direkt in der Datenbank (schnell auch für 40 Reihen über ein
    Jahr): Jahresgang plus Tagesgang (Zahl) beziehungsweise 0/1 im Wechsel (Zustand: UTC-Stunden 8 bis 13 ein)."""
    wert = ("CASE WHEN extract(hour FROM t AT TIME ZONE 'UTC') BETWEEN 8 AND 13 THEN 1 ELSE 0 END" if zustand else
            f"{float(basis)} + r * 0.1 + {float(jahr)} * sin(extract(epoch FROM t) / 86400 / 365.25 * 2 * pi()) "
            f"+ {float(tag)} * sin(extract(epoch FROM t) / 86400 * 2 * pi())")
    # Ohne die Zeilen-Trigger (Vorgänger je Wert, sonst Minuten für ein Jahr), danach Vorgänger mengenbasiert wie die Migration in schema.sql
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("SET session_replication_role = replica")
        c.execute(f"INSERT INTO messwert (reihe_id, zeit, wert) SELECT r, t, {wert} FROM unnest(%s::int[]) r, "
                  f"generate_series(now() - interval '{int(tage)} days', now() - %s::interval, %s::interval) t",
                  (list(rids), ende, schritt))
        c.execute("SET session_replication_role = DEFAULT")
        c.execute("UPDATE messwert m SET vorher_wert = x.pw, vorher_zeit = x.pz FROM (SELECT reihe_id, zeit, lag(wert) OVER w AS pw, "
                  "lag(zeit) OVER w AS pz FROM messwert WHERE reihe_id = ANY(%s) WINDOW w AS (PARTITION BY reihe_id ORDER BY zeit)) x "
                  "WHERE m.reihe_id = x.reihe_id AND m.zeit = x.zeit AND m.reihe_id = ANY(%s) AND m.vorher_zeit IS DISTINCT FROM x.pz",
                  (list(rids), list(rids)))


def test_werte_mehrerer_reihen_tageskennzahlen_ueber_ein_jahr_schnell(api):
    """Erweiterung Zeiträume: 40 Reihen, 400 Tage stündlich; ein Jahr Tageskennzahlen in einer Abfrage unter 300 ms."""
    _ohne_aufbewahrung()
    rids = [_reihe(api, topic=f"lang/{n}") for n in range(40)]
    _langer_verlauf(rids, 400)
    _kennzahlen_auffrischen()
    bis = datetime.now(timezone.utc)
    von = bis - timedelta(days=365)
    q = {"reihen": ",".join(map(str, rids)), "von": von.isoformat(), "bis": bis.isoformat(), "ebene": "tag"}
    api.get("/api/werte", params=q)   # warm (Verbindung, Pläne)
    dauer = []
    for _ in range(5):
        t0 = time.perf_counter()
        r = api.get("/api/werte", params=q)
        dauer.append(time.perf_counter() - t0)
        assert r.status_code == 200
    d = r.json()
    assert set(d) == {str(x) for x in rids}
    zeilen = d[str(rids[0])]
    assert 365 <= len(zeilen) <= 367 and all(z[0].endswith(("+01:00", "+02:00")) for z in zeilen)
    assert all(lo <= mi <= hi for _, mi, lo, hi in zeilen[1:-1])
    assert max(hi - lo for _, _, lo, hi in zeilen[1:-1]) > 6          # Tagesgang: Band zeigt die Spitzen
    # Tagesgrenze in Berliner Zeit (auch über die Umstellung): jeder Abschnitt beginnt um 0:00 Ortszeit
    assert all(datetime.fromisoformat(z[0]).hour == 0 for z in zeilen)
    print(f"/api/werte 40 Reihen, 365 Tageskennzahlen: Median {sorted(dauer)[2] * 1000:.0f} ms, max {max(dauer) * 1000:.0f} ms")
    assert sorted(dauer)[2] < 0.3, dauer
    # Stundenkennzahlen über 60 Tage (Monat mit Vergleich): auch eine Abfrage
    q2 = {**q, "von": (bis - timedelta(days=60)).isoformat(), "ebene": "stunde", "reihen": ",".join(map(str, rids[:8]))}
    t0 = time.perf_counter()
    h = api.get("/api/werte", params=q2).json()
    print(f"/api/werte 8 Reihen, 60 Tage Stundenkennzahlen: {(time.perf_counter() - t0) * 1000:.0f} ms")
    assert 60 * 24 - 2 <= len(h[str(rids[0])]) <= 60 * 24 + 2
    # Prüfungen: unbekannte Reihe fehlt, falsche Liste, zu viele Reihen, Rohwerte nicht hier
    assert api.get("/api/werte", params={**q, "reihen": f"{rids[0]},99999"}).json().keys() == {str(rids[0])}
    assert api.get("/api/werte", params={**q, "reihen": "a,b"}).status_code == 422
    assert api.get("/api/werte", params={**q, "reihen": ",".join(str(i) for i in range(101))}).status_code == 422
    assert api.get("/api/werte", params={**q, "ebene": "roh"}).status_code == 422
    assert api.get("/api/werte", params={"reihen": rids[0], "ebene": "stunde"}).status_code == 422   # Stunden nur mit Grenzen
    leer = _reihe(api, topic="lang/leer")
    assert api.get("/api/werte", params={**q, "reihen": f"{leer}"}).json() == {str(leer): []}         # bekannte Reihe ohne Werte


def test_werte_zustand_als_anteil_ein_je_stunde(api):
    _ohne_aufbewahrung()
    rid = _reihe(api, topic="lang/pumpe")
    sql("UPDATE reihe SET typ='zustand' WHERE id=%s", (rid,), fetch=False)
    _langer_verlauf([rid], 5, schritt="1 hour", zustand=True)
    _kennzahlen_auffrischen()
    bis = datetime.now(timezone.utc)
    d = api.get("/api/werte", params={"reihen": rid, "von": (bis - timedelta(days=4)).isoformat(), "bis": bis.isoformat(), "ebene": "tag"}).json()[str(rid)]
    anteile = [mi for _, mi, _, _ in d[1:-1]]
    assert anteile and all(0 < a < 1 for a in anteile)   # Anteil „ein“ am Tag (zeitgewichtet), nicht 0/1
    assert all(abs(a - 6 / 24) < 0.06 for a in anteile), anteile   # 6 von 24 Stunden ein (UTC-Stunden 8 bis 13)


def test_kennzahlen_vergleich_vorwoche_vormonat_vorjahr_gleiche_kalenderlage(api):
    """Kennzahlen passen sich dem gewählten Vergleich an: Wert zur gleichen Wanduhrzeit (Berliner Zeit) vor einer Woche,
    einem Monat, einem Jahr; ohne Rohwert (nach 90 Tagen gelöscht) das Stundenmittel dieser Stunde."""
    from zoneinfo import ZoneInfo
    _ohne_aufbewahrung()
    b = ZoneInfo("Europe/Berlin")
    jetzt = datetime.now(b)
    rid = _reihe(api, topic="v/eins")

    def zurueck(**kw):
        # gleiche Wanduhrzeit: Kalenderrechnung in Ortszeit, danach in UTC (wie die Datenbank)
        if "monate" in kw:
            m = jetzt.month - kw["monate"]
            j, m = jetzt.year + (m - 1) // 12, (m - 1) % 12 + 1
            import calendar
            t = jetzt.replace(year=j, month=m, day=min(jetzt.day, calendar.monthrange(j, m)[1]))
        elif "jahre" in kw:
            t = jetzt.replace(year=jetzt.year - kw["jahre"], day=min(jetzt.day, 28) if jetzt.month == 2 else jetzt.day)
        else:
            t = (jetzt.replace(tzinfo=None) - timedelta(days=kw["tage"])).replace(tzinfo=b)
        return t.replace(tzinfo=None).replace(tzinfo=b).astimezone(timezone.utc)
    _werte(rid, [(zurueck(tage=7) + timedelta(minutes=3), 17.0, None), (zurueck(monate=1) - timedelta(minutes=4), 13.0, None),
                 (zurueck(tage=1), 19.0, None), (jetzt.astimezone(timezone.utc) - timedelta(minutes=1), 20.0, None)])
    # Vorjahr: nur noch als Stundenkennzahl (Rohwerte der Stunde nach dem Auffrischen gelöscht)
    vj = zurueck(jahre=1)
    stunde = vj.replace(minute=0, second=0, microsecond=0)
    _werte(rid, [(stunde + timedelta(minutes=5), 4.0, None), (stunde + timedelta(minutes=35), 6.0, None)])
    _kennzahlen_auffrischen()
    sql("DELETE FROM messwert WHERE reihe_id=%s AND zeit < now() - interval '200 days'", (rid,), fetch=False)
    erg = lambda v: api.get("/api/kennzahlen", params={"reihen": rid, "vergleich": v}).json()[0]
    w = erg("vorwoche")
    assert (w["vergleich"], w["referenz"], w["referenz_quelle"]) == ("vorwoche", 17.0, "roh") and w["gestern"] == 19.0
    assert erg("vormonat")["referenz"] == 13.0
    t = erg("vortag")
    assert t["referenz"] == 19.0 and t["referenz_zeit"].endswith(("+01:00", "+02:00"))
    j = erg("vorjahr")
    assert j["referenz_quelle"] == "stunde" and j["referenz"] is not None and 4.0 < j["referenz"] < 6.0   # zeitgewichtet
    assert api.get("/api/kennzahlen", params={"reihen": rid, "vergleich": "gestern"}).status_code == 422
    assert api.get("/api/kennzahlen", params={"reihen": rid}).json()[0]["vergleich"] == "vortag"   # Standard


# ---------- Reihen: pausiert, beendet ----------
def test_reihe_pausieren_und_beenden_behaelt_werte(api):
    rid = _reihe(api)
    _werte(rid, [(datetime.now(timezone.utc) - timedelta(minutes=5), 1.5, None)])
    r = api.get(f"/api/reihen/{rid}").json()
    assert (r["pausiert"], r["beendet"], r["auswahl_muster"]) == (False, False, "o/eins")
    assert api.patch(f"/api/auswahl/{r['auswahl_id']}", json={"aktiv": False}).json()["aktiv"] is False
    assert api.get(f"/api/reihen/{rid}").json()["pausiert"] is True
    assert api.patch("/api/auswahl/9999", json={"aktiv": True}).status_code == 404
    api.patch(f"/api/auswahl/{r['auswahl_id']}", json={"aktiv": True})
    assert api.delete(f"/api/auswahl/{r['auswahl_id']}").status_code == 204
    r = api.get(f"/api/reihen/{rid}").json()
    assert (r["beendet"], r["pausiert"], r["auswahl_id"]) == (True, False, None)
    assert len(api.get(f"/api/reihen/{rid}/werte").json()) == 1       # Werte bleiben


# ---------- CSV ----------
def test_csv_berliner_zeit_dezimalkomma_und_kopf(api):
    _ohne_aufbewahrung()
    rid = _reihe(api, name="Temperatur [x]", art="momentwert")
    api.patch(f"/api/reihen/{rid}", json={"einheit": "°C"})
    # Sommer- und Winterzeit: 10:00 Uhr Weltzeit ist 12:00 bzw. 11:00 Uhr in Berlin
    _werte(rid, [(datetime(2026, 1, 15, 10, 0, 0, tzinfo=timezone.utc), 21.5, None),
                 (datetime(2026, 7, 1, 10, 0, 0, tzinfo=timezone.utc), 5.0, None)])
    r = api.get("/api/export.csv", params={"reihen": str(rid), "name": "Ärger / Test"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="diagramm-' in r.headers["content-disposition"] and "filename*=UTF-8''diagramm-%C3%84rger-Test.csv" in r.headers["content-disposition"]
    t = r.content.decode("utf-8")
    assert t.startswith("﻿")
    z = t.lstrip("﻿").splitlines()
    assert z[0] == "Zeit (Europe/Berlin);Temperatur [x] [°C]"
    assert z[1:] == ["2026-01-15 11:00:00;21,5", "2026-07-01 12:00:00;5"]
    assert "+00:00" not in t and "UTC" not in t
    # Zeitfenster
    z = api.get("/api/export.csv", params={"reihen": str(rid), "von": "2026-06-01T00:00:00+02:00"}).content.decode().splitlines()
    assert len(z) == 2
    # Fehler
    assert api.get("/api/export.csv", params={"reihen": "9999"}).status_code == 404
    assert api.get("/api/export.csv", params={"reihen": "a,b"}).status_code == 422
    assert api.get("/api/export.csv").status_code == 422


def test_csv_zwei_reihen_und_kennzahl_ebene(api):
    _ohne_aufbewahrung()
    a, b = _reihe(api, "o/a", name="A"), _reihe(api, "o/b", art="zaehler", name="B")
    t0 = datetime(2026, 3, 10, 9, 0, 0, tzinfo=timezone.utc)
    _werte(a, [(t0, 1.0, None), (t0 + timedelta(seconds=30), 3.0, None)])
    _werte(b, [(t0, 10.0, None), (t0 + timedelta(seconds=30), 12.0, 2.0)])
    z = api.get("/api/export.csv", params={"reihen": f"{a},{b}"}).content.decode().lstrip("﻿").splitlines()
    assert z == ["Zeit (Europe/Berlin);A;B", "2026-03-10 10:00:00;1;10", "2026-03-10 10:00:30;3;12"]
    z = api.get("/api/export.csv", params={"reihen": f"{a},{b}", "ebene": "stunde"}).content.decode().lstrip("﻿").splitlines()
    assert z[0] == "Zeit (Europe/Berlin);A Minimum;A Maximum;A Mittel;B Minimum;B Maximum;B Mittel;B Verbrauch"
    # Mittel zeitgewichtet: 1 bzw. 10 gilt 30 s, danach 3 bzw. 12 bis zum Ende der Stunde
    a_m, b_m = (1 * 30 + 3 * 3570) / 3600, (10 * 30 + 12 * 3570) / 3600
    teile = z[1].split(";")
    assert teile[:3] == ["2026-03-10 10:00:00", "1", "3"] and teile[4:6] == ["10", "12"] and teile[7] == "2"
    assert float(teile[3].replace(",", ".")) == pytest.approx(a_m) and float(teile[6].replace(",", ".")) == pytest.approx(b_m)


def test_csv_sommerzeit_ende_und_gleiche_sekunde_gehen_nicht_verloren(api):
    _ohne_aufbewahrung()
    rid = _reihe(api, "o/dst", name="D")
    # 25.10.2026 (Ende der Sommerzeit): die Stunde 02:00 bis 03:00 gibt es zweimal (00:30 und 01:30 Weltzeit sind beide 02:30 Uhr in Berlin)
    _werte(rid, [(datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc), 1.0, None), (datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc), 2.0, None),
                 (datetime(2026, 10, 25, 3, 0, 0, 100, tzinfo=timezone.utc), 3.0, None), (datetime(2026, 10, 25, 3, 0, 0, 900, tzinfo=timezone.utc), 4.0, None)])
    z = api.get("/api/export.csv", params={"reihen": str(rid)}).content.decode().lstrip("\ufeff").splitlines()
    assert z[1:] == ["2026-10-25 02:30:00;1", "2026-10-25 02:30:00;2", "2026-10-25 04:00:00;3", "2026-10-25 04:00:00;4"]


def test_csv_maskiert_formeln_in_spaltenkoepfen(api):
    _ohne_aufbewahrung()
    rid = _reihe(api, "o/f", name="=HYPERLINK(1)")
    _werte(rid, [(datetime(2026, 3, 1, tzinfo=timezone.utc), 1.0, None)])
    kopf = api.get("/api/export.csv", params={"reihen": str(rid)}).content.decode().lstrip("\ufeff").splitlines()[0]
    assert kopf == "Zeit (Europe/Berlin);'=HYPERLINK(1)"


def test_werte_ausgedünnt_behalten_die_neuesten(api):
    rid = _reihe(api, "o/dicht")
    jetzt = datetime.now(timezone.utc).replace(microsecond=0)
    _werte(rid, [(jetzt - timedelta(seconds=n), float(n), None) for n in range(3600)])   # eine Stunde im Sekundentakt
    von, bis = jetzt - timedelta(hours=1), jetzt + timedelta(seconds=1)
    kurz = api.get(f"/api/reihen/{rid}/werte", params={"von": von.isoformat(), "bis": bis.isoformat(), "punkte": 100, "limit": 50}).json()
    assert 50 <= len(kurz) <= 101 and kurz[-1]["wert"] < 40          # reicht bis an die neuesten Werte heran, auch bei kleinem limit
    ohne = api.get(f"/api/reihen/{rid}/werte", params={"von": von.isoformat(), "bis": bis.isoformat(), "limit": 50}).json()
    assert len(ohne) == 50                                              # Gegenprobe: ohne punkte füllt das limit mit den ältesten
    assert api.get(f"/api/reihen/{rid}/werte", params={"punkte": 100}).status_code == 422
    zr = _reihe(api, "o/zust")
    api.patch(f"/api/reihen/{zr}", json={"art": "momentwert"})
    import psycopg
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("UPDATE reihe SET typ='zustand' WHERE id=%s", (zr,))
    _werte(zr, [(jetzt - timedelta(seconds=30), 0.0, None), (jetzt - timedelta(seconds=10), 1.0, None), (jetzt - timedelta(seconds=5), 0.0, None)])
    z = api.get(f"/api/reihen/{zr}/werte", params={"von": (jetzt - timedelta(minutes=1)).isoformat(), "bis": bis.isoformat(), "punkte": 10}).json()
    assert {x["wert"] for x in z} <= {0.0, 1.0}                         # Zustände werden nie gemittelt


def test_zustand_mit_einzel_auswahl_und_muster(api):
    b = broker_anlegen(api)
    muster = api.post("/api/auswahl", json={"broker_id": b["id"], "muster": "m/#"}).json()
    einzel = api.post("/api/auswahl", json={"broker_id": b["id"], "muster": "m/eins"}).json()
    rid = einzel["reihe_id"]
    r = api.get(f"/api/reihen/{rid}").json()
    assert r["auswahl_id"] == einzel["id"] and r["auswahl_mehrere"] is True and not r["beendet"]
    api.patch(f"/api/auswahl/{einzel['id']}", json={"aktiv": False})
    assert api.get(f"/api/reihen/{rid}").json()["pausiert"] is False    # das Muster erfasst sie weiter
    api.delete(f"/api/auswahl/{einzel['id']}")
    r = api.get(f"/api/reihen/{rid}").json()
    assert r["beendet"] is False and r["auswahl_id"] == muster["id"] and r["auswahl_mehrere"] is False
    api.patch(f"/api/auswahl/{muster['id']}", json={"aktiv": False})
    assert api.get(f"/api/reihen/{rid}").json()["pausiert"] is True
    api.delete(f"/api/auswahl/{muster['id']}")
    assert api.get(f"/api/reihen/{rid}").json()["beendet"] is True


# ---------- Übersicht und Aufbewahrung ----------
def test_uebersicht_kennzahlen_der_letzten_stunde(api, monkeypatch):
    from app.api import zusatz
    monkeypatch.setattr(zusatz, "UEBERSICHT_TTL", 0)
    rid = _reihe(api, "o/z", art="zaehler")
    jetzt = datetime.now(timezone.utc)
    _werte(rid, [(jetzt - timedelta(minutes=50), 10.0, None), (jetzt - timedelta(minutes=30), 14.0, 4.0), (jetzt - timedelta(minutes=2), 15.0, 1.0),
                 (jetzt - timedelta(hours=3), 1.0, None)])
    leer = _reihe(api, "o/leer")
    u = {x["reihe_id"]: x for x in api.get("/api/uebersicht").json()}
    s = u[rid]["stunde"]
    assert (s["minimum"], s["maximum"], s["anzahl"], s["verbrauch"]) == (10.0, 15.0, 3, 5.0)
    assert math.isclose(s["mittel"], 13.0)
    assert u[rid]["letzter_wert"] == 15.0 and u[rid]["letzter_zeit"].endswith(("+01:00", "+02:00"))
    assert len(u[rid]["verlauf"]) >= 2
    assert u[leer]["letzter_wert"] is None and u[leer]["stunde"]["anzahl"] == 0 and u[leer]["verlauf"] == []


def test_uebersicht_wird_kurz_geteilt(api, monkeypatch):
    from app.api import zusatz
    monkeypatch.setattr(zusatz, "UEBERSICHT_TTL", 60)
    monkeypatch.setitem(zusatz._uebersicht, "daten", None)
    rid = _reihe(api, "o/cache")
    _werte(rid, [(datetime.now(timezone.utc) - timedelta(minutes=1), 1.0, None)])
    erste = api.get("/api/uebersicht").json()
    _werte(rid, [(datetime.now(timezone.utc), 2.0, None)])
    assert api.get("/api/uebersicht").json() == erste               # innerhalb der Frist dieselbe Berechnung für alle


def test_csv_begrenzt_die_zeilen_insgesamt(api, monkeypatch):
    _ohne_aufbewahrung()
    from app.api import zusatz
    monkeypatch.setattr(zusatz, "CSV_ZEILEN_MAX", 5)
    a, b = _reihe(api, "o/g1"), _reihe(api, "o/g2")
    t0 = datetime(2026, 3, 1, tzinfo=timezone.utc)
    for rid in (a, b):
        _werte(rid, [(t0 + timedelta(minutes=n), float(n), None) for n in range(4)])
    assert api.get("/api/export.csv", params={"reihen": str(a)}).status_code == 200
    assert api.get("/api/export.csv", params={"reihen": f"{a},{b}"}).status_code == 413     # 8 Zeilen insgesamt
    assert api.get("/api/export.csv", params={"reihen": ",".join(["1"] * 13)}).status_code == 422


def test_aufbewahrung_fristen_und_groessen(api):
    a = api.get("/api/aufbewahrung").json()
    assert a["roh_tage"] == 90 and a["kennzahlen"] == "unbegrenzt"
    assert a["datenbank_bytes"] > a["roh_bytes"] > 0 and a["kennzahl_bytes"] >= 0 and a["frei_bytes"] > 0


# ---------- Server mit Oberfläche und Live-Strom ----------
def _server_starten(schluessel, tmp_path, **extra):
    """API mit ausgelieferter Oberfläche als eigener Prozess; extra überschreibt die Umgebung (Wert None entfernt sie)."""
    port = freier_port()
    from app import db
    db.anwenden("leser-oberflaeche-test", "agent-oberflaeche-test")   # MCP mit Lese- und Agenten-Zugang (Bedienmuster „Agenten“)
    env = dict(os.environ, METR_DB_URL=DB_URL, METR_COLLECTOR_URL=os.environ["METR_COLLECTOR_URL"], METR_SECRET_KEY_FILE=str(schluessel),
               METR_APPLY_SCHEMA="0", METR_WEB_DIST=str(WEB / "dist"), METR_READER_PASSWORD="leser-oberflaeche-test",
               METR_AGENT_PASSWORD="agent-oberflaeche-test", METR_MCP_EXTRA_HOSTS=f"127.0.0.1:{port}",
               METR_INGEST_URL=f"http://127.0.0.1:{port}")
    for k, v in extra.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    log = open(tmp_path / "api.log", "ab")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", str(port)],
                         cwd=PROJEKT, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        warte(lambda: httpx.get(url + "/api/status", timeout=3).status_code == 200, 30, 0.3, "API gestartet")
        yield url
    finally:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
        log.close()


@pytest.fixture
def server(frisch, collector, schluessel, tmp_path):
    yield from _server_starten(schluessel, tmp_path)


@pytest.fixture
def server_ohne_sprache(frisch, collector, schluessel, tmp_path):
    """Fremdinstallation ohne METR_LANGUAGE: die Oberfläche folgt der Browser-Sprache."""
    yield from _server_starten(schluessel, tmp_path, METR_LANGUAGE=None)


def test_live_strom_liefert_status_und_letzte_werte(server):
    api = httpx.Client(base_url=server, timeout=10)
    b = api.post("/api/broker", json={"name": "t", "host": MQTT_HOST, "port": MQTT_PORT}).json()
    warte(lambda: api.get(f"/api/broker/{b['id']}").json()["status"] == "verbunden", 20, 0.3, "Broker verbunden")
    rid = api.post("/api/auswahl", json={"broker_id": b["id"], "muster": "live/x"}).json()["reihe_id"]
    _werte(rid, [(datetime.now(timezone.utc), 7.25, None)])
    ticks = []
    with httpx.stream("GET", server + "/api/live", timeout=15) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"] == "no-cache"
        ereignis = None
        for zeile in r.iter_lines():
            if zeile.startswith("event:"):
                ereignis = zeile[6:].strip()
            elif zeile.startswith("data:") and ereignis == "tick":
                ticks.append(json.loads(zeile[5:]))
                if len(ticks) == 2:
                    break
    t = ticks[-1]
    assert t["collector"] == "ok" and t["brokers"][str(b["id"])]["status"] == "verbunden"
    assert t["reihen"][str(rid)]["wert"] == 7.25 and t["reihen"][str(rid)]["zeit"].endswith(("+01:00", "+02:00"))
    assert t["zeit"].endswith(("+01:00", "+02:00"))
    assert "passwort" not in json.dumps(ticks).lower()


def test_live_stroeme_teilen_eine_messung(server):
    ergebnisse, fehler = [], []

    def lesen():
        try:
            with httpx.stream("GET", server + "/api/live", timeout=15) as r:
                ereignis = None
                for zeile in r.iter_lines():
                    if zeile.startswith("event:"):
                        ereignis = zeile[6:].strip()
                    elif zeile.startswith("data:") and ereignis == "tick":
                        ergebnisse.append(json.loads(zeile[5:])["zeit"])
                        return
        except Exception as e:  # noqa: BLE001
            fehler.append(repr(e))

    ts = [threading.Thread(target=lesen) for _ in range(6)]
    [t.start() for t in ts]
    [t.join(20) for t in ts]
    assert not fehler and len(ergebnisse) == 6
    assert len(set(ergebnisse)) <= 2                                    # eine Messung je Takt für alle Ströme


def test_oberflaeche_wird_ausgeliefert_api_und_mcp_haben_vorrang(server):
    assert (WEB / "dist" / "index.html").exists(), "web/dist fehlt: erst bauen (bash tests/run.sh oberflaeche tut das)"
    r = httpx.get(server + "/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"] and "<title>METR</title>" in r.text
    assert "MQTT-Statistik" not in r.text                               # Produktname in der Oberfläche nur METR
    assert httpx.get(server + "/api/status").headers["content-type"].startswith("application/json")
    # Mit erlaubtem Host (Agenten-Zugang im Test) öffnet GET /mcp einen Ereignisstrom: nur Kopf lesen, nicht warten
    with httpx.stream("GET", server + "/mcp", timeout=10) as m:
        assert "text/html" not in m.headers.get("content-type", "") and m.status_code != 404


def test_theme_standard_der_installation_wird_ins_html_eingebettet(server):
    """Standard pro Installation: Einstellung im Server, beim Ausliefern von index.html im <html>-Tag (kein Flackern)."""
    try:
        r = httpx.get(server + "/")
        assert 'data-theme="tahini" data-theme-standard="tahini"' in r.text and r.headers["cache-control"] == "no-cache"
        assert httpx.get(server + "/api/darstellung").json() == {"standard": "tahini", "themes": ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"], "stil": "offen", "stile": ["offen", "glas", "kacheln"], "wirkung": "messgeraet", "wirkungen": ["flach", "ebenen", "material", "messgeraet"], "eigene": []}
        assert httpx.put(server + "/api/darstellung", json={"standard": "lila"}).status_code == 422
        assert httpx.put(server + "/api/darstellung", json={"standard": "pomelo"}).json()["standard"] == "pomelo"
        for pfad in ("/", "/index.html"):
            assert 'data-theme="pomelo" data-theme-standard="pomelo"' in httpx.get(server + pfad).text
        assert httpx.get(server + "/api/info").json()["theme_standard"] == "pomelo"
        assert 'data-stil="offen" data-stil-standard="offen"' in httpx.get(server + "/").text
        assert httpx.put(server + "/api/darstellung", json={"standard": "pomelo", "stil": "rund"}).status_code == 422
        assert httpx.put(server + "/api/darstellung", json={"standard": "pomelo", "stil": "glas"}).json()["stil"] == "glas"
        assert 'data-stil="glas" data-stil-standard="glas"' in httpx.get(server + "/").text and httpx.get(server + "/api/info").json()["stil_standard"] == "glas"
        # Wirkung: Standard Messgerät (neue und bestehende Installationen ohne Eintrag), speicherbar, im <html>-Tag und in /api/info
        assert 'data-wirkung="messgeraet" data-wirkung-standard="messgeraet"' in r.text and httpx.get(server + "/api/info").json()["wirkung_standard"] == "messgeraet"
        assert httpx.put(server + "/api/darstellung", json={"standard": "pomelo", "wirkung": "tief"}).status_code == 422
        for w in ("flach", "ebenen", "material", "messgeraet"):
            assert httpx.put(server + "/api/darstellung", json={"standard": "pomelo", "wirkung": w}).json()["wirkung"] == w
            assert f'data-wirkung="{w}" data-wirkung-standard="{w}"' in httpx.get(server + "/").text and httpx.get(server + "/api/info").json()["wirkung_standard"] == w
        assert httpx.put(server + "/api/darstellung", json={"standard": "pomelo", "stil": "offen"}).json()["wirkung"] == "messgeraet"   # ohne Angabe bleibt die Wirkung
        # Das Skript im Kopf lässt eine gültige Browserwahl gelten (Vorrang) und steht vor allen Modulen
        kopf = r.text.split("</head>")[0]
        assert 'localStorage.getItem("metr.theme")' in kopf and kopf.index("metr.theme") < kopf.index('type="module"')
        assert 'localStorage.getItem("metr.wirkung")' in kopf and kopf.index("metr.wirkung") < kopf.index('type="module"')
    finally:
        httpx.put(server + "/api/darstellung", json={"standard": "tahini", "stil": "offen", "wirkung": "messgeraet"})


# ---------- Theme-Designer: eigene Themes und Paletten ----------
def _css(tid, farbe="#123456"):
    """CSS wie aus der Ableitung im Browser (verkürzt): nur Regeln für die eigene Id"""
    return (f':root[data-theme="{tid}"] {{\n  --grund: {farbe};\n  --schatten-1: 0 1px 2px rgba(1,2,3,0.12);\n}}\n'
            f':root[data-theme="{tid}"][data-stil="glas"] .panel, :root[data-theme="{tid}"][data-stil="glas"] .menue {{ --glas-panel: rgba(1,2,3,0.75); }}\n')


def test_eigene_themes_anlegen_aendern_als_standard_einbetten_loeschen(api):
    """Eigene Themes (Designer): drei Farben und das im Browser abgeleitete CSS; der Server prüft und bettet den Standard ein."""
    from app.api import system
    for pf in (system._eigene_puffer, system._theme_puffer, system._stil_puffer):
        pf.update(zeit=0.0, wert=None)
    assert api.get("/api/darstellung").json()["eigene"] == []
    tid = "eigen-test0001"
    neu = {"id": tid, "name": "  Mein   Theme ", "grund": "#dbd3bc", "karte": "#1D2137", "akzent": "#FF6216", "css": _css(tid)}
    r = api.post("/api/darstellung/eigene", json=neu)
    assert r.status_code == 201 and r.json() == {"id": tid, "name": "Mein Theme", "grund": "#DBD3BC", "karte": "#1D2137", "akzent": "#FF6216"}
    assert api.post("/api/darstellung/eigene", json=neu).status_code == 409
    zweit = {**neu, "id": "eigen-test0002", "css": _css("eigen-test0002")}
    for falsch in ({"grund": "rot"}, {"akzent": "#12345"}, {"name": ""}, {"name": "x" * 41}, {"name": "a\x07b"}, {"id": "tahini"}, {"id": "eigen-X!"},
                   {"css": _css(tid)}, {"css": "</style><script>alert(1)</script>"}, {"css": _css("eigen-test0002") + "\\"},
                   {"css": _css("eigen-test0002") + ':root[data-theme="tahini"] { --grund: #000; }'}, {"css": ""}, {"css": _css("eigen-test0002") + " " * 60000}):
        assert api.post("/api/darstellung/eigene", json={**zweit, **falsch}).status_code == 422, falsch
    assert [e["id"] for e in api.get("/api/darstellung").json()["eigene"]] == [tid]
    # Umbenennen ohne neues CSS; neue Farben nur mit neuem CSS
    assert api.patch(f"/api/darstellung/eigene/{tid}", json={"name": "Abend"}).json()["name"] == "Abend"
    assert api.patch(f"/api/darstellung/eigene/{tid}", json={"grund": "#000000"}).status_code == 422
    assert api.patch(f"/api/darstellung/eigene/{tid}", json={"grund": "#0a0a0a", "css": _css(tid, "#0A0A0A")}).json()["grund"] == "#0A0A0A"
    assert api.patch("/api/darstellung/eigene/eigen-fehlt00", json={"name": "x"}).status_code == 404
    # Als Standard der Installation; ein unbekanntes eigenes Theme wird abgewiesen
    assert api.put("/api/darstellung", json={"standard": "eigen-fehlt00"}).status_code == 422
    d = api.put("/api/darstellung", json={"standard": tid}).json()
    assert d["standard"] == tid and d["eigene"][0]["name"] == "Abend" and "css" not in d["eigene"][0]
    # Startseite: Standard im <html>-Tag, Ids der eigenen Themes, Namen und Farben als JSON, CSS des Standards als <style>
    api.patch(f"/api/darstellung/eigene/{tid}", json={"name": "</script><b>x"})
    html = system.index_mit_theme('<!doctype html><html lang="de" data-theme="tahini"><head><script>a</script></head><body></body></html>')
    assert f'data-theme="{tid}" data-theme-standard="{tid}"' in html and f'data-themes-eigen="{tid}"' in html
    assert f'<style id="metr-standard-theme">:root[data-theme="{tid}"]' in html and html.index("metr-standard-theme") < html.index("</head>")
    roh = html.split('id="metr-eigene-themes">')[1].split("</script>")[0]
    assert json.loads(roh)[0]["name"] == "</script><b>x" and "<b>" not in html   # Name kann nicht aus dem Skript ausbrechen
    # Löschen: war es der Standard, gilt wieder Tahini
    assert api.delete(f"/api/darstellung/eigene/{tid}").status_code == 204
    assert api.delete(f"/api/darstellung/eigene/{tid}").status_code == 404
    d = api.get("/api/darstellung").json()
    assert d["eigene"] == [] and d["standard"] == "tahini"
    html = system.index_mit_theme('<html lang="de"><head></head></html>')
    assert 'data-theme="tahini"' in html and 'data-themes-eigen=""' in html and "metr-eigene-themes" not in html


MARKEN = ["apple", "slack", "notion", "instagram", "framer", "spotify", "netflix", "airbnb", "stripe", "figma", "discord", "twitch",
          "dropbox", "linear", "snapchat", "pinterest", "reddit", "linkedin", "whatsapp", "twitter", "google", "facebook", "microsoft",
          "amazon", "youtube", "tiktok", "brand", "uiuxaadi"]


def test_paletten_des_designers_ohne_markennamen():
    """Paletten aus der Vorlage: 220 Paletten zu je vier Farben in elf Gruppen plus die sechs METR-Themes; keine Marken im Produkt."""
    text = (WEB / "src" / "theme" / "paletten.json").read_text()
    pal = json.loads(text)
    gruppen = pal["gruppen"]
    assert [g["id"] for g in gruppen] == ["metr", "digital", "warm", "ozean", "wald", "pastell", "neon", "dunkel", "retro", "luxus", "natur", "business"]
    alle = [p for g in gruppen for p in g["paletten"]]
    assert len(alle) == 226 and len({p["id"] for p in alle}) == 226 and len({p["name"] for p in alle}) == 226
    for g in gruppen:
        assert len(g["paletten"]) == (6 if g["id"] == "metr" else 20)
        for p in g["paletten"]:
            assert len(p["farben"]) == (3 if g["id"] == "metr" else 4) and all(re.fullmatch(r"#[0-9A-F]{6}", f) for f in p["farben"]), p
    treffer = [m for m in MARKEN if re.search(r"\b" + m + r"\b", text, re.I)]
    assert not treffer, treffer
    # Gruppennamen für die Oberfläche stehen zentral in den Wörterbüchern texte/de.ts und texte/en.ts
    for datei in ("de.ts", "en.ts"):
        texte = (WEB / "src" / "texte" / datei).read_text()
        assert all(f"{g['id']}: " in texte for g in gruppen), datei


def test_zeitzone_der_installation_auch_in_der_oberflaeche():
    """METR_TIMEZONE gilt auch im Web: zeit.ts und fenster.ts nehmen die Zeitzone aus /api/info, kein festes Europe/Berlin."""
    zeit, fenster = (WEB / "src" / "zeit.ts").read_text(), (WEB / "src" / "fenster.ts").read_text()
    assert "setzeFensterZeitzone(tz)" in zeit and "export function setzeFensterZeitzone" in fenster
    assert "setzeZeitzone(i.zeitzone)" in (WEB / "src" / "Zugang.tsx").read_text()
    for p in (WEB / "src").rglob("*.ts*"):
        t = p.read_text()
        assert "Berliner Zeit</" not in t and "Uhr, Berliner Zeit" not in t, p


def test_kein_publish_in_der_oberflaeche():
    treffer = []
    for p in list((WEB / "src").rglob("*.ts*")):
        for i, z in enumerate(p.read_text().splitlines(), 1):
            if re.search(r"\bpublish\b", z, re.I):
                treffer.append(f"{p.name}:{i}")
    assert treffer == [], treffer


# ---------- Bedienmuster im Browser gegen den echten Stack ----------
class Sender(threading.Thread):
    """Das Test-Gerät: veröffentlicht jede Sekunde Werte (nur die Tests dürfen veröffentlichen)."""

    def __init__(self, start_zaehler):
        super().__init__(daemon=True)
        self.stop_ = threading.Event()
        self.zaehler = start_zaehler
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="oberflaeche-geraet")
        self.c.connect_async(MQTT_HOST, MQTT_PORT)
        self.c.loop_start()

    def run(self):
        n = 0
        while not self.stop_.wait(1.0):
            n += 1
            self.zaehler += 0.05
            for t, p in [("quelle-a/gruppe-1/temperatur", f"{21 + 2 * math.sin(n / 7):.2f}"),
                         ("quelle-b/gruppe-2/leistung", f"{1400 + 900 * math.sin(n / 11):.0f}"),
                         ("quelle-b/gruppe-2/energie", f"{self.zaehler:.2f}"),
                         ("quelle-a/gruppe-3/status", "on" if (n // 20) % 2 == 0 else "off"),
                         ("quelle-a/gruppe-1/daten", json.dumps({"feuchte": round(48 + 9 * math.sin(n / 13), 1), "druck": 1012.4, "modus": "auto"})),
                         ("quelle-a/gruppe-3/meldung", "Beispieltext"),
                         ("quelle-b/gruppe-2/spannung", f"{231 + math.sin(n):.1f}"),
                         ("quelle-b/gruppe-4/helligkeit", f"{340 + 20 * math.sin(n / 5):.0f}"),
                         ("quelle-b/gruppe-4/schalter", str((n // 15) % 2)),
                         # Zahlen als Ebenen und ein Blatt „total“, wie bei Zählern mit vielen Unterebenen
                         ("quelle-c/2/total", f"{n * 0.5:.1f}"), ("quelle-c/18/total", f"{n * 1.5:.1f}"),
                         ("quelle-c/19/total", f"{n * 2.5:.1f}"), ("quelle-c/20/total", f"{n * 0.1:.1f}"),
                         ("quelle-c/2/phase/l1", f"{230 + math.sin(n):.1f}")]:
                try:
                    self.c.publish(t, p, qos=0)
                except Exception:  # noqa: BLE001 (Broker kurz weg: nächster Takt)
                    pass

    def stop(self):
        self.stop_.set()
        self.c.loop_stop()


def _langer_zaehler(rid, tage, ende="51 hours", bis_wert=5200.0):
    """Zählerstände stündlich über `tage` Tage bis vor `ende`, endend bei `bis_wert` (dort setzt die Vorgeschichte fort):
    Verbrauch je Stunde mit Tages- und Jahresgang, immer positiv; delta wie im Collector. Direkt in der Datenbank."""
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("SET session_replication_role = replica")
        c.execute("WITH g AS (SELECT t, 0.45 + 0.3 * sin(extract(epoch FROM t) / 86400 * 2 * pi()) "
                  "+ 0.2 * cos(extract(epoch FROM t) / 86400 / 365.25 * 2 * pi()) + 0.1 * sin(extract(epoch FROM t) / 86400 / 3.1) AS d "
                  f"FROM generate_series(now() - interval '{int(tage)} days', now() - %s::interval, interval '1 hour') t), "
                  "s AS (SELECT t, d, sum(d) OVER (ORDER BY t) AS c, sum(d) OVER () AS ges, row_number() OVER (ORDER BY t) AS n FROM g) "
                  "INSERT INTO messwert (reihe_id, zeit, wert, delta) SELECT %s, t, %s - ges + c, CASE WHEN n = 1 THEN NULL ELSE d END FROM s",
                  (ende, rid, bis_wert))
        c.execute("SET session_replication_role = DEFAULT")
        c.execute("UPDATE messwert m SET vorher_wert = x.pw, vorher_zeit = x.pz FROM (SELECT reihe_id, zeit, lag(wert) OVER w AS pw, "
                  "lag(zeit) OVER w AS pz FROM messwert WHERE reihe_id = %s WINDOW w AS (PARTITION BY reihe_id ORDER BY zeit)) x "
                  "WHERE m.reihe_id = x.reihe_id AND m.zeit = x.zeit AND m.reihe_id = %s AND m.vorher_zeit IS DISTINCT FROM x.pz",
                  (rid, rid))


def _vorgeschichte(api, rid, basis, amp, art, schritt_min=5, stunden=50, phase=0.0):
    """Zwei Tage Verlauf, damit „gestern“, Zoom und Kennzahlen etwas zeigen. Gibt den letzten Wert zurück."""
    jetzt = datetime.now(timezone.utc) - timedelta(minutes=2)
    n = stunden * 60 // schritt_min
    punkte, summe = [], basis
    for k in range(n, -1, -1):
        t = jetzt - timedelta(minutes=k * schritt_min)
        tag = (t.timestamp() / 86400) * 2 * math.pi
        if art == "zustand":
            w, d = float(math.sin(t.timestamp() / 5400 + phase) > 0.15), None
        elif art == "zaehler":
            summe += amp
            w, d = round(summe, 2), amp
        else:
            w, d = round(basis + amp * math.sin(tag + phase) + amp * 0.2 * math.sin(t.timestamp() / 700), 2), None
        punkte.append((t, w, d))
    _werte(rid, punkte)
    return punkte[-1][1]


def test_bedienmuster_im_browser(server, tmp_path):
    assert (WEB / "dist" / "index.html").exists(), "web/dist fehlt"
    api = httpx.Client(base_url=server, timeout=15)
    b = api.post("/api/broker", json={"name": "Broker 1", "host": MQTT_HOST, "port": MQTT_PORT, "benutzer": "leser", "passwort": "nur-im-test"}).json()
    warte(lambda: api.get(f"/api/broker/{b['id']}").json()["status"] == "verbunden", 20, 0.3, "Broker verbunden")
    auswahl = [("quelle-a/gruppe-1/temperatur", "", "momentwert", 21, 2.4, "zahl"), ("quelle-b/gruppe-2/leistung", "", "momentwert", 1400, 900, "zahl"),
               ("quelle-b/gruppe-2/energie", "", "zaehler", 5200, 0.05, "zaehler"), ("quelle-a/gruppe-3/status", "", "momentwert", 0, 1, "zustand"),
               ("quelle-a/gruppe-1/daten", "feuchte", "momentwert", 48, 9, "zahl")]
    letzter_zaehler = 0
    _ohne_aufbewahrung()   # über ein Jahr Verlauf (Zeiträume Jahr, 365 Tage): Rohwerte älter als 90 Tage bleiben im Test
    for topic, feld, art, basis, amp, kind in auswahl:
        rid = api.post("/api/auswahl", json={"broker_id": b["id"], "muster": topic, "feld": feld, "art": art}).json()["reihe_id"]
        w = _vorgeschichte(api, rid, basis, amp, "zustand" if kind == "zustand" else art)
        if art == "zaehler":
            letzter_zaehler = w
        if topic.endswith("temperatur"):   # Temperatur: 400 Tage stündlich davor (Jahresgang, Tagesgang), für Jahr, Monat, Band
            _langer_verlauf([rid], 400, basis=basis - 0.1 * rid, jahr=6, tag=amp, ende="51 hours")
        if art == "zaehler":               # Zähler: 400 Tage Stände davor (Verbrauch je Tag, Monat, Jahr; Kosten; Vergleich Vormonat und Vorjahr)
            _langer_zaehler(rid, 400, bis_wert=basis)
        if kind == "zustand":              # Zustand: 400 Tage, für den Anteil „ein“ je Stunde und Tag
            _langer_verlauf([rid], 400, zustand=True, ende="51 hours")
    _kennzahlen_auffrischen()
    sender = Sender(letzter_zaehler)
    sender.start()
    try:
        bereit(api, b["id"], lambda t, p: sender.c.publish(t, p, qos=0))
        warte(lambda: any(t["topic"] == "quelle-b/gruppe-4/schalter" for t in api.get(f"/api/broker/{b['id']}/baum").json()["topics"]), 20, 0.5, "Topics im Baum")
        if os.environ.get("METR_TEST_UI_KEEP"):   # Entwicklungshilfe: Stack für Handversuche und einzelne Skripte stehen lassen
            print("STACK_URL", server, flush=True)
            time.sleep(int(os.environ["METR_TEST_UI_KEEP"]))
        r = subprocess.run(["node", "dev/bedienmuster-test.mjs", "--api", server, "--mqtt", MQTT, "--stack", WRAPPER, *(["--bilder", os.environ["METR_TEST_UI_SCREENSHOTS"]] if os.environ.get("METR_TEST_UI_SCREENSHOTS") else [])], cwd=WEB,
                           capture_output=True, text=True, timeout=1400)
    finally:
        sender.stop()
    ausgabe = pathlib.Path(os.environ.get("METR_TEST_UI_OUTPUT", tmp_path / "bedienmuster.txt"))
    ausgabe.write_text(r.stdout + r.stderr)
    fehl = [z for z in r.stdout.splitlines() if "FEHLGESCHLAGEN" in z]
    assert r.returncode == 0 and not fehl, "\n".join(fehl) + "\n" + r.stdout[-1500:] + r.stderr[-1500:]
    letzte = [z for z in r.stdout.splitlines() if "bestanden," in z][-1]
    print(letzte)
    assert int(letzte.split()[0]) >= 100   # Prototyp hatte 78 Assertionen; hier mehr


def test_alias_per_patch_wird_nie_von_der_automatik_ueberschrieben(api):
    """Alias = Feld name. Der manuelle Alias (PATCH) steht in meta_manuell; die Metadaten-Automatik füllt nur Standardnamen."""
    from app import db
    from app import metadaten as md
    b = broker_anlegen(api)
    a, c2 = (api.post("/api/auswahl", json={"broker_id": b["id"], "muster": t}).json()["reihe_id"] for t in ("h/mixer_data", "h/ruecklauf"))
    api.patch(f"/api/reihen/{a}", json={"name": "Vorlauf Heizkreis"})
    ha = {(b["id"], "h/mixer_data", ""): {"name": "Automatikname"}, (b["id"], "h/ruecklauf", ""): {"name": "Rücklauf (Discovery)"}}
    with db.verbinden() as c:
        md.nachfuellen(c, ha)
    assert api.get(f"/api/reihen/{a}").json()["name"] == "Vorlauf Heizkreis"            # Alias bleibt
    assert api.get(f"/api/reihen/{c2}").json()["name"] == "Rücklauf (Discovery)"        # ohne Alias darf die Automatik füllen
    assert sql("SELECT meta_manuell FROM reihe WHERE id=%s", (a,))[0][0] == ["name"]
    api.patch(f"/api/reihen/{c2}", json={"name": "Mein Rücklauf"})                      # Alias später: Automatik und Agent bleiben draußen
    with db.verbinden() as c:
        md.nachfuellen(c, ha)
    assert api.get(f"/api/reihen/{c2}").json()["name"] == "Mein Rücklauf"


def test_zeitfenster_tagesgrenze_sommerzeit_aufbau():
    """Zeitraum „Tag“ (Kalendertag, Berliner Zeit), 23- und 25-Stunden-Tage, Aufbau ab erstem Wert: reine Logik in web/src/fenster.ts."""
    r = subprocess.run(["node", "dev/fenster-test.mjs"], cwd=WEB, capture_output=True, text=True, timeout=60)
    print(r.stdout[-300:])
    assert r.returncode == 0 and "0 fehlgeschlagen" in r.stdout, r.stdout[-1500:] + r.stderr[-800:]
    assert int(r.stdout.split("bestanden,")[0].split()[-1]) >= 29


def test_metadaten_seite_kennzeichnet_automatische_felder():
    """Das Feld trägt „automatisch“, solange es vorbelegt und unverändert ist; die API liefert meta_auto."""
    quelle = (WEB / "src" / "Settings.tsx").read_text()
    assert 'auto("einheit")' in quelle and 'auto("beschreibung")' in quelle and 'auto("name")' in quelle
    assert "metaAuto.includes(k) && r[k] === f[k]" in quelle and "T.settings.metaAuto" in quelle
    assert 'metaAuto: "automatisch"' in (WEB / "src" / "texte" / "de.ts").read_text()
    assert "meta_auto" in (WEB / "src" / "api.ts").read_text()


@pytest.mark.parametrize("sprache", ["de", "en"])
def test_zugang_im_browser(frisch, schluessel, tmp_path, sprache):
    """Fremdinstallation im Browser: Login, Wechselzwang, Update-Hinweis (GitHub-Attrappe), MCP-Schlüssel, Abmelden."""
    import http.server
    import json as _json
    assert (WEB / "dist" / "index.html").exists(), "web/dist fehlt"

    class GitHub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            b = _json.dumps({"tag_name": "v1.1.0", "html_url": "https://github.com/beispiel/metr-telemetry/releases/tag/v1.1.0", "body": "Neu"}).encode()
            self.send_response(200 if self.path == "/repos/beispiel/metr-telemetry/releases/latest" else 404)
            self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)

        def log_message(self, *a):
            pass
    gh = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
    threading.Thread(target=gh.serve_forever, daemon=True).start()
    port = freier_port()
    env = dict(os.environ, METR_DB_URL=DB_URL, METR_SECRET_KEY_FILE=str(schluessel), METR_WEB_DIST=str(WEB / "dist"), METR_PORT=str(port),
               METR_LOGIN="on", METR_MCP_NO_TOKEN="off", METR_BASE_URL=f"http://127.0.0.1:{port}", METR_BUILD_VERSION="1.0.0",
               METR_UPDATE_CHECK="on", METR_UPDATE_REPO="beispiel/metr-telemetry", METR_UPDATE_API_URL=f"http://127.0.0.1:{gh.server_port}",
               METR_READER_PASSWORD="leser-zugang-test", METR_AGENT_PASSWORD="agent-zugang-test")
    env.pop("METR_LANGUAGE", None)   # Fremdinstallation ohne METR_LANGUAGE: Sprache aus dem Browser
    log = open(tmp_path / "api.log", "ab")
    p = subprocess.Popen([sys.executable, "-m", "app.start"], cwd=PROJEKT, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        warte(lambda: httpx.get(url + "/api/anmeldung", timeout=3).status_code == 200, 60, 0.3, "API gestartet")
        r = subprocess.run(["node", "dev/zugang-test.mjs", "--api", url, "--pw", "neues-passwort-zugang-1", "--neueste", "1.1.0", "--sprache", sprache,
                            *(["--bilder", os.environ["METR_TEST_UI_SCREENSHOTS_I18N"]] if os.environ.get("METR_TEST_UI_SCREENSHOTS_I18N") else [])],
                           cwd=WEB, capture_output=True, text=True, timeout=300)
        print(r.stdout)
        assert r.returncode == 0 and "FEHLGESCHLAGEN" not in r.stdout, r.stdout[-2000:] + r.stderr[-1500:]
    finally:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
        log.close()
        gh.shutdown()


# ---------- Zweisprachigkeit (Deutsch und Englisch) ----------
def test_woerterbuecher_beider_sprachen_vollstaendig_ohne_deutsche_reste():
    """Jeder Schlüssel in de und en, gleiche Parameterzahl; die englischen Texte enthalten keine deutschen Reste."""
    r = subprocess.run(["node", "dev/texte-test.mjs"], cwd=WEB, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]


def test_index_traegt_sprache_der_installation(server_ohne_sprache, monkeypatch):
    """Ohne METR_LANGUAGE: leerer Standard im <html>-Tag (Browser entscheidet); /api/info meldet ihn leer."""
    html = httpx.get(server_ohne_sprache + "/").text
    assert 'data-sprache-standard=""' in html and '<html lang="en"' in html
    assert httpx.get(server_ohne_sprache + "/api/info").json()["sprache"] == ""


def test_bedienmuster_in_englisch(server_ohne_sprache, tmp_path):
    """Bedienmuster in Englisch (Browser en-US, Installation ohne METR_LANGUAGE): keine deutschen Reste, Formate, Sprachwechsel, CSV."""
    assert (WEB / "dist" / "index.html").exists(), "web/dist fehlt"
    url = server_ohne_sprache
    api = httpx.Client(base_url=url, timeout=15)
    b = api.post("/api/broker", json={"name": "Broker 1", "host": MQTT_HOST, "port": MQTT_PORT, "benutzer": "leser", "passwort": "nur-im-test"}).json()
    warte(lambda: api.get(f"/api/broker/{b['id']}").json()["status"] == "verbunden", 20, 0.3, "Broker verbunden")
    ids = {}
    for topic, art, name, einheit, basis, amp in [("quelle-a/gruppe-1/temperatur", "momentwert", "Temperature 1", "°C", 21, 2.4),
                                                 ("quelle-b/gruppe-2/energie", "zaehler", "Energy 2", "kWh", 5200, 0.05),
                                                 ("quelle-a/gruppe-3/status", "momentwert", "State 3", "", 0, 1)]:
        rid = api.post("/api/auswahl", json={"broker_id": b["id"], "muster": topic, "art": art}).json()["reihe_id"]
        api.patch(f"/api/reihen/{rid}", json={"name": name, "einheit": einheit})
        _vorgeschichte(api, rid, basis, amp, "zustand" if topic.endswith("status") else art)
        ids[name] = str(rid)
    _kennzahlen_auffrischen()
    for d in api.get("/api/dashboards").json():
        api.delete(f"/api/dashboards/{d['id']}")
    f = lambda n, i: {"reiheId": ids[n], "farbe": f"var(--diagramm-{i})", "achse": "auto", "glatt": False}  # noqa: E731
    api.post("/api/dashboards", json={"name": "Overview", "layout": {"kacheln": [
        {"id": "k1", "titel": "Temperature", "breit": True, "vergleich": False, "reihen": [f("Temperature 1", 1), f("State 3", 3)]},
        {"id": "k2", "titel": "Energy", "breit": False, "vergleich": True, "reihen": [f("Energy 2", 2)]}]}})
    sender = Sender(5300)
    sender.start()
    try:
        warte(lambda: any(t["topic"] == "quelle-b/gruppe-4/schalter" for t in api.get(f"/api/broker/{b['id']}/baum").json()["topics"]), 20, 0.5, "Topics im Baum")
        bilder = os.environ.get("METR_TEST_UI_SCREENSHOTS_I18N")
        r = subprocess.run(["node", "dev/englisch-test.mjs", "--api", url, *(["--bilder", bilder] if bilder else [])], cwd=WEB,
                           capture_output=True, text=True, timeout=600)
    finally:
        sender.stop()
    print(r.stdout[-4000:])
    fehl = [z for z in r.stdout.splitlines() if "FEHLGESCHLAGEN" in z]
    assert r.returncode == 0 and not fehl, "\n".join(fehl) + "\n" + r.stderr[-1500:]
    assert int([z for z in r.stdout.splitlines() if "bestanden," in z][-1].split()[0]) >= 40
