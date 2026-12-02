"""UI and API for the agent marking. The browser part (direct link opens
the dashboard, badge "von Agent created") runs in the interaction pattern test (web/dev/interaction-test.mjs, group
"Agenten"), called by test_ui.py::test_interaction_patterns_in_browser."""
from conftest import PROJECT, create_broker, sql

WEB = PROJECT / "web"


def test_api_returns_label(api):
    bid = create_broker(api)["id"]
    user = api.post("/api/selection", json={"broker_id": bid, "pattern": "o/user"}).json()
    r = api.get(f"/api/series/{user['series_id']}").json()
    assert (r["created_by"], r["purpose"], r["meta_agent"]) == ("user", "", [])
    assert api.get("/api/selection").json()[0]["created_by"] == "user"
    sql("INSERT INTO dashboard (name, created_by, purpose) VALUES ('A', 'agent/x', 'Analysis')", fetch=False)
    d = api.get("/api/dashboards").json()[0]
    assert (d["created_by"], d["purpose"]) == ("agent/x", "Analysis")


def test_user_can_change_agent_entries(api):
    """User changes a field set by the agent: it then belongs to the user (meta_manual), including room and tags."""
    bid = create_broker(api)["id"]
    rid = api.post("/api/selection", json={"broker_id": bid, "pattern": "o/agent"}).json()["series_id"]
    sql("UPDATE series SET created_by='agent/x', purpose='Test', room='Bad', tags='{a}', unit='°C', "
        "meta_agent='{unit,room,tags}' WHERE id=%s", (rid,), fetch=False)
    r = api.patch(f"/api/series/{rid}", json={"room": "Küche", "tags": ["b"], "unit": "°C"}).json()
    assert r["meta_agent"] == ["unit"] and r["room"] == "Küche"
    assert sql("SELECT meta_manual FROM series WHERE id=%s", (rid,))[0][0] == ["room", "tags"]
    did = sql("INSERT INTO dashboard (name, created_by) VALUES ('Agent x', 'agent/x') RETURNING id")[0][0]
    assert api.put(f"/api/dashboards/{did}", json={"name": "Von Nutzer umbenannt", "layout": {"tiles": []}}).status_code == 200
    assert api.delete(f"/api/dashboards/{did}").status_code == 204          # user may also delete


def test_source_text_direct_link_and_badge():
    router = (WEB / "src" / "router.ts").read_text()
    store = (WEB / "src" / "store.tsx").read_text()
    assert "dashboard" in router and "range" in router and "location.replace(`#/dashboard/" in store
    # badge via the dictionaries (i18n/de.ts, i18n/en.ts)
    for file in ("Dashboard.tsx", "Settings.tsx"):
        assert "T.a.fromAgent" in (WEB / "src" / file).read_text()
    assert "T.settings.metaAgent" in (WEB / "src" / "Settings.tsx").read_text()
    de = (WEB / "src" / "i18n" / "de.ts").read_text()
    assert 'fromAgent: "von Agent angelegt"' in de and 'metaAgent: "vom Agenten"' in de
