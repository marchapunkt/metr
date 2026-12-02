"""HTTP-Eingang (Loxone virtueller Ausgang): Werte per GET/POST, Schlüssel, Absender, Rate-Limit, Kandidat/Aufzeichnung,
Schlüssel nie im Log. Läuft in der Suite collector (tests/run.sh collector)."""
import os
import subprocess
import sys
import time

import httpx
import pytest

from conftest import DB_URL, PROJEKT, freier_port, sql, warte

LOX = {"X-Forwarded-For": "192.0.2.7"}      # wie von einem Reverse-Proxy gesetzt


@pytest.fixture
def ein(api, monkeypatch):
    """TestClient gilt als Proxy (wie der Tunnel 127.0.0.1); der Absender kommt aus X-Forwarded-For."""
    from app.api import eingang
    monkeypatch.setenv("METR_INGEST_PROXIES", "testclient")
    eingang.eimer.stand.clear()
    eingang._zaehler_verdacht.clear()   # Reihen-IDs beginnen nach dem Zurücksetzen wieder bei 1
    return api


def quelle(api, **kw):
    r = api.post("/api/eingang/quellen", json={"name": "Miniserver", **kw})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["typ"] == "http" and d["schluessel_gesetzt"] and len(d["schluessel"]) >= 32
    assert d["beispiel"]["befehl_get"] == f"/eingang/{d['schluessel']}/<name>?wert=<v>"
    return d


def werte(name):
    return [w for (w,) in sql("SELECT m.wert FROM messwert m JOIN reihe r ON r.id=m.reihe_id WHERE r.topic=%s ORDER BY m.zeit", (name,))]


def test_get_kandidat_erst_nach_auswahl_aufgezeichnet(ein):
    q = quelle(ein)
    s = q["schluessel"]
    r = ein.get(f"/eingang/{s}/heizung/vorlauf?wert=21.5", headers=LOX)
    assert r.status_code == 202 and r.text == "OK kandidat"
    assert sql("SELECT count(*) FROM reihe")[0][0] == 0, "Kandidat darf keine Reihe anlegen"
    baum = ein.get(f"/api/broker/{q['id']}/baum").json()["topics"]
    assert [(t["topic"], t["wert"], t["typ"], t["anzahl"]) for t in baum] == [("heizung/vorlauf", "21.5", "zahl", 1)]
    st = ein.get(f"/api/broker/{q['id']}").json()
    assert st["status"] == "bereit" and st["topics"] == 1 and st["letzte_nachricht"].endswith(("+01:00", "+02:00"))
    # Auswahl wie bei einem Topic: Reihe entsteht, ab jetzt wird aufgezeichnet (Komma-Dezimal)
    aw = ein.post("/api/auswahl", json={"broker_id": q["id"], "muster": "heizung/vorlauf"}).json()
    assert aw["reihe_id"]
    r = ein.get(f"/eingang/{s}/heizung/vorlauf?wert=22,75", headers=LOX)
    assert r.status_code == 200 and r.text == "OK aufgezeichnet"
    assert werte("heizung/vorlauf") == [22.75]
    reihe = ein.get(f"/api/reihen/{aw['reihe_id']}").json()
    assert reihe["einheit"] == "" and reihe["beschreibung"] == "heizung / vorlauf" and "beschreibung" in reihe["meta_auto"]


def test_post_body_einheit_im_wert_und_direkt(ein):
    q = quelle(ein, direkt=True)
    s = q["schluessel"]
    # Loxone sendet je nach Version text/xml; Body ist der nackte Wert
    r = ein.post(f"/eingang/{s}/wohnen/temperatur", content="21.5°", headers={**LOX, "Content-Type": "text/xml"})
    assert r.status_code == 200, r.text
    r = ein.post(f"/eingang/{s}/wohnen/temperatur", content="wert=22,0", headers={**LOX, "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 200, r.text
    assert werte("wohnen/temperatur") == [21.5, 22.0]
    rid, einheit, quelle_meta, auto = sql("SELECT id, einheit, meta_quelle, meta_auto FROM reihe WHERE topic='wohnen/temperatur'")[0]
    assert einheit == "°C" and quelle_meta == "eingang" and "einheit" in auto
    # Einheit und Beschreibung als Abfrage-Parameter; danach Nutzer-Änderung hat Vorrang
    r = ein.get(f"/eingang/{s}/pv/leistung?wert=1500%20W&einheit=kW&beschreibung=PV%20gesamt", headers=LOX)
    assert r.status_code == 200
    assert sql("SELECT einheit, beschreibung FROM reihe WHERE topic='pv/leistung'")[0] == ("kW", "PV gesamt")
    ein.patch(f"/api/reihen/{rid}", json={"einheit": "K"})
    ein.get(f"/eingang/{s}/wohnen/temperatur?wert=23&einheit=°F", headers=LOX)
    assert sql("SELECT einheit FROM reihe WHERE id=%s", (rid,))[0][0] == "K"
    # Zustände
    assert ein.get(f"/eingang/{s}/licht/flur?wert=on", headers=LOX).status_code == 200
    assert ein.get(f"/eingang/{s}/licht/flur?wert=0", headers=LOX).status_code == 200
    assert werte("licht/flur") == [1.0, 0.0]
    assert sql("SELECT typ FROM reihe WHERE topic='licht/flur'")[0][0] == "zustand"


def test_nur_zahlen_und_zustaende_laenge_begrenzt(ein):
    s = quelle(ein, direkt=True)["schluessel"]
    for wert in ("abc", "", "1e999", "1" * 65, "12 Grad und mehr Text"):
        r = ein.get(f"/eingang/{s}/a/b", params={"wert": wert}, headers=LOX)
        assert r.status_code == 422, (wert, r.status_code)
    for name in ("a/%2B", "a/%23", "a//b", "x" * 65, "a/" * 9 + "a", "$SYS/a", "a b"):
        r = ein.get(f"/eingang/{s}/{name}?wert=1", headers=LOX)
        assert r.status_code in (404, 422), (name, r.status_code)
    assert sql("SELECT count(*) FROM messwert")[0][0] == 0
    prot = ein.get(f"/api/eingang/quellen/{sql('SELECT id FROM broker')[0][0]}/protokoll").json()
    assert prot and all(p["ergebnis"].startswith("abgelehnt") for p in prot)


def test_schluessel_falsch_erneuert_nie_ausgeliefert(ein):
    q = quelle(ein, direkt=True)
    s = q["schluessel"]
    assert ein.get("/eingang/falsch-falsch-falsch-falsch-1234/a?wert=1", headers=LOX).status_code == 401
    assert ein.get("/eingang/kurz/a?wert=1", headers=LOX).status_code == 401
    assert ein.get(f"/eingang/{s}/a?wert=1", headers=LOX).status_code == 200
    neu = ein.post(f"/api/eingang/quellen/{q['id']}/schluessel").json()["schluessel"]
    assert neu != s
    assert ein.get(f"/eingang/{s}/a?wert=2", headers=LOX).status_code == 401, "alter Schlüssel muss sofort ungültig sein"
    assert ein.get(f"/eingang/{neu}/a?wert=3", headers=LOX).status_code == 200
    roh = ein.get("/api/broker").text + ein.get(f"/api/broker/{q['id']}").text + ein.get("/api/status").text
    gespeichert = sql("SELECT schluessel_hash FROM broker")[0][0]
    assert s not in roh and neu not in roh and gespeichert not in roh and "schluessel_hash" not in roh
    assert neu not in gespeichert and len(gespeichert) == 64


def test_fremder_absender_abgewiesen(ein, monkeypatch):
    from app.api import eingang
    q = quelle(ein, direkt=True)
    s = q["schluessel"]
    assert ein.get(f"/eingang/{s}/a?wert=1", headers={"X-Forwarded-For": "192.0.2.50"}).status_code == 403
    assert ein.get(f"/eingang/{s}/a?wert=1", headers={"X-Forwarded-For": "192.0.2.7, 198.51.100.9"}).status_code == 403
    # Ohne vertrauten Proxy zählt X-Forwarded-For nicht (Fälschung)
    monkeypatch.setenv("METR_INGEST_PROXIES", "")
    assert ein.get(f"/eingang/{s}/a?wert=1", headers=LOX).status_code == 403
    monkeypatch.setenv("METR_INGEST_PROXIES", "testclient")
    # Netz statt Einzeladresse; ausgeschaltete Quelle
    ein.patch(f"/api/eingang/quellen/{q['id']}", json={"erlaubte_ips": ["192.0.2.0/24"]})
    assert ein.get(f"/eingang/{s}/a?wert=1", headers={"X-Forwarded-For": "192.0.2.50"}).status_code == 200
    ein.patch(f"/api/eingang/quellen/{q['id']}", json={"aktiv": False})
    assert ein.get(f"/eingang/{s}/a?wert=2", headers=LOX).status_code == 403
    assert ein.patch(f"/api/eingang/quellen/{q['id']}", json={"erlaubte_ips": ["kein-netz"]}).status_code == 422
    assert werte("a") == [1.0]


def test_rate_limit_je_quelle(ein):
    a = quelle(ein, direkt=True, rate_pro_minute=3)["schluessel"]
    b = quelle(ein, direkt=True, rate_pro_minute=3)["schluessel"]
    codes = [ein.get(f"/eingang/{a}/x?wert={i}", headers=LOX).status_code for i in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    assert ein.get(f"/eingang/{b}/y?wert=1", headers=LOX).status_code == 200, "Limit gilt je Quelle"


def test_pause_muster_und_zaehler(ein):
    q = quelle(ein)
    s = q["schluessel"]
    ein.post("/api/auswahl", json={"broker_id": q["id"], "muster": "zaehler/#"})
    assert ein.get(f"/eingang/{s}/zaehler/strom?wert=10", headers=LOX).status_code == 200
    rid = sql("SELECT id FROM reihe WHERE topic='zaehler/strom'")[0][0]
    ein.patch(f"/api/reihen/{rid}", json={"art": "zaehler"})
    for v in (12, 5, 6):   # Rücksprung auf 5 wird erst mit dem Folgewert 6 als Rücksetzung bestätigt (wie Collector)
        ein.get(f"/eingang/{s}/zaehler/strom?wert={v}", headers=LOX)
    assert sql("SELECT wert, delta FROM messwert WHERE reihe_id=%s ORDER BY zeit", (rid,)) == [(10.0, None), (12.0, 2.0), (5.0, 5.0), (6.0, 1.0)]
    # direkt: neue Namen zeichnen sofort auf; pausierte Auswahl hält an und wird nicht neu angelegt
    ein.patch(f"/api/eingang/quellen/{q['id']}", json={"direkt": True})
    assert ein.get(f"/eingang/{s}/neu/wert?wert=1", headers=LOX).status_code == 200
    aid = [a for a in ein.get("/api/auswahl").json() if a["muster"] == "neu/wert"][0]["id"]
    ein.patch(f"/api/auswahl/{aid}", json={"aktiv": False})
    r = ein.get(f"/eingang/{s}/neu/wert?wert=2", headers=LOX)
    assert r.status_code == 202 and r.text == "OK pausiert"
    assert werte("neu/wert") == [1.0]
    assert sum(1 for a in ein.get("/api/auswahl").json() if a["muster"] == "neu/wert") == 1


def test_http_quelle_hat_keine_mqtt_felder(ein):
    q = quelle(ein)
    assert ein.patch(f"/api/broker/{q['id']}", json={"host": "1.2.3.4"}).status_code == 422
    assert ein.patch(f"/api/broker/{q['id']}", json={"name": "Lox"}).json()["name"] == "Lox"
    assert ein.delete(f"/api/broker/{q['id']}").status_code == 204
    assert sql("SELECT count(*) FROM eingang_name")[0][0] == 0


def test_collector_verbindet_http_quelle_nicht(collector, api):
    import json
    import urllib.request
    q = quelle(api)
    time.sleep(3)
    st = json.loads(urllib.request.urlopen(os.environ["METR_COLLECTOR_URL"] + "/status", timeout=3).read())
    assert str(q["id"]) not in st["brokers"]
    assert api.get(f"/api/broker/{q['id']}").json()["status"] == "bereit"


def test_schluessel_nie_im_zugriffslog(frisch, tmp_path):
    """Echter uvicorn mit Zugriffslog: Pfad mit Schlüssel erscheint nur maskiert."""
    port = freier_port()
    env = dict(os.environ, METR_DB_URL=DB_URL, METR_APPLY_SCHEMA="0", METR_COLLECTOR_URL="http://127.0.0.1:9",
               METR_INGEST_PROXIES="127.0.0.1")
    logdatei = tmp_path / "api.log"
    with open(logdatei, "ab") as log:
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", str(port)],
                             cwd=PROJEKT, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            url = f"http://127.0.0.1:{port}"
            warte(lambda: httpx.get(url + "/api/broker", timeout=3).status_code == 200, 30, 0.3, "API gestartet")
            s = httpx.post(url + "/api/eingang/quellen", json={"name": "Lox", "direkt": True}).json()["schluessel"]
            assert httpx.get(f"{url}/eingang/{s}/a/b?wert=1", headers=LOX).status_code == 200
            assert httpx.post(f"{url}/eingang/{s}/a/b", content="2", headers=LOX).status_code == 200
            assert httpx.get(f"{url}/eingang/{s}/a/b?wert=1", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 403
            assert httpx.get(f"{url}/eingang/{s[::-1]}/a/b?wert=1").status_code == 401
            time.sleep(0.5)
        finally:
            p.terminate()
            p.wait(10)
    text = logdatei.read_text()
    print(text[-800:])
    assert text.count("/eingang/***/a/b") >= 4, text
    assert s not in text and s[::-1] not in text
    assert '"POST /api/eingang/quellen HTTP' in text, "Verwaltungspfad bleibt lesbar"


def test_proxy_als_netz_docker_gateway():
    """Im Container kommt der Tunnel über das Docker-Gateway: Proxy-Liste nimmt Netze, X-Forwarded-For nur von dort."""
    from types import SimpleNamespace
    from app.api import eingang
    alt = os.environ.get("METR_INGEST_PROXIES")
    try:
        os.environ["METR_INGEST_PROXIES"] = "172.16.0.0/12"
        anfrage = lambda peer, xff: SimpleNamespace(client=SimpleNamespace(host=peer), headers={"x-forwarded-for": xff})
        assert eingang.absender(anfrage("172.18.0.1", "192.0.2.7")) == "192.0.2.7"
        assert eingang.absender(anfrage("198.51.100.5", "192.0.2.7")) == "198.51.100.5"
        assert eingang.absender(anfrage("172.18.0.1", "1.2.3.4, 192.0.2.7")) == "192.0.2.7"   # rechter Eintrag zählt
    finally:
        if alt is None:
            os.environ.pop("METR_INGEST_PROXIES", None)
        else:
            os.environ["METR_INGEST_PROXIES"] = alt
    assert eingang.wert_lesen("1e999") is None and eingang.wert_lesen("21.5 °C") == ("zahl", 21.5, "°C")
    assert eingang.wert_lesen("-3,25") == ("zahl", -3.25, "") and eingang.wert_lesen("aus") == ("zustand", 0.0, "")


def test_zaehler_ausreisser_ueber_http_kein_scheinverbrauch(ein):
    """Folge 1000 -> 0 -> 1000: der Einbruch ist ein Ausreißer (verworfen, gezählt), kein Verbrauch von 1000."""
    from app.api import eingang
    q = quelle(ein)
    s = q["schluessel"]
    ein.post("/api/auswahl", json={"broker_id": q["id"], "muster": "z/http", "art": "zaehler"})
    vorher = eingang.verworfen
    for v in (1000, 0, 1000, 1003):
        assert ein.get(f"/eingang/{s}/z/http?wert={v}", headers=LOX).status_code == 200
    rid = sql("SELECT id FROM reihe WHERE topic='z/http'")[0][0]
    assert sql("SELECT wert, delta FROM messwert WHERE reihe_id=%s ORDER BY zeit", (rid,)) == [(1000.0, None), (1000.0, 0.0), (1003.0, 3.0)]
    assert eingang.verworfen == vorher + 1
