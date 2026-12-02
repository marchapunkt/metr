"""Tests: MCP-Werkzeuge, Auswertung, Nur-Lese-Rolle. Bekannte Testdaten, kein Broker nötig."""
import json
import random
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from conftest import DB_URL, sql

LESER_PW = "leser-geheim-4711"
BROKER_PW = "broker-geheim-9999"
HEADER = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def mcp(frisch, monkeypatch):
    from fastapi.testclient import TestClient
    from app import db
    from app.api.main import app
    monkeypatch.setenv("METR_READER_PASSWORD", LESER_PW)
    monkeypatch.setenv("METR_MCP_EXTRA_HOSTS", "testserver")
    db.anwenden(LESER_PW)
    # METR_READER_DB_URL: der Test-Container hört auf 127.0.0.1 mit Benutzer test; die Rolle leser ersetzt Benutzer/Passwort
    with TestClient(app) as cl:
        n = [0]

        def rpc(methode, params=None):
            n[0] += 1
            r = cl.post("/mcp", headers=HEADER, json={"jsonrpc": "2.0", "id": n[0], "method": methode,
                                                      "params": params or {}})
            assert r.status_code == 200, r.text
            return r.json()

        def werkzeug(name, **args):
            antwort = rpc("tools/call", {"name": name, "arguments": args})
            roh = json.dumps(antwort, ensure_ascii=False)
            assert LESER_PW not in roh and BROKER_PW not in roh and "passwort_enc" not in roh
            res = antwort["result"]
            assert not res.get("isError"), roh
            return res.get("structuredContent") or json.loads(res["content"][0]["text"])

        cl.rpc, cl.werkzeug = rpc, werkzeug
        yield cl


def broker_reihe(name, einheit="°C", raum="", tags=(), beschreibung="", art="momentwert", topic=None):
    bid = sql("SELECT id FROM broker LIMIT 1")
    if not bid:
        bid = sql("INSERT INTO broker (name, host, benutzer, passwort_enc) VALUES ('Testbroker','192.0.2.18','nutzer',%s) "
                  "RETURNING id", (BROKER_PW.encode(),))
    bid = bid[0][0]
    return sql("INSERT INTO reihe (broker_id, topic, feld, name, einheit, raum, tags, beschreibung, art) "
               "VALUES (%s,%s,'',%s,%s,%s,%s,%s,%s) RETURNING id",
               (bid, topic or f"test/{name}", name, einheit, raum, list(tags), beschreibung, art))[0][0]


def fuelle(reihe, punkte):
    with psycopg.connect(DB_URL, autocommit=True) as c:
        with c.cursor() as cur:
            cur.executemany("INSERT INTO messwert (reihe_id, zeit, wert, delta) VALUES (%s,%s,%s,%s)",
                            [(reihe, t, w, d) for t, w, d in punkte])


def aktualisieren():
    import time
    with psycopg.connect(DB_URL, autocommit=True) as c:
        for v in ("kennzahl_stunde", "kennzahl_tag"):
            for versuch in range(5):  # Timescale-Hintergrundjob kann gleichzeitig sperren
                try:
                    c.execute(f"CALL refresh_continuous_aggregate('{v}', NULL, NULL)")
                    break
                except (psycopg.errors.LockNotAvailable, psycopg.errors.InternalError_):
                    if versuch == 4:
                        raise
                    time.sleep(1)


def stunde_jetzt():
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)


def test_werkzeugliste(mcp):
    namen = {t["name"] for t in mcp.rpc("tools/list")["result"]["tools"]}
    # dazu sechs Agenten-Werkzeuge (tests/test_mcp_schreiben.py), keines löscht
    assert namen == {"reihen_suchen", "werte_abfragen", "korrelieren", "zeitraeume_vergleichen",
                     "auffaelligkeiten_finden", "topics_durchsuchen", "aufzeichnung_starten", "aufzeichnung_beenden",
                     "metadaten_setzen", "diagramm_anlegen", "auf_topic_warten", "kosten_berechnen"}


def test_reihen_suchen(mcp):
    broker_reihe("Vorlauf", raum="Heizraum", tags=["heizung"], beschreibung="Vorlauftemperatur Kessel")
    broker_reihe("Wohnzimmer Temperatur", raum="Wohnzimmer")
    r = mcp.werkzeug("reihen_suchen", text="vorlauf")
    assert r["anzahl"] == 1 and r["reihen"][0]["raum"] == "Heizraum" and r["reihen"][0]["tags"] == ["heizung"]
    assert r["reihen"][0]["broker"] == "Testbroker" and r["zeitzone"] == "Europe/Berlin"
    assert mcp.werkzeug("reihen_suchen", raum="wohnzimmer")["anzahl"] == 1
    assert mcp.werkzeug("reihen_suchen", tag="heizung")["anzahl"] == 1


def test_reihen_suchen_findet_ueber_den_alias(mcp):
    rid = broker_reihe("Kesselvorlauf", topic="heizung/mixer_data")
    sql("UPDATE reihe SET feld='flowtemphc' WHERE id=%s", (rid,))
    r = mcp.werkzeug("reihen_suchen", text="kesselvorl")
    assert r["anzahl"] == 1 and r["reihen"][0]["id"] == rid
    assert r["reihen"][0]["alias"] == "Kesselvorlauf" == r["reihen"][0]["name"] and r["reihen"][0]["topic"] == "heizung/mixer_data"
    assert mcp.werkzeug("reihen_suchen", text="flowtemphc")["anzahl"] == 1   # Feld und Topic bleiben suchbar


def test_werte_abfragen(mcp):
    rid = broker_reihe("Temp", einheit="°C", beschreibung="Testwerte")
    t0 = stunde_jetzt() - timedelta(hours=5)
    fuelle(rid, [(t0 + timedelta(minutes=30 * i), 10.0 + i, None) for i in range(10)])
    aktualisieren()
    roh = mcp.werkzeug("werte_abfragen", reihe_id=rid, von=t0.isoformat(), bis=(t0 + timedelta(hours=5)).isoformat())
    assert roh["anzahl"] == 10 and roh["reihe"]["einheit"] == "°C" and roh["reihe"]["beschreibung"] == "Testwerte"
    # Zeiten in Berliner Zeit: Versatz +01:00 oder +02:00, nie Z/+00:00
    assert roh["werte"][0]["zeit"].endswith(("+01:00", "+02:00")) and roh["von"].endswith(("+01:00", "+02:00"))
    std = mcp.werkzeug("werte_abfragen", reihe_id=rid, von=t0.isoformat(), bis=(t0 + timedelta(hours=5)).isoformat(),
                       aufloesung="stunde")
    assert std["anzahl"] == 5 and std["werte"][0]["mittel"] == pytest.approx(10.5)
    assert std["werte"][0]["minimum"] == 10.0 and std["werte"][0]["maximum"] == 11.0 and std["werte"][0]["anzahl"] == 2
    assert "fehler" in mcp.werkzeug("werte_abfragen", reihe_id=rid, aufloesung="minute")
    assert "fehler" in mcp.werkzeug("werte_abfragen", reihe_id=99999)


def test_kalender_verschieben_monatsende_schaltjahr_zeitumstellung():
    """Vergleich in gleicher Kalenderlage wie im Diagramm (web/src/fenster.ts): Wanduhrzeit in Berliner Zeit bleibt."""
    from app.auswertung import kalender_verschieben as kv
    z = lambda s: datetime.fromisoformat(s)
    # Zeitumstellung: gleiche Uhrzeit, Abstand 23 bzw. 25 Stunden
    assert kv(z("2026-03-29T12:00:00+02:00"), "tag", -1) == z("2026-03-28T12:00:00+01:00")
    assert kv(z("2026-10-25T12:00:00+01:00"), "tag", -1) == z("2026-10-24T12:00:00+02:00")
    assert kv(z("2026-04-01T12:00:00+02:00"), "woche", -1) == z("2026-03-25T12:00:00+01:00")
    # Monatsende: zurück geklemmt (31.03. minus ein Monat = 28.02.), vorwärts ohne Gegenstück None
    assert kv(z("2027-03-31T10:00:00+02:00"), "monat", -1) == z("2027-02-28T10:00:00+01:00")
    assert kv(z("2027-01-31T10:00:00+01:00"), "monat", 1, klemmen=False) is None
    assert kv(z("2027-01-30T10:00:00+01:00"), "monat", 1, klemmen=False) is None
    assert kv(z("2027-01-28T10:00:00+01:00"), "monat", 1, klemmen=False) == z("2027-02-28T10:00:00+01:00")
    assert kv(z("2026-12-15T10:00:00+01:00"), "monat", 1) == z("2027-01-15T10:00:00+01:00")   # über den Jahreswechsel
    assert kv(z("2027-01-15T10:00:00+01:00"), "monat", -1) == z("2026-12-15T10:00:00+01:00")
    # Schaltjahr: 29.02. hat im Folgejahr kein Gegenstück; zurück geklemmt auf den 28.02.
    assert kv(z("2028-02-29T12:00:00+01:00"), "jahr", 1, klemmen=False) is None
    assert kv(z("2028-02-29T12:00:00+01:00"), "jahr", -1) == z("2027-02-28T12:00:00+01:00")
    assert kv(z("2028-03-01T00:00:00+01:00"), "jahr", -1) == z("2027-03-01T00:00:00+01:00")


def test_werte_abfragen_mit_vergleich_vortag_und_vormonat(mcp):
    """vergleich liefert denselben Zeitraum in gleicher Kalenderlage davor, gleiche Auflösung, mit echter Zeit und Stelle im Zeitraum."""
    rid = broker_reihe("Vergleich", einheit="°C")
    t0 = stunde_jetzt() - timedelta(hours=4)
    fuelle(rid, [(t0 - timedelta(days=1) + timedelta(minutes=30 * i), 5.0 + i, None) for i in range(6)]
           + [(t0 + timedelta(minutes=30 * i), 10.0 + i, None) for i in range(6)])
    aktualisieren()
    von, bis = t0.isoformat(), (t0 + timedelta(hours=3)).isoformat()
    r = mcp.werkzeug("werte_abfragen", reihe_id=rid, von=von, bis=bis, vergleich="vortag")
    assert r["anzahl"] == 6 and "vergleich" not in r["werte"][0]
    v = r["vergleich"]
    assert v["art"] == "vortag" and v["anzahl"] == 6 and [w["wert"] for w in v["werte"]] == [5.0 + i for i in range(6)]
    assert v["werte"][0]["zeit_im_zeitraum"] == r["werte"][0]["zeit"] and v["werte"][0]["zeit"] != r["werte"][0]["zeit"]
    assert v["von"].endswith(("+01:00", "+02:00")) and "regel" in v
    std = mcp.werkzeug("werte_abfragen", reihe_id=rid, von=von, bis=bis, aufloesung="stunde", vergleich="vortag")
    assert std["vergleich"]["anzahl"] == 3 and std["vergleich"]["werte"][0]["mittel"] == pytest.approx(5.5)
    # Vormonat ohne Daten: leer, kein Fehler; Rohwerte länger als die Aufbewahrung zurück: Hinweis
    alt = mcp.werkzeug("werte_abfragen", reihe_id=rid, von=von, bis=bis, vergleich="vorjahr")
    assert alt["vergleich"]["anzahl"] == 0 and "hinweis" in alt["vergleich"]
    assert "fehler" in mcp.werkzeug("werte_abfragen", reihe_id=rid, vergleich="gestern")
    assert "vergleich" not in mcp.werkzeug("werte_abfragen", reihe_id=rid, von=von, bis=bis)


def test_korrelieren_versatz_30min(mcp):
    a = broker_reihe("A", einheit="°C", raum="Heizraum")
    b = broker_reihe("B", einheit="%", raum="Keller")
    rng = random.Random(7)
    t0 = stunde_jetzt() - timedelta(hours=60)
    x, serie = 0.0, []
    for i in range(12 * 48 + 6):  # 48 h im 5-Minuten-Takt (plus 30 min Überhang)
        x += rng.gauss(0, 1)
        serie.append(x)
    n = 12 * 48
    fuelle(a, [(t0 + timedelta(minutes=5 * i), serie[i], None) for i in range(n)])
    # B ist eine um 30 Minuten verspätete Kopie von A
    fuelle(b, [(t0 + timedelta(minutes=5 * (i + 6)), serie[i] * 2 + 3, None) for i in range(n)])
    aktualisieren()
    r = mcp.werkzeug("korrelieren", reihe_a=a, reihe_b=b, von=t0.isoformat(), bis=(t0 + timedelta(hours=49)).isoformat())
    assert r["bester_versatz"]["versatz_minuten"] == 30
    assert r["bester_versatz"]["korrelation"] > 0.99
    assert r["korrelation_versatz_0"] is not None and r["korrelation_versatz_0"] < r["bester_versatz"]["korrelation"]
    assert r["punkte_versatz_0"] > 400 and r["max_versatz_minuten"] == 360
    assert r["reihe_a"]["raum"] == "Heizraum" and r["reihe_b"]["einheit"] == "%"
    assert r["von"].endswith(("+01:00", "+02:00")) and r["bester_versatz"]["punkte"] > 400
    assert len(r["versaetze"]) == 145


def test_korrelieren_stundentakt(mcp):
    a, b = broker_reihe("A1"), broker_reihe("B1")
    rng = random.Random(3)
    t0 = stunde_jetzt() - timedelta(hours=100)
    s = [rng.gauss(0, 1) for _ in range(80)]
    fuelle(a, [(t0 + timedelta(hours=i, minutes=10), s[i], None) for i in range(80)])
    fuelle(b, [(t0 + timedelta(hours=i + 2, minutes=10), -s[i], None) for i in range(78)])  # 2 h später, gespiegelt
    aktualisieren()
    r = mcp.werkzeug("korrelieren", reihe_a=a, reihe_b=b, takt="1h", von=t0.isoformat(),
                     bis=(t0 + timedelta(hours=95)).isoformat())
    assert r["bester_versatz"]["versatz_minuten"] == 120 and r["bester_versatz"]["korrelation"] < -0.99
    assert "fehler" in mcp.werkzeug("korrelieren", reihe_a=a, reihe_b=b, takt="2h")


def test_zeitraeume_vergleichen(mcp):
    rid = broker_reihe("Gas", art="zaehler", einheit="m³")
    ende = stunde_jetzt()
    p = []
    for i in range(48):  # Zeitraum 1: 48 h bis -48 h, Zeitraum 2: letzte 48 h
        p.append((ende - timedelta(hours=96) + timedelta(hours=i, minutes=5), 10.0, 1.0))
        p.append((ende - timedelta(hours=48) + timedelta(hours=i, minutes=5), 12.0, 1.5))
    fuelle(rid, p)
    aktualisieren()
    r = mcp.werkzeug("zeitraeume_vergleichen", reihe_id=rid, von1=(ende - timedelta(hours=96)).isoformat(),
                     bis1=(ende - timedelta(hours=48)).isoformat(), von2=(ende - timedelta(hours=48)).isoformat(),
                     bis2=ende.isoformat())
    # Mittel zeitgewichtet: in Zeitraum 2 gilt bis zum ersten Wert (5 min) noch der letzte Wert 10
    m2 = (10.0 * 5 + 12.0 * (48 * 60 - 5)) / (48 * 60)
    assert r["zeitraum_1"]["mittel"] == pytest.approx(10.0) and r["zeitraum_2"]["mittel"] == pytest.approx(m2)
    d = r["differenz_2_minus_1"]
    assert d["mittel"]["differenz"] == pytest.approx(m2 - 10) and d["mittel"]["prozent"] == pytest.approx((m2 - 10) * 10, abs=0.01)
    assert d["verbrauch"]["differenz"] == pytest.approx(24.0)
    assert r["reihe"]["art"] == "zaehler" and r["zeitraum_1"]["von"].endswith(("+01:00", "+02:00"))
    ungleich = mcp.werkzeug("zeitraeume_vergleichen", reihe_id=rid, von1=(ende - timedelta(hours=96)).isoformat(),
                            bis1=(ende - timedelta(hours=48)).isoformat(), von2=(ende - timedelta(hours=10)).isoformat(),
                            bis2=ende.isoformat())
    assert "gleich lang" in ungleich["fehler"]


def test_auffaelligkeiten(mcp):
    rid = broker_reihe("Raum")
    rng = random.Random(11)
    ende = stunde_jetzt()
    start = ende - timedelta(days=35)
    spitze = ende - timedelta(hours=30)
    luecke = (ende - timedelta(hours=80), ende - timedelta(hours=75))  # 5 Stunden fehlen
    p, t = [], start
    while t < ende:
        h = t.astimezone(__import__("zoneinfo").ZoneInfo("Europe/Berlin")).hour
        if not (luecke[0] <= t < luecke[1]):
            w = 10 + 0.5 * h + rng.gauss(0, 0.2) + (30 if t == spitze else 0)
            p.append((t + timedelta(minutes=10), w, None))
        t += timedelta(hours=1)
    fuelle(rid, p)
    aktualisieren()
    r = mcp.werkzeug("auffaelligkeiten_finden", reihe_id=rid, von=(ende - timedelta(days=7)).isoformat(),
                     bis=ende.isoformat())
    zeiten = [x["zeit"] for x in r["abweichungen"]]
    from app.zeit import berlin
    assert berlin(spitze) in zeiten and len(zeiten) <= 3
    assert len(r["luecken"]) == 1 and r["luecken"][0]["fehlende_stunden"] == 5
    assert any(s["zeit"] == berlin(spitze) for s in r["spruenge"])
    assert r["abweichungen"][0]["vergleich_median"] < 30


def test_leser_schreibt_nicht(mcp):
    from app import mcp_server
    rid = broker_reihe("W")
    with psycopg.connect(mcp_server.leser_url(), autocommit=True) as c:
        assert c.execute("SELECT count(*) FROM reihe").fetchone()[0] == 1
        for stmt in ("INSERT INTO messwert (reihe_id, zeit, wert) VALUES (1, now(), 1)",
                     "UPDATE reihe SET name='x'", "DELETE FROM reihe", "DROP TABLE reihe",
                     "SELECT passwort_enc FROM broker", "SELECT benutzer FROM broker",
                     "CREATE TABLE evil (a int)"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt)
    assert sql("SELECT count(*) FROM reihe")[0][0] == 1 and rid


def test_fehler_ohne_verbindungsdaten(mcp, monkeypatch):
    monkeypatch.setenv("METR_READER_PASSWORD", "falsch")
    monkeypatch.delenv("METR_READER_DB_URL", raising=False)
    r = mcp.werkzeug("reihen_suchen")
    roh = json.dumps(r)
    assert "fehler" in r and "falsch" not in roh and LESER_PW not in roh and DB_URL not in roh


def test_http_eingang_reihen_im_mcp_mit_quelle(mcp, monkeypatch):
    """Werte aus dem HTTP-Eingang sind normale Reihen; reihen_suchen und werte_abfragen zeigen die Quelle."""
    from app.api import eingang
    monkeypatch.setenv("METR_INGEST_PROXIES", "testclient")
    eingang.eimer.stand.clear()
    broker_reihe("MQTT-Reihe", topic="mqtt/x")
    q = mcp.post("/api/eingang/quellen", json={"name": "Miniserver", "direkt": True}).json()
    s = q["schluessel"]
    for v in ("20,5", "21.5°"):
        assert mcp.get(f"/eingang/{s}/keller/temperatur?wert={v}", headers={"X-Forwarded-For": "192.0.2.7"}).status_code == 200
    r = mcp.werkzeug("reihen_suchen", text="keller")
    assert r["anzahl"] == 1
    m = r["reihen"][0]
    assert (m["quelle"], m["quelle_typ"], m["topic"], m["einheit"]) == ("Miniserver", "http", "keller/temperatur", "°C")
    roh = json.dumps(mcp.werkzeug("reihen_suchen"), ensure_ascii=False)
    assert s not in roh and '"quelle_typ": "mqtt"' in roh
    w = mcp.werkzeug("werte_abfragen", reihe_id=m["id"])
    assert [x["wert"] for x in w["werte"]] == [20.5, 21.5], w


# ---------- Datenqualität ----------
def test_luecke_am_rand_verstummte_reihe_und_anfang(mcp):
    jetzt = datetime.now(timezone.utc).replace(microsecond=0)
    # verstummt: alle 10 min bis vor 5 Stunden, danach nichts mehr
    stumm = broker_reihe("Verstummt")
    fuelle(stumm, [(jetzt - timedelta(days=2) + timedelta(minutes=10 * i), 20.0, None)
                   for i in range(int((timedelta(days=2) - timedelta(hours=5)) / timedelta(minutes=10)) + 1)])
    # Anfang: Werte bis vor 30 h, Pause bis vor 20 h, dann wieder Werte bis jetzt
    anfang = broker_reihe("Pause")
    p = [(jetzt - timedelta(days=2) + timedelta(minutes=10 * i), 5.0, None) for i in range(6 * 18)]
    p += [(jetzt - timedelta(hours=20) + timedelta(minutes=10 * i), 6.0, None) for i in range(6 * 20)]
    fuelle(anfang, p)
    # neu im Zeitraum (vorher nichts): keine Anfangslücke
    neu = broker_reihe("Neu")
    fuelle(neu, [(jetzt - timedelta(hours=10) + timedelta(minutes=10 * i), 1.0, None) for i in range(6 * 10)])
    aktualisieren()
    von = (jetzt - timedelta(hours=24)).isoformat()
    r = mcp.werkzeug("auffaelligkeiten_finden", reihe_id=stumm, von=von)
    ende = [x for x in r["luecken"] if x.get("art") == "ende"]
    assert len(ende) == 1 and ende[0]["offen"] is True and ende[0]["fehlende_stunden"] in (4, 5), r["luecken"]
    r = mcp.werkzeug("auffaelligkeiten_finden", reihe_id=anfang, von=von)
    assert [x["art"] for x in r["luecken"]] == ["anfang"] and r["luecken"][0]["fehlende_stunden"] == 4, r["luecken"]
    assert r["luecken"][0]["von"] == mcp.werkzeug("werte_abfragen", reihe_id=anfang, von=von)["von"]
    r = mcp.werkzeug("auffaelligkeiten_finden", reihe_id=neu, von=von)
    assert r["luecken"] == [] and r["luecke_ab_stunden"] == 2


def test_luecke_nicht_bei_reihe_die_nur_bei_aenderung_sendet(mcp):
    """Reihe mit Werten etwa alle 3 Stunden: keine Scheinlücken (vorher meldete jede Pause eine Lücke)."""
    rid = broker_reihe("Schalter")
    rng = random.Random(3)
    ende = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
    t, p = ende - timedelta(days=10), []
    while t <= ende:
        p.append((t, float(len(p) % 2), None))
        t += timedelta(minutes=rng.randint(150, 200))
    fuelle(rid, p)
    aktualisieren()
    r = mcp.werkzeug("auffaelligkeiten_finden", reihe_id=rid, von=(ende - timedelta(days=7)).isoformat())
    assert r["luecken"] == [] and r["luecke_ab_stunden"] >= 7.5, (r["luecken"][:3], r["luecke_ab_stunden"])


def test_mittel_zeitgewichtet(mcp):
    """Letzter Wert gilt bis zum nächsten: 0 für 50 min, 100 für 10 min ergibt 16,67 (arithmetisch 50).
    Zustand 1 für 15 min von 60: Zeitanteil ein 0,25."""
    h = stunde_jetzt() - timedelta(hours=3)
    zahl = broker_reihe("Leistung", einheit="W")
    fuelle(zahl, [(h, 0.0, None), (h + timedelta(minutes=50), 100.0, None), (h + timedelta(minutes=60), 0.0, None)])
    zust = broker_reihe("Pumpe", einheit="")
    sql("UPDATE reihe SET typ='zustand' WHERE id=%s", (zust,), fetch=False)
    fuelle(zust, [(h, 1.0, None), (h + timedelta(minutes=15), 0.0, None), (h + timedelta(minutes=60), 0.0, None)])
    aktualisieren()
    zr = dict(von=h.isoformat(), bis=(h + timedelta(hours=1)).isoformat())
    s = mcp.werkzeug("werte_abfragen", reihe_id=zahl, aufloesung="stunde", **zr)["werte"][0]
    assert s["mittel"] == pytest.approx(100 / 6) and s["mittel_werte"] == pytest.approx(50.0)
    assert mcp.werkzeug("werte_abfragen", reihe_id=zust, aufloesung="stunde", **zr)["werte"][0]["mittel"] == pytest.approx(0.25)
    v = mcp.werkzeug("werte_abfragen", reihe_id=zahl, aufloesung="15min", **zr)["werte"]
    assert [round(x["mittel"], 2) for x in v] == [0.0, 66.67]   # Fenster ohne Wert fehlen; :45 bis :60 zu 2/3 auf 100
    tag = sql("SELECT sum(integral)/sum(abdeckung) FROM kennzahl_stunde WHERE reihe_id=%s AND bucket=%s", (zust, h))[0][0]
    assert tag == pytest.approx(0.25)
    vgl = mcp.werkzeug("zeitraeume_vergleichen", reihe_id=zust, von1=h.isoformat(), bis1=(h + timedelta(hours=1)).isoformat(),
                       von2=(h + timedelta(hours=1)).isoformat(), bis2=(h + timedelta(hours=2)).isoformat())
    assert vgl["zeitraum_1"]["mittel"] == pytest.approx(0.25) and vgl["zeitraum_2"]["mittel"] == pytest.approx(0.0)


def test_werte_abfragen_mehr_als_5000_liefert_die_neuesten(mcp):
    rid = broker_reihe("Dicht")
    jetzt = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=1)
    fuelle(rid, [(jetzt - timedelta(seconds=10 * n), float(n), None) for n in range(6000)])
    von = (jetzt - timedelta(hours=17)).isoformat()
    roh = mcp.werkzeug("werte_abfragen", reihe_id=rid, von=von)
    from app.zeit import berlin
    assert roh["anzahl"] == 5000 and roh["anzahl_gesamt"] == 6000 and roh["abgeschnitten"] is True
    assert roh["werte"][-1] == {"zeit": berlin(jetzt), "wert": 0.0}            # der neueste Wert ist dabei
    assert "neuesten 5000" in roh["hinweis"] and "punkte" in roh["hinweis"]
    f = mcp.werkzeug("werte_abfragen", reihe_id=rid, von=von, aufloesung="5min")
    assert not f["abgeschnitten"] and 160 <= f["anzahl"] <= 202 and f["werte"][-1]["anzahl"] >= 1
    p = mcp.werkzeug("werte_abfragen", reihe_id=rid, von=von, punkte=50)
    assert p["aufloesung"] == "punkte" and 40 <= p["anzahl"] <= 51 and p["werte"][-1]["minimum"] == 0.0
    lang = mcp.werkzeug("werte_abfragen", reihe_id=rid, von=(jetzt - timedelta(days=30)).isoformat(), aufloesung="5min")
    assert lang["abgeschnitten"] is True and lang["anzahl"] <= 5000 and "5min-Fenster" in lang["hinweis"]
    assert "fehler" in mcp.werkzeug("werte_abfragen", reihe_id=rid, punkte=5)


# ---------- kosten_berechnen (lesend) ----------
def test_kosten_berechnen(mcp):
    from zoneinfo import ZoneInfo
    b = ZoneInfo("Europe/Berlin")
    strom = broker_reihe("Strom", einheit="kWh", art="zaehler", topic="z/strom")
    pv = broker_reihe("PV", einheit="kWh", art="zaehler", topic="z/pv")
    preis = broker_reihe("Preis", einheit="ct/kWh", topic="z/preis")
    temp = broker_reihe("Temp")
    sql("UPDATE reihe SET preis_art='reihe', preis_reihe=%s, preis_einheit='ct' WHERE id=%s", (preis, strom), fetch=False)
    sql("UPDATE reihe SET preis_art='fest', preis_fest=0.08, richtung='erzeugung' WHERE id=%s", (pv,), fetch=False)
    t = datetime(2026, 11, 16, 10, tzinfo=b)
    fuelle(preis, [(t + timedelta(minutes=1), 40.0, None), (t + timedelta(hours=1, minutes=1), 20.0, None)])
    fuelle(strom, [(t - timedelta(minutes=10), 5.0, None), (t + timedelta(minutes=30), 7.0, 2.0), (t + timedelta(hours=1, minutes=30), 8.0, 1.0)])
    fuelle(pv, [(t - timedelta(minutes=10), 1.0, None), (t + timedelta(minutes=40), 4.0, 3.0)])
    aktualisieren()
    r = mcp.werkzeug("kosten_berechnen", reihen=[strom, pv], von="2026-11-16T00:00", bis="2026-11-17T00:00", raster="stunde")
    assert r["zeitzone"] == "Europe/Berlin" and r["waehrung"] == "EUR" and r["raster"] == "stunde"
    s, p = r["reihen"]
    assert [(z["zeit"][11:16], z["verbrauch"], round(z["kosten"], 4)) for z in s["zeilen"] if z["verbrauch"]] == [("10:00", 2.0, 0.8), ("11:00", 1.0, 0.2)]
    assert p["richtung"] == "erzeugung" and p["summe"]["ertrag"] == pytest.approx(0.24)
    assert r["summe"]["kosten"] == pytest.approx(1.0) and r["summe"]["netto"] == pytest.approx(0.76)
    assert r["summe"]["anzeige"]["netto"] == "0,76 €" and "Vorschau" in r["regel"]
    alle = mcp.werkzeug("kosten_berechnen", von="2026-11-16T00:00", bis="2026-11-17T00:00", raster="tag", vergleich="vormonat")
    assert [x["reihe"]["id"] for x in alle["reihen"]] == [strom, pv] and [k["periode"] for k in alle["kennzahlen"]] == ["heute", "woche", "monat", "jahr"]
    assert alle["kennzahlen"][2]["vergleich"]["rueck"] == "1 month"
    assert "fehler" in mcp.werkzeug("kosten_berechnen", reihen=[temp], raster="quartal")
    assert "fehler" in mcp.werkzeug("kosten_berechnen", reihen=[99999])
