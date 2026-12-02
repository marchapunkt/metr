"""Topic-Baum mit `erstmals`, gesichert in der Datenbank: nach einem Neustart des Collectors nicht leer. Gespeichert wird je Topic nur der letzte Wert, kein Verlauf."""
import os
import time

import pytest

from conftest import CollectorProzess, bereit, broker_anlegen, sql, verbunden, warte


def eintrag(api, bid, topic):
    return next((t for t in api.get(f"/api/broker/{bid}/baum").json().get("topics", []) if t["topic"] == topic), None)


@pytest.fixture
def sammler(frisch, tmp_path, schluessel, monkeypatch):
    """Collector mit kurzer Sicherungsfrist (1 s); kann beendet und neu gestartet werden."""
    monkeypatch.setenv("METR_TREE_SAVE_SECONDS", "1")
    laeufe = []

    def neu(sichern="1"):
        os.environ["METR_TREE_SAVE_SECONDS"] = sichern
        c = CollectorProzess(tmp_path / f"collector{len(laeufe)}.log", schluessel)
        c.start()
        laeufe.append(c)
        return c
    yield neu
    for c in laeufe:
        c.stop()


def test_erstmals_bleibt_und_baum_nach_neustart_nicht_leer(api, sammler, pub):
    erster = sammler()
    bid = broker_anlegen(api)["id"]
    verbunden(api, bid)
    bereit(api, bid, pub)
    pub("baum/nicht-retained", "17.5")          # nicht retained: käme nach einem Neustart erst mit der nächsten Nachricht
    e1 = warte(lambda: eintrag(api, bid, "baum/nicht-retained"), 10, 0.3, "Topic im Baum")
    assert e1["erstmals"].endswith(("+01:00", "+02:00")) and "." in e1["erstmals"]          # Millisekunden
    pub("baum/nicht-retained", "18.0")
    warte(lambda: eintrag(api, bid, "baum/nicht-retained")["anzahl"] == 2, 10, 0.3, "zweite Nachricht")
    assert eintrag(api, bid, "baum/nicht-retained")["erstmals"] == e1["erstmals"]   # erstmals ändert sich nicht
    # periodische Sicherung (1 s), dann harter Abbruch ohne Aufräumen (SIGKILL)
    warte(lambda: sql("SELECT wert, anzahl FROM topic_baum WHERE topic='baum/nicht-retained'") == [("18.0", 2)],
          10, 0.3, "Baum gesichert")
    erster.p.kill()
    erster.p.wait(10)
    sammler()                                     # neuer Collector, ohne dass eine neue Nachricht kommt
    verbunden(api, bid)
    e2 = warte(lambda: eintrag(api, bid, "baum/nicht-retained"), 10, 0.3, "Topic nach Neustart im Baum")
    assert (e2["wert"], e2["erstmals"], e2["anzahl"]) == ("18.0", e1["erstmals"], 2)
    pub("baum/nicht-retained", "19.0")
    warte(lambda: eintrag(api, bid, "baum/nicht-retained")["anzahl"] == 3, 10, 0.3, "neue Nachricht")
    assert eintrag(api, bid, "baum/nicht-retained")["erstmals"] == e1["erstmals"]


def test_beenden_sichert_den_letzten_stand(api, sammler, pub):
    c = sammler(sichern="3600")                    # keine periodische Sicherung im Testzeitraum
    bid = broker_anlegen(api)["id"]
    verbunden(api, bid)
    bereit(api, bid, pub)
    pub("baum/beim-beenden", "1")
    warte(lambda: eintrag(api, bid, "baum/beim-beenden"), 10, 0.3, "Topic im Baum")
    assert sql("SELECT count(*) FROM topic_baum WHERE topic='baum/beim-beenden'")[0][0] == 0
    c.p.terminate()                               # SIGTERM wie docker stop
    c.p.wait(10)
    assert sql("SELECT wert FROM topic_baum WHERE topic='baum/beim-beenden'") == [("1",)]


def test_anderes_ziel_laedt_den_alten_baum_nicht(api, sammler, pub):
    sammler()
    bid = broker_anlegen(api)["id"]
    verbunden(api, bid)
    bereit(api, bid, pub)
    sql("INSERT INTO topic_baum (broker_id, topic, quelle, erstmals, zeit, wert, typ, anzahl) "
        "VALUES (%s, 'fremd/alt', 'anderer-host:1883', now(), now(), '5', 'zahl', 1)", (bid,), fetch=False)
    sql("INSERT INTO topic_baum (broker_id, topic, quelle, erstmals, zeit, wert, typ, anzahl) "
        "VALUES (%s, 'uralt/topic', (SELECT host || ':' || port FROM broker WHERE id=%s), now() - interval '40 days', "
        "now() - interval '40 days', '5', 'zahl', 1)", (bid, bid), fetch=False)
    time.sleep(1.5)
    api.patch(f"/api/broker/{bid}", json={"name": "umbenannt"})   # neue Signatur: Verbindung und Baum neu laden
    # Neuladen beim Verbindungsaufbau löscht Topics, die älter als 30 Tage sind
    warte(lambda: sql("SELECT count(*) FROM topic_baum WHERE topic='uralt/topic'")[0][0] == 0, 15, 0.3, "Baum neu geladen")
    warte(lambda: eintrag(api, bid, "sync/probe") is not None, 15, 0.3, "gesicherte Topics wieder im Baum")
    assert eintrag(api, bid, "fremd/alt") is None and eintrag(api, bid, "uralt/topic") is None
    assert sql("SELECT count(*) FROM topic_baum WHERE topic='fremd/alt'")[0][0] == 1        # anderes Ziel: bleibt, wird nur nicht geladen


def test_json_mit_mehr_als_40_feldern(api, sammler, pub):
    """ems-esp sendet in boiler_data, solar_data und thermostat_data mehr als 40 Felder; vorher zeigte der Baum genau 40."""
    import json
    sammler()
    bid = broker_anlegen(api)["id"]
    verbunden(api, bid)
    bereit(api, bid, pub)
    nachricht = {f"feld{i:03d}": i * 0.5 for i in range(150)}
    nachricht["hk1"] = {"seltemp": 21.5, "modes": ["auto", "eco"], "info": {"ok": True}}
    pub("ems-esp/boiler_data", json.dumps(nachricht))
    e = warte(lambda: eintrag(api, bid, "ems-esp/boiler_data"), 10, 0.3, "JSON-Topic im Baum")
    assert e["typ"] == "json" and len(e["felder"]) == 154 and e["felder_gekuerzt"] is False
    assert e["felder"]["feld149"] == "74.5" and e["felder"]["hk1.seltemp"] == "21.5" and e["felder"]["hk1.modes.1"] == "eco"
    assert e["felder"]["hk1.info.ok"] == "True"
    # Speichergrenze: höchstens 500 Felder je Topic, darüber gekürzt und gekennzeichnet
    pub("gross/json", json.dumps({f"f{i}": i for i in range(800)}))
    g = warte(lambda: eintrag(api, bid, "gross/json"), 10, 0.3, "großes JSON im Baum")
    assert len(g["felder"]) == 500 and g["felder_gekuerzt"] is True
    # gesichert und nach Neustart wieder da (alle 154 Felder)
    warte(lambda: sql("SELECT (SELECT count(*) FROM jsonb_object_keys(felder)) FROM topic_baum WHERE topic='ems-esp/boiler_data'") == [(154,)],
          10, 0.3, "Felder gesichert")
