"""Verbrauch und Kosten: Raster, Tageszähler über Mitternacht, Preis fest, Preis aus einer Reihe mit
Stundenwechsel (keine Vorschau-Preise), Erzeugung als Ertrag, Kennzahlen mit Vergleich, Art-Wechsel bewertet vorhandene
Werte neu, Rundung nur in der Anzeige. Rechnung in der Datenbank (app/kosten.py) gegen den Test-Stack."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
import pytest

from conftest import DB_URL, broker_anlegen, sql

B = ZoneInfo("Europe/Berlin")


def _reihe(api, topic, art="zaehler", einheit="kWh", name=None):
    b = api.get("/api/broker").json()
    bid = b[0]["id"] if b else broker_anlegen(api)["id"]
    rid = api.post("/api/auswahl", json={"broker_id": bid, "muster": topic, "art": art}).json()["reihe_id"]
    api.patch(f"/api/reihen/{rid}", json={"einheit": einheit, "name": name or topic})
    return rid


def _werte(rid, punkte):
    """punkte: [(zeit, wert, delta)] direkt in die Datenbank (Trigger setzen den Vorgänger)."""
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.cursor().executemany("INSERT INTO messwert (reihe_id, zeit, wert, delta) VALUES (%s,%s,%s,%s)",
                               [(rid, z, w, d) for z, w, d in punkte])


def _auffrischen():
    for v in ("kennzahl_stunde", "kennzahl_tag"):
        sql(f"CALL refresh_continuous_aggregate('{v}', NULL, now())", fetch=False)


def _zaehler_folge(start, stunden, schritt=1.0, wert=100.0):
    """Ein Wert je Stunde (UTC), jeder Zuwachs `schritt`; der erste Wert ohne delta liegt eine Stunde davor."""
    punkte = [(start - timedelta(hours=1), wert, None)]
    for k in range(stunden):
        wert += schritt
        punkte.append((start + timedelta(hours=k, minutes=30), wert, schritt))
    return punkte


def _rows(api, rid, von, bis, raster):
    r = api.get("/api/verbrauch", params={"reihen": rid, "von": von.isoformat(), "bis": bis.isoformat(), "raster": raster})
    assert r.status_code == 200, r.text
    return r.json()["reihen"][str(rid)]


# ---------- Raster und fester Preis ----------
def test_raster_tag_woche_monat_mit_sommerzeitende_und_festem_preis(api):
    rid = _reihe(api, "z/strom")
    assert api.patch(f"/api/reihen/{rid}", json={"preis_art": "fest", "preis_fest": 0.32}).status_code == 200
    start = datetime(2026, 10, 24, tzinfo=B)                       # Sa 24.10., So 25.10. (25 Stunden), Mo 26.10.
    ende = datetime(2026, 10, 27, tzinfo=B)
    stunden = int((ende.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds() // 3600)
    assert stunden == 73
    _werte(rid, _zaehler_folge(start.astimezone(timezone.utc), stunden))
    _werte(rid, [(datetime(2026, 10, 31, 23, 30, tzinfo=B), 200.0, 1.0), (datetime(2026, 11, 1, 0, 30, tzinfo=B), 201.0, 1.0)])
    _auffrischen()
    von, bis = datetime(2026, 10, 1, tzinfo=B), datetime(2026, 11, 2, tzinfo=B)
    tag = _rows(api, rid, start, ende, "tag")
    assert [z[0] for z in tag["zeilen"]] == ["2026-10-24T00:00:00+02:00", "2026-10-25T00:00:00+02:00", "2026-10-26T00:00:00+01:00"]
    assert [z[1] for z in tag["zeilen"]] == [24, 25, 24]                        # Tag mit 25 Stunden
    assert [z[2] for z in tag["zeilen"]] == pytest.approx([7.68, 8.0, 7.68])   # Kosten = Verbrauch × 0,32 €
    woche = _rows(api, rid, start, ende, "woche")
    assert [(z[0][:10], z[1]) for z in woche["zeilen"]] == [("2026-10-19", 49), ("2026-10-26", 24)]   # Woche ab Montag
    monat = _rows(api, rid, von, bis, "monat")
    assert [(z[0], z[1]) for z in monat["zeilen"]] == [("2026-10-01T00:00:00+02:00", 74), ("2026-11-01T00:00:00+01:00", 1)]
    assert monat["summe"]["kosten"] == pytest.approx(75 * 0.32)
    stunde = _rows(api, rid, datetime(2026, 10, 25, tzinfo=B), datetime(2026, 10, 26, tzinfo=B), "stunde")
    assert len(stunde["zeilen"]) == 25 and all(z[1] == 1 for z in stunde["zeilen"])   # Umstellung: zwei Stunden „2 Uhr“ getrennt
    jahr = _rows(api, rid, datetime(2026, 1, 1, tzinfo=B), datetime(2026, 12, 1, tzinfo=B), "jahr")
    assert [(z[0], z[1]) for z in jahr["zeilen"]] == [("2026-01-01T00:00:00+01:00", 75)]
    assert api.get("/api/verbrauch", params={"reihen": rid, "raster": "quartal"}).status_code == 422


def test_momentwert_als_balken_liefert_zeitgewichtetes_mittel(api):
    rid = _reihe(api, "m/temp", art="momentwert", einheit="°C")
    t0 = datetime(2026, 11, 10, tzinfo=B)
    _werte(rid, [(t0, 10.0, None), (t0 + timedelta(hours=6), 20.0, None), (t0 + timedelta(hours=24), 20.0, None)])
    _auffrischen()
    z = _rows(api, rid, t0, t0 + timedelta(days=1), "tag")["zeilen"]
    assert len(z) == 1 and z[0][1] is None and z[0][2] is None
    assert z[0][3] == pytest.approx((6 * 10 + 18 * 20) / 24)                      # 6 h bei 10 °C, 18 h bei 20 °C


# ---------- Tageszähler über Mitternacht; Art-Wechsel bewertet vorhandene Werte ----------
def test_tageszaehler_ueber_mitternacht_nach_wechsel_auf_zaehler(api):
    rid = _reihe(api, "pv/yieldday", art="momentwert")
    tag1, tag2 = datetime(2026, 11, 20, tzinfo=B), datetime(2026, 11, 21, tzinfo=B)
    werte = []
    for t, stand in ((tag1, [0.0, 0.4, 1.8, 3.1, 3.3]), (tag2, [0.0, 0.0, 0.7, 2.2, 2.9])):   # 06, 10, 13, 16, 22 Uhr
        for h, v in zip((6, 10, 13, 16, 22), stand):
            werte.append((t + timedelta(hours=h), v, None))
    werte.insert(5, (tag2 + timedelta(minutes=5), 0.0, None))                     # Rücksetzung kurz nach Mitternacht
    _werte(rid, werte)
    _auffrischen()
    assert _rows(api, rid, tag1, tag2 + timedelta(days=1), "tag")["zeilen"][0][1] is None   # Momentwert: kein Verbrauch
    r = api.patch(f"/api/reihen/{rid}", params={"warten": "true"}, json={"art": "zaehler"})
    assert r.status_code == 200 and r.json()["art"] == "zaehler" and "art" in r.json()["meta_manuell"]
    deltas = [d for (d,) in sql("SELECT delta FROM messwert WHERE reihe_id=%s ORDER BY zeit", (rid,))]
    assert deltas[0] is None and all(d is not None and d >= 0 for d in deltas[1:])
    tage = _rows(api, rid, tag1, tag2 + timedelta(days=1), "tag")["zeilen"]
    # Tag 1: vom ersten Wert (0,0) bis 3,3; Tag 2: Neustart bei 0, bis 2,9. Kein Scheinverbrauch an der Rücksetzung.
    assert [z[1] for z in tage] == pytest.approx([3.3, 2.9])
    # zurück auf Momentwert: Zuwächse entfallen, Kennzahlen folgen
    api.patch(f"/api/reihen/{rid}", params={"warten": "true"}, json={"art": "momentwert"})
    assert sql("SELECT count(*) FROM messwert WHERE reihe_id=%s AND delta IS NOT NULL", (rid,))[0][0] == 0
    assert all(z[1] is None for z in _rows(api, rid, tag1, tag2 + timedelta(days=1), "tag")["zeilen"])


# ---------- Preis aus einer Reihe: Stundenwechsel, keine Vorschau-Preise ----------
def test_preis_aus_reihe_je_stunde_ohne_vorschau(api):
    zaehler = _reihe(api, "z/netz")
    preis = _reihe(api, "preis/relprices/0/total", art="momentwert", einheit="ct/kWh")
    t = datetime(2026, 11, 18, tzinfo=B)
    h = lambda stunde, minute=0: t + timedelta(hours=stunde, minutes=minute)   # noqa: E731
    # Preis der laufenden Stunde: 10 Uhr 30 ct (zweimal gemeldet), 11 Uhr 50 ct; um 12:59 noch 70 ct für 12 Uhr.
    _werte(preis, [(h(10, 5), 30.0, None), (h(10, 40), 30.0, None), (h(11, 2), 50.0, None), (h(12, 59), 70.0, None)])
    # Verbrauch: 10 Uhr 1 kWh, 11 Uhr 2 kWh, 13 Uhr 1 kWh (in Stunde 13 kam kein Preiswert)
    _werte(zaehler, [(h(9, 50), 100.0, None), (h(10, 30), 101.0, 1.0), (h(11, 20), 102.0, 1.0), (h(11, 50), 103.0, 1.0),
                     (h(13, 30), 104.0, 1.0)])
    _auffrischen()
    assert api.patch(f"/api/reihen/{zaehler}", json={"preis_art": "reihe", "preis_reihe": preis, "preis_einheit": "ct"}).status_code == 200
    with psycopg.connect(DB_URL, autocommit=True) as c:
        from app import kosten
        erg = kosten.rechnen(c, [zaehler], h(0), h(24), "stunde")
    zeilen = {z["zeit"][11:16]: z for z in erg["reihen"][0]["zeilen"]}
    assert zeilen["10:00"]["kosten"] == pytest.approx(0.30) and zeilen["11:00"]["kosten"] == pytest.approx(1.00)
    assert zeilen["13:00"]["kosten"] is None and zeilen["13:00"]["verbrauch_ohne_preis"] == 1   # nie der Preis von 12:59
    s = erg["reihen"][0]["summe"]
    assert s["kosten"] == pytest.approx(1.30) and s["verbrauch_ohne_preis"] == 1 and s["stunden_ohne_preis"] == 1
    assert s["anzeige"] == "1,30 €" and "fehlt ein Preiswert" in erg["hinweis"]
    # Tagesraster: dieselbe Rechnung, summiert; Preisreihe in Euro: Faktor 1
    tag = _rows(api, zaehler, h(0), h(24), "tag")
    assert tag["zeilen"][0][2] == pytest.approx(1.30) and tag["zeilen"][0][4] == 1
    api.patch(f"/api/reihen/{zaehler}", json={"preis_einheit": "eur"})
    assert _rows(api, zaehler, h(0), h(24), "tag")["zeilen"][0][2] == pytest.approx(130.0)


def test_preis_regeln_der_api(api):
    z, m = _reihe(api, "z/a"), _reihe(api, "m/a", art="momentwert")
    assert api.patch(f"/api/reihen/{m}", json={"preis_art": "fest", "preis_fest": 0.3}).status_code == 422     # nur Zähler
    assert api.patch(f"/api/reihen/{z}", json={"preis_art": "fest"}).status_code == 422                        # Betrag fehlt
    assert api.patch(f"/api/reihen/{z}", json={"preis_art": "reihe", "preis_reihe": z}).status_code == 422    # nicht sich selbst
    z2 = _reihe(api, "z/b")
    assert api.patch(f"/api/reihen/{z}", json={"preis_art": "reihe", "preis_reihe": z2}).status_code == 422   # Preisreihe kein Zähler
    assert api.patch(f"/api/reihen/{z}", json={"preis_art": "fest", "preis_fest": -1}).status_code == 422
    r = api.patch(f"/api/reihen/{z}", json={"preis_art": "reihe", "preis_reihe": m, "preis_einheit": "ct", "richtung": "erzeugung"}).json()
    assert (r["preis_art"], r["preis_reihe"], r["preis_einheit"], r["richtung"]) == ("reihe", m, "ct", "erzeugung")
    api.delete(f"/api/auswahl/{api.get(f'/api/reihen/{m}').json()['auswahl_id']}")
    api.delete(f"/api/reihen/{m}")
    assert api.get(f"/api/reihen/{z}").json()["preis_reihe"] is None                                          # Preisreihe gelöscht
    r = api.patch(f"/api/reihen/{z}", params={"warten": "true"}, json={"art": "momentwert"}).json()
    assert r["preis_art"] == "ohne"                                                                            # Momentwert: kein Preis


# ---------- Erzeugung, netto, Rundung nur in der Anzeige ----------
def test_erzeugung_als_ertrag_netto_und_rundung(api):
    netz, pv = _reihe(api, "z/bezug"), _reihe(api, "z/pv")
    api.patch(f"/api/reihen/{netz}", json={"preis_art": "fest", "preis_fest": 0.3333})
    api.patch(f"/api/reihen/{pv}", json={"preis_art": "fest", "preis_fest": 0.0811, "richtung": "erzeugung"})
    t = datetime(2026, 11, 12, tzinfo=B).astimezone(timezone.utc)
    _werte(netz, _zaehler_folge(t, 10, 1.5))
    _werte(pv, _zaehler_folge(t, 10, 0.7))
    _auffrischen()
    with psycopg.connect(DB_URL, autocommit=True) as c:
        from app import kosten
        erg = kosten.rechnen(c, [netz, pv], t, t + timedelta(days=1), "tag")
    k, e = 15 * 0.3333, 7 * 0.0811
    assert erg["summe"]["kosten"] == pytest.approx(k) and erg["summe"]["ertrag"] == pytest.approx(e)
    assert erg["summe"]["netto"] == pytest.approx(k - e)
    assert erg["reihen"][1]["zeilen"][0]["ertrag"] == pytest.approx(e) and "kosten" not in erg["reihen"][1]["zeilen"][0]
    assert erg["summe"]["kosten"] != round(erg["summe"]["kosten"], 2)                                         # ungerundet gespeichert
    assert erg["summe"]["anzeige"] == {"kosten": "5,00 €", "ertrag": "0,57 €", "netto": "4,43 €"}
    assert [kosten.anzeige(x) for x in (0.005, 1.005, 2.675, -0.005, 1234.5, 0.0049, 0)] == \
        ["0,01 €", "1,01 €", "2,68 €", "−0,01 €", "1.234,50 €", "0,00 €", "0,00 €"]


# ---------- Kennzahlen heute, Woche, Monat, Jahr mit Vergleich ----------
def test_kosten_kennzahlen_mit_vergleich(api):
    from app import kosten
    assert kosten.vergleich_fuer("heute", "vortag") == "1 day" and kosten.vergleich_fuer("heute", "vormonat") == "1 month"
    assert kosten.vergleich_fuer("monat", "vortag") == "1 month" and kosten.vergleich_fuer("woche", "vorjahr") == "1 year"
    z = _reihe(api, "z/kennzahl")
    api.patch(f"/api/reihen/{z}", json={"preis_art": "fest", "preis_fest": 0.5})
    jetzt = datetime.now(timezone.utc)
    t_heute, t_gestern = jetzt - timedelta(minutes=5), jetzt - timedelta(days=1, minutes=5)
    _werte(z, [(jetzt - timedelta(days=2), 10.0, None), (t_gestern, 11.0, 1.0), (t_heute, 15.0, 4.0)])
    _auffrischen()
    d = api.get("/api/kosten/kennzahlen", params={"vergleich": "vortag"}).json()
    assert d["reihen"] == [z] and [p["periode"] for p in d["perioden"]] == ["heute", "woche", "monat", "jahr"]
    heute = d["perioden"][0]
    if t_heute.astimezone(B).date() == jetzt.astimezone(B).date():            # (nicht in den ersten Minuten nach Mitternacht)
        assert heute["kosten"] == pytest.approx(2.0) and heute["netto"] == pytest.approx(2.0)
        assert heute["vergleich"]["rueck"] == "1 day" and heute["vergleich"]["kosten"] == pytest.approx(0.5)
        assert heute["differenz_netto"] == pytest.approx(1.5)
    jahr = d["perioden"][3]
    if jetzt.astimezone(B).timetuple().tm_yday > 2:
        assert jahr["kosten"] == pytest.approx(2.5) and jahr["vergleich"]["rueck"] == "1 year"
    assert api.get("/api/kosten/kennzahlen", params={"vergleich": "x"}).status_code == 422
    ohne = api.patch(f"/api/reihen/{z}", json={"preis_art": "ohne"})
    assert ohne.status_code == 200 and api.get("/api/kosten/kennzahlen").json()["reihen"] == []
