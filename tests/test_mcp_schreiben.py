"""Schreibende MCP-Werkzeuge: je Werkzeug ein Fall und die Gegenproben
(Nutzer-Metadaten bleiben, fremde Auswahl bleibt, kein Lösch-Werkzeug, Rechte der Rolle agent_schreiber)."""
import json
import threading
import time
from datetime import datetime, timezone

import psycopg
import pytest

from conftest import MQTT_HOST, MQTT_PORT, sql, warte
from test_mcp import BROKER_PW, LESER_PW, mcp  # noqa: F401 (Fixture)

AGENT_PW = "agent-geheim-2468"
ZWECK = "Testanalyse Heizkurve"
SCHREIBEND = {"topics_durchsuchen", "aufzeichnung_starten", "aufzeichnung_beenden", "metadaten_setzen",
              "diagramm_anlegen", "auf_topic_warten"}
LESEND = {"reihen_suchen", "werte_abfragen", "korrelieren", "zeitraeume_vergleichen", "auffaelligkeiten_finden", "kosten_berechnen"}


@pytest.fixture
def m(mcp, monkeypatch):  # noqa: F811
    from app import db
    monkeypatch.setenv("METR_AGENT_PASSWORD", AGENT_PW)
    db.anwenden(LESER_PW, AGENT_PW)
    def werkzeug(_werkzeug, **args):   # eigener Parametername: Werkzeuge haben selbst ein Argument "name"
        antwort = mcp.rpc("tools/call", {"name": _werkzeug, "arguments": args})
        roh = json.dumps(antwort, ensure_ascii=False)
        assert AGENT_PW not in roh and LESER_PW not in roh and BROKER_PW not in roh and "passwort_enc" not in roh
        res = antwort["result"]
        assert not res.get("isError"), roh
        return res.get("structuredContent") or json.loads(res["content"][0]["text"])
    mcp.w = werkzeug
    return mcp


@pytest.fixture
def broker():
    return sql("INSERT INTO broker (name, host, port) VALUES ('Test', %s, %s) RETURNING id", (MQTT_HOST, MQTT_PORT))[0][0]


@pytest.fixture
def live(m, broker, collector, pub):
    """MCP mit laufendem Collector am Test-Broker; wartet, bis das Abonnement steht."""
    def da():
        pub("sync/probe", "1")
        return any(t["topic"] == "sync/probe" for t in m.w("topics_durchsuchen", praefix="sync/").get("topics", []))
    warte(da, 25, 0.5, "Abonnement des Collectors")
    return m


def als_agent():
    from app import mcp_schreiben
    return psycopg.connect(mcp_schreiben.agent_url(), autocommit=True)


# ---------- Werkzeugliste ----------
def test_werkzeugliste_ohne_loeschen(m):
    tools = m.rpc("tools/list")["result"]["tools"]
    namen = {t["name"] for t in tools}
    assert namen == LESEND | SCHREIBEND
    assert not [n for n in namen if any(x in n for x in ("loesch", "lösch", "delete", "entfern", "drop"))]
    beschr = {t["name"]: t["description"] for t in tools}
    assert "loxone/agent/<purpose>/<quantity>" in beschr["aufzeichnung_starten"]
    assert "only the user can delete" in beschr["aufzeichnung_beenden"]
    assert "user" in beschr["metadaten_setzen"] and "link" in beschr["diagramm_anlegen"]
    anleitung = m.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "t", "version": "1"}})["result"]["instructions"]
    assert "aufzeichnung_starten" in anleitung and "There is no delete" in anleitung


def test_ohne_agent_passwort_klare_meldung(m, monkeypatch, broker):
    monkeypatch.delenv("METR_AGENT_PASSWORD")
    r = m.w("aufzeichnung_starten", agent="testagent", topic="a/b", zweck=ZWECK)
    assert "nicht eingerichtet" in r["fehler"]


# ---------- topics_durchsuchen, auf_topic_warten ----------
def test_topics_durchsuchen(live, pub):
    pub("loxone/agent/heizkurve/vorlauf", "41.5")
    pub("ems/kessel", json.dumps({"curflowtemp": 48.2, "modus": "auto"}))
    pub("text/meldung", "Hallo")
    warte(lambda: live.w("topics_durchsuchen", praefix="text/")["anzahl"] == 1, 10, 0.3, "Topics im Baum")
    r = live.w("topics_durchsuchen", praefix="loxone/agent/")
    assert r["anzahl"] == 1 and r["quelle"] == "collector" and r["zeitzone"] == "Europe/Berlin"
    t = r["topics"][0]
    assert (t["topic"], t["letzter_wert"], t["typ"]) == ("loxone/agent/heizkurve/vorlauf", "41.5", "zahl")
    assert t["erstmals"].endswith(("+01:00", "+02:00")) and t["aufzeichnung"] == []
    j = live.w("topics_durchsuchen", text="curflowtemp")["topics"]
    assert len(j) == 1 and j[0]["typ"] == "json" and j[0]["json_felder"]["curflowtemp"] == "48.2"
    assert "loxone/agent/<zweck>/<größe>" in r["hinweis"]
    zukunft = datetime.now(timezone.utc).replace(year=2099).isoformat()
    assert live.w("topics_durchsuchen", nur_neu_seit=zukunft)["anzahl"] == 0
    assert "fehler" in live.w("topics_durchsuchen", broker_id=9999)


def test_auf_topic_warten(live, pub):
    t0 = time.monotonic()
    nichts = live.w("auf_topic_warten", topic="loxone/agent/test/gibtsnicht", sekunden=2)
    assert nichts["gefunden"] is False and nichts["gewartet_sekunden"] >= 2 and time.monotonic() - t0 < 8
    pub("loxone/agent/test/alt", "1")
    warte(lambda: live.w("topics_durchsuchen", praefix="loxone/agent/test/")["anzahl"] == 1, 10, 0.3, "altes Topic")
    time.sleep(1.0)
    threading.Timer(2.0, lambda: pub("loxone/agent/test/neu", "7.25")).start()
    r = live.w("auf_topic_warten", praefix="loxone/agent/test/", sekunden=20)
    # nur das neue Topic zählt (erstmals nach Aufrufbeginn), das alte nicht
    assert r["gefunden"] is True and [t["topic"] for t in r["topics"]] == ["loxone/agent/test/neu"]
    assert 1 <= r["gewartet_sekunden"] < 20 and r["topics"][0]["letzter_wert"] == "7.25"
    sofort = live.w("auf_topic_warten", topic="loxone/agent/test/alt", sekunden=20)
    assert sofort["gefunden"] is True and sofort["gewartet_sekunden"] < 2
    assert "fehler" in live.w("auf_topic_warten", topic="a", praefix="b")


# ---------- aufzeichnung_starten ----------
def test_aufzeichnung_starten_idempotent_gekennzeichnet_und_zeichnet_auf(live, pub):
    pub("loxone/agent/heizkurve/vorlauf", "40.0")
    warte(lambda: live.w("topics_durchsuchen", praefix="loxone/agent/")["anzahl"] == 1, 10, 0.3, "Topic")
    r = live.w("aufzeichnung_starten", agent="TestAgent", topic="loxone/agent/heizkurve/vorlauf", zweck=ZWECK,
               einheit="°C", raum="Heizraum")
    assert r["neu"] is True and r["angelegt_von"] == "agent/testagent" and r["metadaten"]["gesetzt"] == {"einheit": "°C", "raum": "Heizraum"}
    assert sql("SELECT angelegt_von, zweck FROM auswahl WHERE id=%s", (r["auswahl_id"],))[0] == ("agent/testagent", ZWECK)
    assert sql("SELECT angelegt_von, zweck, einheit, meta_agent FROM reihe WHERE id=%s", (r["reihe_id"],))[0] == \
        ("agent/testagent", ZWECK, "°C", ["einheit", "raum"])
    noch = live.w("aufzeichnung_starten", agent="testagent", topic="loxone/agent/heizkurve/vorlauf", zweck=ZWECK)
    assert (noch["neu"], noch["auswahl_id"], noch["reihe_id"]) == (False, r["auswahl_id"], r["reihe_id"])
    assert sql("SELECT count(*) FROM auswahl")[0][0] == 1
    # der Collector zeichnet die neuen Werte auf
    warte(lambda: (pub("loxone/agent/heizkurve/vorlauf", "41.25") or True) and
          sql("SELECT count(*) FROM messwert WHERE reihe_id=%s", (r["reihe_id"],))[0][0] >= 1, 15, 0.5, "Werte gespeichert")
    assert sql("SELECT art FROM ereignis WHERE art='agent_aufzeichnung'")
    # Lesewerkzeuge zeigen die Kennzeichnung
    s = live.w("reihen_suchen", text="vorlauf")["reihen"][0]
    assert (s["angelegt_von"], s["zweck"], s["einheit"]) == ("agent/testagent", ZWECK, "°C")


def test_aufzeichnung_starten_prueft_eingaben(live, pub):
    pub("ems/kessel", json.dumps({"curflowtemp": 48.2}))
    pub("text/meldung", "Hallo")
    warte(lambda: live.w("topics_durchsuchen", text="kessel")["anzahl"] == 1 and
          live.w("topics_durchsuchen", text="meldung")["anzahl"] == 1, 10, 0.3, "Topics")
    f = lambda **kw: live.w("aufzeichnung_starten", **{"agent": "testagent", "zweck": ZWECK, **kw}).get("fehler", "")  # noqa: E731
    assert "curflowtemp" in f(topic="ems/kessel")                     # JSON ohne Feld: Felder werden genannt
    assert "Text" in f(topic="text/meldung")
    assert "Muster" in f(topic="loxone/+/vorlauf") and "Muster" in f(topic="loxone/#")
    assert "agent" in f(topic="a/b", agent="Böser Name!")
    assert "zweck" in live.w("aufzeichnung_starten", agent="testagent", topic="a/b", zweck="")["fehler"]
    ok = live.w("aufzeichnung_starten", agent="testagent", topic="ems/kessel", feld="curflowtemp", zweck=ZWECK)
    assert ok["neu"] is True and not ok["hinweise"]
    spaeter = live.w("aufzeichnung_starten", agent="testagent", topic="loxone/agent/kommt/noch", zweck=ZWECK)
    assert spaeter["neu"] is True and "noch nicht gesehen" in spaeter["hinweise"][0]


# ---------- aufzeichnung_beenden ----------
def test_beenden_nur_eigene_werte_bleiben(m, broker):
    nutzer = m.post("/api/auswahl", json={"broker_id": broker, "muster": "nutzer/topic"}).json()
    anderer = m.w("aufzeichnung_starten", agent="anderer", topic="x/anderer", zweck=ZWECK)
    eigen = m.w("aufzeichnung_starten", agent="testagent", topic="x/eigen", zweck=ZWECK)
    sql("INSERT INTO messwert (reihe_id, zeit, wert) VALUES (%s, now(), 1.5)", (eigen["reihe_id"],), fetch=False)
    assert "nutzer angelegt" in m.w("aufzeichnung_beenden", agent="testagent", auswahl_id=nutzer["id"])["fehler"]
    assert "agent/anderer" in m.w("aufzeichnung_beenden", agent="testagent", topic="x/anderer")["fehler"]
    assert sql("SELECT count(*) FROM auswahl")[0][0] == 3                     # nichts beendet
    r = m.w("aufzeichnung_beenden", agent="testagent", auswahl_id=eigen["auswahl_id"])
    assert r["beendet"] is True and r["reihe_ids"] == [eigen["reihe_id"]]
    assert sql("SELECT count(*) FROM auswahl")[0][0] == 2
    assert sql("SELECT count(*) FROM messwert WHERE reihe_id=%s", (eigen["reihe_id"],))[0][0] == 1   # Werte bleiben
    assert m.get(f"/api/reihen/{eigen['reihe_id']}").json()["beendet"] is True
    assert "Keine solche" in m.w("aufzeichnung_beenden", agent="testagent", auswahl_id=eigen["auswahl_id"])["fehler"]
    assert anderer["neu"]


# ---------- metadaten_setzen ----------
def test_nutzer_metadaten_bleiben(m, broker):
    rid = m.w("aufzeichnung_starten", agent="testagent", topic="haus/bad/temp", zweck=ZWECK)["reihe_id"]
    # Nutzer setzt Einheit und Raum in der Oberfläche
    assert m.patch(f"/api/reihen/{rid}", json={"einheit": "K", "raum": "Keller"}).status_code == 200
    r = m.w("metadaten_setzen", agent="testagent", reihe_id=rid, einheit="°C", raum="Bad", beschreibung="Badtemperatur",
            tags=["klima"])
    assert r["gesetzt"] == {"beschreibung": "Badtemperatur", "tags": ["klima"]}
    assert set(r["abgelehnt"]) == {"einheit", "raum"} and "Nutzer" in r["abgelehnt"]["einheit"]
    assert sql("SELECT einheit, raum, beschreibung, meta_agent, meta_manuell FROM reihe WHERE id=%s", (rid,))[0] == \
        ("K", "Keller", "Badtemperatur", ["beschreibung", "tags"], ["einheit", "raum"])
    # Agenten-Feld darf derselbe oder ein anderer Agent nachbessern ...
    assert m.w("metadaten_setzen", agent="zweiter", reihe_id=rid, beschreibung="Bad, Decke")["gesetzt"] == {"beschreibung": "Bad, Decke"}
    # ... bis Nutzer es ändert: dann gehört es Nutzer
    m.patch(f"/api/reihen/{rid}", json={"beschreibung": "Bad (Nutzer)"})
    nach = m.get(f"/api/reihen/{rid}").json()
    assert "beschreibung" not in nach["meta_agent"] and nach["meta_agent"] == ["tags"]
    assert "beschreibung" in m.w("metadaten_setzen", agent="testagent", reihe_id=rid, beschreibung="x")["abgelehnt"]
    # Feld, das schon vor der Kennzeichnung belegt war (nicht automatisch, nicht vom Agenten), bleibt ebenfalls
    sql("UPDATE reihe SET name='Bad alt' WHERE id=%s", (rid,), fetch=False)
    assert "schon belegt" in m.w("metadaten_setzen", agent="testagent", reihe_id=rid, name="Neu")["abgelehnt"]["name"]
    assert "fehler" in m.w("metadaten_setzen", agent="testagent", reihe_id=rid)
    assert "fehler" in m.w("metadaten_setzen", agent="testagent", reihe_id=99999, einheit="W")


def test_datenbank_sperrt_nutzers_felder_auch_ohne_werkzeug(m, broker):
    rid = m.w("aufzeichnung_starten", agent="testagent", topic="haus/flur/temp", zweck=ZWECK)["reihe_id"]
    m.patch(f"/api/reihen/{rid}", json={"einheit": "K"})
    with als_agent() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="Nutzer"):
            c.execute("UPDATE reihe SET einheit='°C' WHERE id=%s", (rid,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE reihe SET meta_manuell='{}' WHERE id=%s", (rid,))
        c.execute("UPDATE reihe SET beschreibung='erlaubt' WHERE id=%s", (rid,))
    assert sql("SELECT einheit, beschreibung FROM reihe WHERE id=%s", (rid,))[0] == ("K", "erlaubt")


# ---------- Rechte der Rolle ----------
def test_rolle_agent_schreiber_hat_nur_die_noetigen_rechte(m, broker):
    nutzer = m.post("/api/auswahl", json={"broker_id": broker, "muster": "nutzer/x"}).json()
    sql("INSERT INTO messwert (reihe_id, zeit, wert) VALUES (%s, now(), 2)", (nutzer["reihe_id"],), fetch=False)
    m.post("/api/dashboards", json={"name": "Nutzer", "layout": {"kacheln": []}})
    with als_agent() as c:
        for stmt in ("DELETE FROM messwert", "DELETE FROM reihe", "DELETE FROM dashboard", "DELETE FROM broker",
                     "INSERT INTO messwert (reihe_id, zeit, wert) VALUES (1, now(), 1)", "TRUNCATE auswahl",
                     "SELECT passwort_enc FROM broker", "SELECT host FROM broker", "SELECT * FROM ereignis",
                     "UPDATE auswahl SET aktiv=false", "UPDATE dashboard SET name='x'", "CREATE TABLE boese (a int)",
                     "INSERT INTO auswahl (broker_id, muster, angelegt_von) VALUES (1, 'y', 'nutzer')"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt)
        # Zeilenregel: Nutzers Auswahl ist für die Rolle nicht löschbar (0 Zeilen), sie bleibt
        assert c.execute("DELETE FROM auswahl WHERE id=%s", (nutzer["id"],)).rowcount == 0
    assert sql("SELECT count(*) FROM auswahl WHERE id=%s", (nutzer["id"],))[0][0] == 1
    assert sql("SELECT count(*) FROM messwert")[0][0] == 1


def test_schema_und_rollen_idempotent(m):
    from app import db
    for _ in range(2):
        db.anwenden(LESER_PW, AGENT_PW)
    assert sql("SELECT count(*) FROM pg_policies WHERE tablename='auswahl'")[0][0] == 3
    assert sql("SELECT rolcanlogin FROM pg_roles WHERE rolname='agent_schreiber'")[0][0] is True


# ---------- diagramm_anlegen ----------
def test_diagramm_anlegen_achsen_link_idempotent(m, broker):
    rid = {}
    for n, (topic, einheit) in enumerate((("t/vorlauf", "°C"), ("t/ruecklauf", "°C"), ("t/ventil", "%"), ("t/leistung", "W"))):
        rid[topic] = m.w("aufzeichnung_starten", agent="testagent", topic=topic, zweck=ZWECK, einheit=einheit)["reihe_id"]
    d = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Heizkurve",
            reihen=[rid["t/vorlauf"], rid["t/ventil"], rid["t/ruecklauf"]], zeitraum="7d")
    assert d["neu"] is True and d["dashboard"] == "Agent testagent"
    assert d["link"] == f"https://statistik.example:3563/#/dashboard/{d['dashboard_id']}?zeitraum=7d"
    assert d["achsen"] == {"°C": "links", "%": "rechts"}
    assert [x["reihe_id"] for x in d["reihen"]] == [rid["t/vorlauf"], rid["t/ventil"], rid["t/ruecklauf"]] and all(x["alias"] for x in d["reihen"])
    dash = next(x for x in m.get("/api/dashboards").json() if x["id"] == d["dashboard_id"])
    assert (dash["angelegt_von"], dash["zweck"]) == ("agent/testagent", ZWECK)
    k = dash["layout"]["kacheln"][0]
    assert [(r["reiheId"], r["achse"]) for r in k["reihen"]] == [(str(rid["t/vorlauf"]), "links"), (str(rid["t/ventil"]), "rechts"),
                                                                 (str(rid["t/ruecklauf"]), "links")]
    assert k["angelegtVon"] == "agent/testagent" and k["zweck"] == ZWECK and k["breit"] is True
    # gleiche Anfrage: nichts Neues; zweites Diagramm: gleiches Agenten-Dashboard
    gleich = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Heizkurve",
                 reihen=[rid["t/ruecklauf"], rid["t/vorlauf"], rid["t/ventil"]])
    assert gleich["neu"] is False and gleich["kachel_id"] == d["kachel_id"]
    zwei = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Leistung", reihen=[rid["t/leistung"]])
    assert zwei["dashboard_id"] == d["dashboard_id"]
    assert len(m.get("/api/dashboards").json()) == 1
    # Prüfungen: drei Einheiten, unbekannte Reihe, Zeitraum, leere Liste
    assert "Einheiten" in m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="x",
                              reihen=[rid["t/vorlauf"], rid["t/ventil"], rid["t/leistung"]])["fehler"]
    assert "nicht gefunden" in m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="x", reihen=[99999])["fehler"]
    assert "zeitraum" in m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="x", reihen=[rid["t/vorlauf"]], zeitraum="3d")["fehler"]
    tag = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Heute", reihen=[rid["t/vorlauf"]], zeitraum="tag")
    assert tag["neu"] is True and tag["link"].endswith(f"/#/dashboard/{tag['dashboard_id']}?zeitraum=tag")
    assert "fehler" in m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="x", reihen=[])


def test_diagramm_anlegen_lange_zeitraeume_frei_und_vergleich(m, broker):
    """Erweiterung Zeiträume: woche, monat, jahr, 30d, 365d, frei mit von/bis, Vergleich fest oder wie Dashboard."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    heute = datetime.now(ZoneInfo("Europe/Berlin")).date()
    rid = m.w("aufzeichnung_starten", agent="testagent", topic="z/eins", zweck=ZWECK, einheit="°C")["reihe_id"]
    basis = "https://statistik.example:3563/#/dashboard/"
    for z in ("woche", "monat", "jahr", "30d", "365d"):
        d = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel=f"Zeitraum {z}", reihen=[rid], zeitraum=z)
        assert d["neu"] is True and d["link"] == f"{basis}{d['dashboard_id']}?zeitraum={z}", d
    f = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Frei", reihen=[rid], zeitraum="frei",
            von="2026-11-01", bis="2026-11-15", vergleich="vorwoche")
    assert f["link"] == f"{basis}{f['dashboard_id']}?zeitraum=frei&von=2026-11-01&bis=2026-11-15&vergleich=vorwoche", f
    k = next(x for x in m.get("/api/dashboards").json()[0]["layout"]["kacheln"] if x["titel"] == "Frei")
    assert k["vergleich"] == "vorwoche"                       # fest für diese Kachel gespeichert
    mo = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Oktober", reihen=[rid], zeitraum="monat", von="2026-10-15", vergleich=True)
    assert mo["link"].endswith("?zeitraum=monat&von=2026-10-15")   # true: wie im Dashboard gewählt (Standard Vortag, entfällt)
    assert next(x for x in m.get("/api/dashboards").json()[0]["layout"]["kacheln"] if x["titel"] == "Oktober")["vergleich"] is True
    vj = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Jahr gegen Vorjahr", reihen=[rid], zeitraum="jahr", vergleich="vorjahr")
    assert vj["link"].endswith("?zeitraum=jahr&vergleich=vorjahr")
    # Prüfungen
    fehler = lambda **kw: m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="x", reihen=[rid], **kw)["fehler"]
    assert "von und bis" in fehler(zeitraum="frei", von="2026-11-01")
    assert "JJJJ-MM-TT" in fehler(zeitraum="frei", von="01.11.2026", bis="2026-11-15")
    assert "nach bis" in fehler(zeitraum="frei", von="2026-11-15", bis="2026-11-01")
    assert "Zukunft" in fehler(zeitraum="frei", von=str(heute), bis=str(heute.replace(year=heute.year + 1)))
    assert "nur mit zeitraum frei" in fehler(zeitraum="30d", von="2026-11-01")
    assert "nur mit zeitraum frei" in fehler(zeitraum="monat", bis="2026-11-30")
    assert "vergleich" in fehler(zeitraum="monat", vergleich="gestern")
    assert "JJJJ-MM-TT" in fehler(zeitraum="frei", von="2027-02-29", bis="2027-03-01")   # kein Schaltjahr
    # Beschreibung nennt die neuen Werte
    werkzeug = next(t for t in m.rpc("tools/list")["result"]["tools"] if t["name"] == "diagramm_anlegen")
    assert "365d" in werkzeug["description"] and "vorjahr" in werkzeug["description"] and {"von", "bis"} <= set(werkzeug["inputSchema"]["properties"])


def test_diagramm_in_nutzers_dashboard_laesst_seine_kacheln(m, broker):
    rid = m.w("aufzeichnung_starten", agent="testagent", topic="t/a", zweck=ZWECK)["reihe_id"]
    nutzer = {"kacheln": [{"id": "k1", "titel": "Nutzer", "reihen": [], "vergleich": False, "breit": False}], "eigen": 1}
    did = m.post("/api/dashboards", json={"name": "Nutzers", "layout": nutzer}).json()["id"]
    d = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Agent", reihen=[rid], dashboard_id=did)
    dash = next(x for x in m.get("/api/dashboards").json() if x["id"] == did)
    assert d["dashboard_id"] == did and dash["angelegt_von"] == "nutzer"
    assert dash["layout"]["kacheln"][0] == nutzer["kacheln"][0] and dash["layout"]["eigen"] == 1
    assert [k["titel"] for k in dash["layout"]["kacheln"]] == ["Nutzer", "Agent"]
    assert "nicht gefunden" in m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="x", reihen=[rid],
                                   dashboard_id=9999)["fehler"]


# ---------- Linienfarbe je Reihe (Palette, nicht Theme) ----------
def test_farbe_der_reihe_nutzer_vor_agent(m, broker):
    rid = m.w("aufzeichnung_starten", agent="testagent", topic="haus/kueche/temp", zweck=ZWECK)["reihe_id"]
    assert m.get(f"/api/reihen/{rid}").json()["farbe"] is None                      # automatisch
    # Agent darf eine Palettenfarbe setzen (Name oder Hex), keine fremde
    assert m.w("metadaten_setzen", agent="testagent", reihe_id=rid, farbe="gruen")["gesetzt"] == {"farbe": "#4fe39a"}
    assert "Palette" in m.w("metadaten_setzen", agent="testagent", reihe_id=rid, farbe="#123456")["fehler"]
    # Nutzer wählt eine Farbe: gehört ihm, der Agent ändert sie nicht mehr (Werkzeug und Datenbank)
    assert m.patch(f"/api/reihen/{rid}", json={"farbe": "rosa"}).json()["farbe"] == "#ff7a93"
    assert m.patch(f"/api/reihen/{rid}", json={"farbe": "lila"}).status_code == 422
    assert "farbe" in m.w("metadaten_setzen", agent="testagent", reihe_id=rid, farbe="blau")["abgelehnt"]
    with als_agent() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE reihe SET farbe='#7db4ff' WHERE id=%s", (rid,))
    assert sql("SELECT farbe, meta_manuell FROM reihe WHERE id=%s", (rid,))[0] == ("#ff7a93", ["farbe"])
    # Automatisch: Farbe weg und wieder frei
    assert m.patch(f"/api/reihen/{rid}", json={"farbe": "auto"}).json()["farbe"] is None
    assert sql("SELECT meta_manuell FROM reihe WHERE id=%s", (rid,))[0][0] == []
    d = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Küche", reihen=[rid], farben=["dunkelblau"])
    assert d["farben"] == {str(rid): "gesetzt"} and m.get(f"/api/reihen/{rid}").json()["farbe"] == "#1d4ed8"
    assert "fehler" in m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Küche 2", reihen=[rid], farben=["neon"])


def test_palette_gleich_in_python_und_oberflaeche():
    import pathlib
    import re
    from app import farben
    ts = (pathlib.Path(__file__).resolve().parents[1] / "web" / "src" / "farbe.ts").read_text()
    paare = re.findall(r'\{ id: "(\w+)", hex: "(#[0-9a-f]{6})"', ts)
    assert dict(paare) == farben.PALETTE and len(paare) == 12
    themes = (pathlib.Path(__file__).resolve().parents[1] / "web" / "dev" / "themes-mqtt.mjs").read_text()
    assert all(f'{k}: "{v}"' in themes for k, v in farben.PALETTE.items())


# ---------- Kennzahlen (optional bei diagramm_anlegen und metadaten_setzen) ----------
def test_kennzahlen_per_agent_setzen(m, broker):
    rid = [m.w("aufzeichnung_starten", agent="testagent", topic=f"k/{n}", zweck=ZWECK, einheit="°C")["reihe_id"] for n in range(3)]
    d = m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Mit Kennzahlen", reihen=[rid[0]], kennzahlen=[rid[0], rid[1]])
    dash = next(x for x in m.get("/api/dashboards").json() if x["id"] == d["dashboard_id"])
    assert dash["layout"]["kennzahlen"] == [str(rid[0]), str(rid[1])]
    # metadaten_setzen ergänzt im Agenten-Dashboard; Vorhandenes und Reihenfolge bleiben, nichts doppelt
    e = m.w("metadaten_setzen", agent="testagent", reihe_id=rid[2], kennzahlen=[rid[2], rid[0]])
    assert e["kennzahlen"]["dashboard_id"] == d["dashboard_id"] and e["kennzahlen"]["reihen"] == [str(rid[0]), str(rid[1]), str(rid[2])]
    assert "nicht gefunden" in m.w("metadaten_setzen", agent="testagent", reihe_id=rid[2], kennzahlen=[99999])["fehler"]
    assert "höchstens" in m.w("diagramm_anlegen", agent="testagent", zweck=ZWECK, titel="Zu viele", reihen=[rid[0]], kennzahlen=list(range(1, 10)))["fehler"]
    assert "Mindestens ein Feld" in m.w("metadaten_setzen", agent="testagent", reihe_id=rid[2])["fehler"]


# ---------- Art per Agent: Zähler setzen, vorhandene Werte neu bewertet, Nutzer hat Vorrang ----------
def test_art_per_agent_setzen_bewertet_werte_neu(m, broker):
    from datetime import timedelta
    r = m.w("aufzeichnung_starten", agent="testagent", topic="pv/yieldday", zweck=ZWECK)
    rid = r["reihe_id"]
    t = datetime(2026, 11, 20, 20, tzinfo=timezone.utc)
    with psycopg.connect(__import__("conftest").DB_URL, autocommit=True) as c:
        c.cursor().executemany("INSERT INTO messwert (reihe_id, zeit, wert) VALUES (%s,%s,%s)",
                               [(rid, t + timedelta(hours=h), v) for h, v in ((0, 3.0), (1, 3.3), (5, 0.0), (6, 0.0), (12, 1.2))])
    erg = m.w("metadaten_setzen", agent="testagent", reihe_id=rid, art="zaehler")
    assert erg["gesetzt"] == {"art": "zaehler"} and m.get(f"/api/reihen/{rid}").json()["art"] == "zaehler"
    assert [d for (d,) in sql("SELECT delta FROM messwert WHERE reihe_id=%s ORDER BY zeit", (rid,))] == [None, pytest.approx(0.3), 0.0, 0.0, pytest.approx(1.2)]
    assert "art" in sql("SELECT meta_agent FROM reihe WHERE id=%s", (rid,))[0][0]
    assert "fehler" in m.w("metadaten_setzen", agent="testagent", reihe_id=rid, art="summe")
    # Nutzer wählt Momentwert: Agent kann die Art danach nicht mehr ändern (Werkzeug und Datenbank)
    m.patch(f"/api/reihen/{rid}", params={"warten": "true"}, json={"art": "momentwert"})
    assert "art" in m.w("metadaten_setzen", agent="testagent", reihe_id=rid, art="zaehler")["abgelehnt"]
    zweit = m.w("aufzeichnung_starten", agent="testagent", topic="pv/yieldday", zweck=ZWECK, art="zaehler")
    assert any("Nutzer gewählt" in h for h in zweit["hinweise"]) and m.get(f"/api/reihen/{rid}").json()["art"] == "momentwert"
    with als_agent() as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="Nutzer"):
            c.execute("UPDATE reihe SET art='zaehler' WHERE id=%s", (rid,))
        for stmt in ("UPDATE reihe SET preis_art='fest' WHERE id=%s", "UPDATE reihe SET richtung='erzeugung' WHERE id=%s",
                     "UPDATE messwert SET delta=1 WHERE reihe_id=%s"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt, (rid,))
    # aufzeichnung_starten mit art an einer Reihe, deren Art niemand gewählt hat: wird gesetzt
    neu = m.w("aufzeichnung_starten", agent="testagent", topic="ems/burnstarts", zweck=ZWECK)
    noch = m.w("aufzeichnung_starten", agent="testagent", topic="ems/burnstarts", zweck=ZWECK, art="zaehler")
    assert noch["reihe_id"] == neu["reihe_id"] and noch["metadaten"]["gesetzt"] == {"art": "zaehler"}
    assert m.get(f"/api/reihen/{neu['reihe_id']}").json()["art"] == "zaehler"
