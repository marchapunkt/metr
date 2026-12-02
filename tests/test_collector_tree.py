"""Topic tree with `erstmals`, backed up in the database: not empty after a collector restart. Only the last value is stored per topic, no history."""
import os
import time

import pytest

from conftest import CollectorProcess, ready, create_broker, sql, connected, wait


def entry(api, bid, topic):
    return next((t for t in api.get(f"/api/broker/{bid}/tree").json().get("topics", []) if t["topic"] == topic), None)


@pytest.fixture
def collector(fresh, tmp_path, key, monkeypatch):
    """Collector with a short backup interval (1 s); can be stopped and restarted."""
    monkeypatch.setenv("METR_TREE_SAVE_SECONDS", "1")
    runs = []

    def new_value(back_up="1"):
        os.environ["METR_TREE_SAVE_SECONDS"] = back_up
        c = CollectorProcess(tmp_path / f"collector{len(runs)}.log", key)
        c.start()
        runs.append(c)
        return c
    yield new_value
    for c in runs:
        c.stop()


def test_first_seen_stays_and_tree_not_empty_after_restart(api, collector, pub):
    first = collector()
    bid = create_broker(api)["id"]
    connected(api, bid)
    ready(api, bid, pub)
    pub("tree/nicht-retained", "17.5")          # not retained: after a restart it would only arrive with the next message
    e1 = wait(lambda: entry(api, bid, "tree/nicht-retained"), 10, 0.3, "topic in the tree")
    assert e1["first_seen"].endswith(("+01:00", "+02:00")) and "." in e1["first_seen"]          # milliseconds
    pub("tree/nicht-retained", "18.0")
    wait(lambda: entry(api, bid, "tree/nicht-retained")["count"] == 2, 10, 0.3, "second message")
    assert entry(api, bid, "tree/nicht-retained")["first_seen"] == e1["first_seen"]   # first_seen does not change
    # periodic backup (1 s), then hard kill without cleanup (SIGKILL)
    wait(lambda: sql("SELECT value, count FROM topic_tree WHERE topic='tree/nicht-retained'") == [("18.0", 2)],
          10, 0.3, "tree backed up")
    first.p.kill()
    first.p.wait(10)
    collector()                                     # new collector, without a new message arriving
    connected(api, bid)
    e2 = wait(lambda: entry(api, bid, "tree/nicht-retained"), 10, 0.3, "topic in the tree after restart")
    assert (e2["value"], e2["first_seen"], e2["count"]) == ("18.0", e1["first_seen"], 2)
    pub("tree/nicht-retained", "19.0")
    wait(lambda: entry(api, bid, "tree/nicht-retained")["count"] == 3, 10, 0.3, "new message")
    assert entry(api, bid, "tree/nicht-retained")["first_seen"] == e1["first_seen"]


def test_stop_saves_the_last_state(api, collector, pub):
    c = collector(back_up="3600")                    # no periodic backup during the test period
    bid = create_broker(api)["id"]
    connected(api, bid)
    ready(api, bid, pub)
    pub("tree/beim-stop", "1")
    wait(lambda: entry(api, bid, "tree/beim-stop"), 10, 0.3, "topic in the tree")
    assert sql("SELECT count(*) FROM topic_tree WHERE topic='tree/beim-stop'")[0][0] == 0
    c.p.terminate()                               # SIGTERM like docker stop
    c.p.wait(10)
    assert sql("SELECT value FROM topic_tree WHERE topic='tree/beim-stop'") == [("1",)]


def test_other_target_does_not_load_the_old_tree(api, collector, pub):
    collector()
    bid = create_broker(api)["id"]
    connected(api, bid)
    ready(api, bid, pub)
    sql("INSERT INTO topic_tree (broker_id, topic, source, first_seen, time, value, type, count) "
        "VALUES (%s, 'foreign/alt', 'another-host:1883', now(), now(), '5', 'number', 1)", (bid,), fetch=False)
    sql("INSERT INTO topic_tree (broker_id, topic, source, first_seen, time, value, type, count) "
        "VALUES (%s, 'ancient/topic', (SELECT host || ':' || port FROM broker WHERE id=%s), now() - interval '40 days', "
        "now() - interval '40 days', '5', 'number', 1)", (bid, bid), fetch=False)
    time.sleep(1.5)
    api.patch(f"/api/broker/{bid}", json={"name": "renamed"})   # new signature: reload connection and tree
    # reloading on connect deletes topics older than 30 days
    wait(lambda: sql("SELECT count(*) FROM topic_tree WHERE topic='ancient/topic'")[0][0] == 0, 15, 0.3, "tree reloaded")
    wait(lambda: entry(api, bid, "sync/probe") is not None, 15, 0.3, "backed-up topics back in the tree")
    assert entry(api, bid, "foreign/alt") is None and entry(api, bid, "ancient/topic") is None
    assert sql("SELECT count(*) FROM topic_tree WHERE topic='foreign/alt'")[0][0] == 1        # other target: stays, is just not loaded


def test_json_with_more_than_40_fields(api, collector, pub):
    """ems-esp sends more than 40 fields in boiler_data, solar_data and thermostat_data; the tree used to show exactly 40."""
    import json
    collector()
    bid = create_broker(api)["id"]
    connected(api, bid)
    ready(api, bid, pub)
    message = {f"field{i:03d}": i * 0.5 for i in range(150)}
    message["hk1"] = {"seltemp": 21.5, "modes": ["auto", "eco"], "info": {"ok": True}}
    pub("ems-esp/boiler_data", json.dumps(message))
    e = wait(lambda: entry(api, bid, "ems-esp/boiler_data"), 10, 0.3, "JSON topic in the tree")
    assert e["type"] == "json" and len(e["fields"]) == 154 and e["fields_shortened"] is False
    assert e["fields"]["field149"] == "74.5" and e["fields"]["hk1.seltemp"] == "21.5" and e["fields"]["hk1.modes.1"] == "eco"
    assert e["fields"]["hk1.info.ok"] == "True"
    # storage limit: at most 500 fields per topic, truncated and flagged beyond that
    pub("large/json", json.dumps({f"f{i}": i for i in range(800)}))
    g = wait(lambda: entry(api, bid, "large/json"), 10, 0.3, "large JSON in the tree")
    assert len(g["fields"]) == 500 and g["fields_shortened"] is True
    # backed up and back after restart (all 154 fields)
    wait(lambda: sql("SELECT (SELECT count(*) FROM jsonb_object_keys(fields)) FROM topic_tree WHERE topic='ems-esp/boiler_data'") == [(154,)],
          10, 0.3, "fields backed up")
