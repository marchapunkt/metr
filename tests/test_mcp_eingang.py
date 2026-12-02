"""Agenten-Werkzeuge und HTTP-Eingang zusammen: Ein Agent findet die Namen einer
HTTP-Quelle, zeichnet sie auf, wartet auf neue Namen und beendet nur eigene Aufzeichnungen. Die Rolle
agent_schreiber sieht an der Quelle nur id, name, aktiv, typ – nie Schlüssel-Hash oder erlaubte Adressen."""
import json
import threading

import psycopg
import pytest

from conftest import sql, warte
from test_mcp import mcp  # noqa: F401 (Fixture)
from test_mcp_schreiben import ZWECK, als_agent, m  # noqa: F401 (Fixture)

LOX = {"X-Forwarded-For": "192.0.2.7"}      # wie von einem Reverse-Proxy gesetzt


@pytest.fixture
def ein(m, monkeypatch):  # noqa: F811
    """MCP plus HTTP-Eingang; der TestClient gilt als Proxy, der Absender kommt aus X-Forwarded-For."""
    from app.api import eingang
    monkeypatch.setenv("METR_INGEST_PROXIES", "testclient")
    eingang.eimer.stand.clear()
    r = m.post("/api/eingang/quellen", json={"name": "Miniserver"})
    assert r.status_code == 201, r.text
    q = r.json()
    m.quelle, m.schluessel = q, q["schluessel"]
    m.hash = eingang.hash_von(q["schluessel"])
    alt = m.w

    def werkzeug(_werkzeug, **args):        # zusätzlich: weder Schlüssel noch Hash in einer Antwort
        res = alt(_werkzeug, **args)
        roh = json.dumps(res, ensure_ascii=False)
        assert m.schluessel not in roh and m.hash not in roh and "schluessel" not in roh and "erlaubte_ips" not in roh
        return res
    m.w = werkzeug
    return m


def senden(m, name, wert):
    r = m.get(f"/eingang/{m.schluessel}/{name}?wert={wert}", headers=LOX)
    assert r.status_code in (200, 202), r.text
    return r.text


def werte(name):
    return [w for (w,) in sql("SELECT m.wert FROM messwert m JOIN reihe r ON r.id=m.reihe_id WHERE r.topic=%s "
                              "ORDER BY m.zeit", (name,))]


def test_agent_findet_und_zeichnet_http_namen_auf(ein):
    assert senden(ein, "heizung/vorlauf", "21.5") == "OK kandidat"
    # Quelle per Name; der Collector kennt HTTP-Quellen nicht, die Namen kommen aus eingang_name
    r = ein.w("topics_durchsuchen", quelle="miniserver")
    assert r["broker"] == {"id": ein.quelle["id"], "name": "Miniserver", "typ": "http"} and r["quelle"] == "http-eingang"
    t = r["topics"][0]
    assert (r["anzahl"], t["topic"], t["letzter_wert"], t["typ"]) == (1, "heizung/vorlauf", "21.5", "zahl")
    assert t["erstmals"].endswith(("+01:00", "+02:00")) and t["aufzeichnung"] == []
    assert "agent/<zweck>/<größe>" in r["hinweis"]
    # gleiche Quelle per broker_id
    assert ein.w("topics_durchsuchen", broker_id=ein.quelle["id"])["anzahl"] == 1

    s = ein.w("aufzeichnung_starten", agent="heizungsanalyse", topic="heizung/vorlauf", zweck=ZWECK,
              quelle="Miniserver", einheit="°C")
    assert s["neu"] is True and s["broker"]["typ"] == "http" and s["angelegt_von"] == "agent/heizungsanalyse"
    assert s["metadaten"]["gesetzt"] == {"einheit": "°C"}
    assert senden(ein, "heizung/vorlauf", "22,75") == "OK aufgezeichnet"
    assert werte("heizung/vorlauf") == [22.75]
    assert sql("SELECT angelegt_von, zweck FROM reihe WHERE id=%s", (s["reihe_id"],))[0] == ("agent/heizungsanalyse", ZWECK)
    # Idempotent und sichtbar im Baum
    assert ein.w("aufzeichnung_starten", agent="heizungsanalyse", topic="heizung/vorlauf", zweck=ZWECK,
                 quelle="Miniserver")["neu"] is False
    a = ein.w("topics_durchsuchen", quelle="Miniserver", text="vorlauf")["topics"][0]["aufzeichnung"]
    assert a == [{"reihe_id": s["reihe_id"], "feld": "", "name": "heizung/vorlauf", "angelegt_von": "agent/heizungsanalyse",
                  "laeuft": True}]
    # Lesewerkzeug sieht die Reihe mit quelle_typ http
    meta = ein.w("reihen_suchen", text="vorlauf")["reihen"][0]
    assert meta["quelle_typ"] == "http" and meta["angelegt_von"] == "agent/heizungsanalyse"

    # Beenden per quelle/topic: danach wieder nur Kandidat, der gespeicherte Wert bleibt
    b = ein.w("aufzeichnung_beenden", agent="heizungsanalyse", topic="heizung/vorlauf", quelle="Miniserver")
    assert b["beendet"] is True and b["reihe_ids"] == [s["reihe_id"]]
    assert senden(ein, "heizung/vorlauf", "23") == "OK kandidat"
    assert werte("heizung/vorlauf") == [22.75]


def test_http_quelle_eingaben_und_standardquelle(ein):
    f = ein.w("aufzeichnung_starten", agent="x1", topic="heizung/vorlauf", zweck=ZWECK, quelle="Miniserver", feld="temp")
    assert "kein feld" in f["fehler"]
    f = ein.w("aufzeichnung_starten", agent="x1", topic="a b", zweck=ZWECK, quelle="Miniserver")
    assert "HTTP-Quelle: Name" in f["fehler"]
    assert "nicht gefunden" in ein.w("topics_durchsuchen", quelle="gibtsnicht")["fehler"]
    # Noch nie gesendet: Aufzeichnung wartet auf den ersten Wert
    s = ein.w("aufzeichnung_starten", agent="x1", topic="agent/test/neu", zweck=ZWECK, quelle="Miniserver")
    assert s["neu"] and "Name noch nicht gesendet" in s["hinweise"][0]
    assert senden(ein, "agent/test/neu", "5") == "OK aufgezeichnet" and werte("agent/test/neu") == [5.0]
    # Ohne Quelle gilt der erste aktive MQTT-Broker, auch wenn die HTTP-Quelle die kleinere id hat
    mqtt = sql("INSERT INTO broker (name, host, port) VALUES ('Test', '127.0.0.1', 1) RETURNING id")[0][0]
    assert mqtt > ein.quelle["id"]
    assert ein.w("topics_durchsuchen")["broker"] == {"id": mqtt, "name": "Test", "typ": "mqtt"}
    # Mehrdeutiger Name: broker_id verlangen
    sql("INSERT INTO broker (name, host, port) VALUES ('Miniserver', '127.0.0.1', 2)", fetch=False)
    assert "mehrdeutig" in ein.w("topics_durchsuchen", quelle="Miniserver")["fehler"]


def test_auf_topic_warten_http_namen(ein):
    from fastapi.testclient import TestClient
    from app.api.main import app
    senden(ein, "agent/test/alt", "1")
    nichts = ein.w("auf_topic_warten", topic="agent/test/gibtsnicht", sekunden=1, quelle="Miniserver")
    assert nichts["gefunden"] is False and nichts["broker"]["typ"] == "http"

    def spaeter():   # zweiter Client im eigenen Thread, wie der Miniserver von außen
        TestClient(app).get(f"/eingang/{ein.schluessel}/agent/test/neu?wert=7.25", headers=LOX)
    threading.Timer(2.0, spaeter).start()
    r = ein.w("auf_topic_warten", praefix="agent/test/", sekunden=20, quelle="Miniserver")
    assert r["gefunden"] is True and [t["topic"] for t in r["topics"]] == ["agent/test/neu"]
    assert r["topics"][0]["letzter_wert"] == "7.25" and 1 <= r["gewartet_sekunden"] < 20 and r["quelle"] == "http-eingang"
    sofort = ein.w("auf_topic_warten", topic="agent/test/alt", sekunden=20, quelle="Miniserver")
    assert sofort["gefunden"] is True and sofort["gewartet_sekunden"] < 2


def test_rolle_sieht_keinen_schluessel_hash(ein):
    senden(ein, "heizung/vorlauf", "21.5")
    with als_agent() as c:
        assert c.execute("SELECT id, name, aktiv, typ FROM broker").fetchall() == [(ein.quelle["id"], "Miniserver", True, "http")]
        assert c.execute("SELECT broker_id, name, letzter FROM eingang_name").fetchall() == \
            [(ein.quelle["id"], "heizung/vorlauf", "21.5")]
        for stmt in ("SELECT schluessel_hash FROM broker", "SELECT * FROM broker", "SELECT erlaubte_ips FROM broker",
                     "SELECT schluessel_erneuert FROM broker", "SELECT host FROM broker",
                     "UPDATE broker SET schluessel_hash='x'", "UPDATE broker SET direkt=true",
                     "INSERT INTO eingang_name (broker_id, name) VALUES (1, 'x')", "UPDATE eingang_name SET letzter='9'",
                     "DELETE FROM eingang_name"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt)
    assert sql("SELECT schluessel_hash FROM broker WHERE id=%s", (ein.quelle["id"],))[0][0] == ein.hash
    assert sql("SELECT count(*) FROM eingang_name")[0][0] == 1
    # Spaltenrechte stehen so im Katalog: am Broker genau id, name, aktiv, typ
    spalten = {r[0] for r in sql("SELECT column_name FROM information_schema.column_privileges WHERE grantee='agent_schreiber' "
                                 "AND table_name='broker' AND privilege_type='SELECT'")}
    assert spalten == {"id", "name", "aktiv", "typ"}
