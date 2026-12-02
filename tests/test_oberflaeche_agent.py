"""Oberfläche und API zur Agenten-Kennzeichnung. Der Browser-Teil (Direktlink öffnet
das Dashboard, Abzeichen „von Agent angelegt“) läuft im Bedienmuster-Test (web/dev/bedienmuster-test.mjs, Gruppe
„Agenten“), aufgerufen von test_oberflaeche.py::test_bedienmuster_im_browser."""
from conftest import PROJEKT, broker_anlegen, sql

WEB = PROJEKT / "web"


def test_api_liefert_kennzeichnung(api):
    bid = broker_anlegen(api)["id"]
    nutzer = api.post("/api/auswahl", json={"broker_id": bid, "muster": "o/nutzer"}).json()
    r = api.get(f"/api/reihen/{nutzer['reihe_id']}").json()
    assert (r["angelegt_von"], r["zweck"], r["meta_agent"]) == ("nutzer", "", [])
    assert api.get("/api/auswahl").json()[0]["angelegt_von"] == "nutzer"
    sql("INSERT INTO dashboard (name, angelegt_von, zweck) VALUES ('A', 'agent/x', 'Analyse')", fetch=False)
    d = api.get("/api/dashboards").json()[0]
    assert (d["angelegt_von"], d["zweck"]) == ("agent/x", "Analyse")


def test_nutzer_kann_agenten_eintraege_aendern(api):
    """Nutzer ändert ein vom Agenten gesetztes Feld: es gehört danach Nutzer (meta_manuell), auch Raum und Tags."""
    bid = broker_anlegen(api)["id"]
    rid = api.post("/api/auswahl", json={"broker_id": bid, "muster": "o/agent"}).json()["reihe_id"]
    sql("UPDATE reihe SET angelegt_von='agent/x', zweck='Test', raum='Bad', tags='{a}', einheit='°C', "
        "meta_agent='{einheit,raum,tags}' WHERE id=%s", (rid,), fetch=False)
    r = api.patch(f"/api/reihen/{rid}", json={"raum": "Küche", "tags": ["b"], "einheit": "°C"}).json()
    assert r["meta_agent"] == ["einheit"] and r["raum"] == "Küche"
    assert sql("SELECT meta_manuell FROM reihe WHERE id=%s", (rid,))[0][0] == ["raum", "tags"]
    did = sql("INSERT INTO dashboard (name, angelegt_von) VALUES ('Agent x', 'agent/x') RETURNING id")[0][0]
    assert api.put(f"/api/dashboards/{did}", json={"name": "Von Nutzer umbenannt", "layout": {"kacheln": []}}).status_code == 200
    assert api.delete(f"/api/dashboards/{did}").status_code == 204          # Nutzer darf auch löschen


def test_quelltext_direktlink_und_abzeichen():
    router = (WEB / "src" / "router.ts").read_text()
    store = (WEB / "src" / "store.tsx").read_text()
    assert "dashboard" in router and "zeitraum" in router and "location.replace(`#/dashboard/" in store
    # Abzeichen über die Wörterbücher (texte/de.ts, texte/en.ts)
    for datei in ("Dashboard.tsx", "Settings.tsx"):
        assert "T.a.vonAgent" in (WEB / "src" / datei).read_text()
    assert "T.settings.metaAgent" in (WEB / "src" / "Settings.tsx").read_text()
    de = (WEB / "src" / "texte" / "de.ts").read_text()
    assert 'vonAgent: "von Agent angelegt"' in de and 'metaAgent: "vom Agenten"' in de
