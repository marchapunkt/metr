import json
import os
import pathlib
import re
import subprocess
import sys
import time

import psycopg
import pytest

from app.collector import value as w
from conftest import (DB_URL, MQTT_HOST, MQTT_PORT, PROJECT, tree_has, ready, create_broker, db_ready,
                      series_values, sql, stack, connected, wait)

POLL_WAIT = 1.6   # two reconciliation cycles (0.5 s) plus margin


# ---------- Value types and patterns (no stack) ----------
def test_value_types_text_discarded():
    assert w.scalar("21.5") == ("number", 21.5)
    assert w.scalar("21,5") == ("number", 21.5)
    assert w.scalar("ON") == ("state", 1.0)
    assert w.scalar("off") == ("state", 0.0)
    assert w.scalar("hello") is None          # plain text is discarded
    assert w.scalar("nan") is None
    assert w.scalar("5", "state") is None
    assert w.evaluate('{"a":{"b":3.5},"s":"text","z":true}', "a.b") == ("number", 3.5)
    assert w.evaluate('{"a":{"b":3.5},"s":"text","z":true}', "z") == ("state", 1.0)
    assert w.evaluate('{"s":"text"}', "s") is None
    assert w.evaluate('{"l":[1,2]}', "l.1") == ("number", 2.0)


def test_pattern():
    assert w.matches("house/+/temp", "house/kitchen/temp")
    assert not w.matches("house/+/temp", "house/kitchen/x/temp")
    assert w.matches("house/#", "house/a/b/c")
    assert w.matches("house/#", "house")
    assert not w.matches("#", "$SYS/broker/uptime")
    assert not w.matches("house/+", "house")


# ---------- Discover without saving ----------
def test_discovery_without_saving(api, collector, pub):
    b = create_broker(api)
    connected(api, b["id"])
    ready(api, b["id"], pub)
    pub("discovered/a", "12.5")
    pub("discovered/json", '{"x":1,"y":{"z":true}}')
    tree_has(api, b["id"], "discovered/a")
    tree_has(api, b["id"], "discovered/json")
    t = {e["topic"]: e for e in api.get(f"/api/broker/{b['id']}/tree").json()["topics"]}
    assert t["discovered/a"]["value"] == "12.5" and t["discovered/a"]["time"][-6] in "+-"   # Berlin offset
    assert t["discovered/json"]["fields"] == {"x": "1", "y.z": "True"}
    time.sleep(POLL_WAIT)
    assert sql("SELECT count(*) FROM reading")[0][0] == 0
    assert sql("SELECT count(*) FROM series")[0][0] == 0


# ---------- Selection: single, pattern, JSON field, state, text ----------
def test_selection_pattern_json_state_text(api, collector, pub):
    b = create_broker(api)
    bid = b["id"]
    connected(api, bid)
    single = api.post("/api/selection", json={"broker_id": bid, "pattern": "ems/boiler", "field": "dhw.temp"}).json()
    assert single["series_id"]                      # single topic: series created immediately
    pattern = api.post("/api/selection", json={"broker_id": bid, "pattern": "house/+/temp"}).json()
    assert pattern["series_id"] is None
    state_series = api.post("/api/selection", json={"broker_id": bid, "pattern": "sw/1"}).json()
    api.post("/api/selection", json={"broker_id": bid, "pattern": "txt/#"})
    assert api.post("/api/selection", json={"broker_id": bid, "pattern": "a/#/b"}).status_code == 422
    time.sleep(POLL_WAIT)
    ready(api, bid, pub)
    time.sleep(POLL_WAIT)
    pub("ems/boiler", '{"dhw":{"temp":52.5},"x":"text"}')
    pub("house/k/temp", "20.5")
    pub("house/b/temp", "21")
    pub("house/k/hum", "55")                         # not selected
    pub("sw/1", "ON")
    pub("txt/one", "hello welt")                   # text: discarded
    wait(lambda: sql("SELECT count(*) FROM reading")[0][0] >= 4, 15, text="four values")
    time.sleep(1)
    series_list = {(r["topic"], r["field"]): r for r in api.get("/api/series").json()}
    assert set(series_list) == {("ems/boiler", "dhw.temp"), ("house/k/temp", ""), ("house/b/temp", ""), ("sw/1", "")}
    assert series_values(series_list[("ems/boiler", "dhw.temp")]["id"]) == [(52.5, None)]
    assert series_values(series_list[("sw/1", "")]["id"]) == [(1.0, None)]
    assert series_list[("sw/1", "")]["type"] == "state" and series_list[("house/k/temp", "")]["type"] == "number"
    assert sql("SELECT count(*) FROM reading")[0][0] == 4     # haus/k/hum and text not stored
    # deleting the selection ends the recording, values remain
    assert api.delete(f"/api/selection/{state_series['id']}").status_code == 204
    time.sleep(POLL_WAIT)
    pub("sw/1", "OFF")
    time.sleep(1)
    assert len(series_values(series_list[("sw/1", "")]["id"])) == 1


# ---------- Counter delta with reset ----------
def test_counter_delta(api, collector, pub):
    b = create_broker(api)
    bid = b["id"]
    connected(api, bid)
    a = api.post("/api/selection", json={"broker_id": bid, "pattern": "counter/electricity", "kind": "counter"}).json()
    time.sleep(POLL_WAIT)
    ready(api, bid, pub)
    time.sleep(POLL_WAIT)
    # reset 22 -> 3 is held back until 8 confirms it as a reset (then delta = new value)
    for v, n in [(10, 1), (15, 2), (22, 3), (3, 3), (8, 5)]:
        pub("counter/electricity", str(v))
        wait(lambda: len(series_values(a["series_id"])) == n, 10, text=f"value {v}")
    assert series_values(a["series_id"]) == [(10, None), (15, 5), (22, 7), (3, 3), (8, 5)]
    assert sql("SELECT sum(delta) FROM reading WHERE series_id=%s", (a["series_id"],))[0][0] == 20


def test_counter_plausibility_rules():
    """Outlier, daily counter at midnight, level offset, largest allowed jump (no stack)."""
    def sequence(values, max_jump=None):
        z, out, discarded = {"prev": None, "suspicion": None}, [], 0
        for i, v in enumerate(values):
            r, n = w.counter_step(z, i, float(v), max_jump)
            out += r
            discarded += n
        return [(t, x, d) for t, x, d in out], discarded
    # short dip with return: discarded, no phantom consumption
    assert sequence([1000, 0, 1000]) == ([(0, 1000, None), (2, 1000, 0)], 1)
    # daily counter (PV yieldday): midnight 5.2 -> 0, stays small: genuine reset
    out, discarded = sequence([5.0, 5.2, 0, 0, 0.3])
    assert [d for _, _, d in out] == [None, pytest.approx(0.2), 0, 0, pytest.approx(0.3)] and discarded == 0
    # level offset downward (1000 -> 900, stays there): no consumption of 900
    assert sequence([1000, 900, 901])[0] == [(0, 1000, None), (1, 900, 0.0), (2, 901, 1.0)]
    # largest allowed jump: single spike discarded, permanent jump accepted
    assert sequence([1000, 99999, 1001], max_jump=100) == ([(0, 1000, None), (2, 1001, 1)], 1)
    assert sequence([1000, 5000, 5001], max_jump=100)[0] == [(0, 1000, None), (1, 5000, 4000), (2, 5001, 1)]


def test_counter_outlier_no_phantom_consumption(api, collector, pub):
    """Sequence 1000 -> 0 -> 1000 used to produce consumption 1000; now the outlier is discarded and counted."""
    bid = create_broker(api)["id"]
    connected(api, bid)
    a = api.post("/api/selection", json={"broker_id": bid, "pattern": "counter/gas", "kind": "counter"}).json()
    time.sleep(POLL_WAIT)
    ready(api, bid, pub)
    before = api.get("/api/status").json()["discarded"]
    for v in ("1000", "0", "1000", "1002"):
        pub("counter/gas", v)
    wait(lambda: len(series_values(a["series_id"])) == 3, 10, text="three stored values")
    assert series_values(a["series_id"]) == [(1000, None), (1000, 0), (1002, 2)]
    assert sql("SELECT sum(delta) FROM reading WHERE series_id=%s", (a["series_id"],))[0][0] == 2
    assert api.get("/api/status").json()["discarded"] == before + 1
    # largest allowed jump per series via the API
    assert api.patch(f"/api/series/{a['series_id']}", json={"max_jump": 50}).json()["max_jump"] == 50
    time.sleep(POLL_WAIT)
    for v in ("90000", "1003"):
        pub("counter/gas", v)
    wait(lambda: len(series_values(a["series_id"])) == 4, 10, text="spike discarded")
    assert series_values(a["series_id"])[-1] == (1003, 1)


# ---------- Create / change / delete broker ----------
def test_broker_crud(api, collector, pub):
    b = create_broker(api, name="one")
    bid = b["id"]
    assert api.get("/api/broker").json()[0]["name"] == "one"
    assert api.patch(f"/api/broker/{bid}", json={"name": "two"}).json()["name"] == "two"
    assert api.post("/api/broker", json={"name": "x", "host": "böse host;", "port": 1}).status_code == 422
    assert api.post("/api/broker", json={"name": "x", "host": "h", "port": 70000}).status_code == 422
    connected(api, bid)
    a = api.post("/api/selection", json={"broker_id": bid, "pattern": "k/1"}).json()
    sql("INSERT INTO reading VALUES (%s, now(), 1, NULL)", (a["series_id"],), fetch=False)
    assert api.delete(f"/api/broker/{bid}").status_code == 204
    assert api.get(f"/api/broker/{bid}").status_code == 404
    assert sql("SELECT count(*) FROM series")[0][0] == 0 and sql("SELECT count(*) FROM reading")[0][0] == 0
    assert api.get("/api/status").json()["database"] == "ok"


# ---------- Password never in API responses and logs ----------
def test_password_not_visible(api, collector, pub, tmp_path):
    pw = "S3cret-PW-xyz-4711"
    b = create_broker(api, username="reader", password=pw)
    bid = b["id"]
    assert b["password_set"] is True
    connected(api, bid)
    api.post("/api/selection", json={"broker_id": bid, "pattern": "p/1"})
    i18n = [api.get(p).text for p in ("/api/broker", f"/api/broker/{bid}", f"/api/broker/{bid}/tree", "/api/status",
                                       "/api/events", "/api/series", "/api/selection")]
    i18n.append(api.patch(f"/api/broker/{bid}", json={"name": "newValue"}).text)
    assert pw not in "".join(i18n)
    raw = bytes(sql("SELECT password_enc FROM broker")[0][0])
    assert pw.encode() not in raw
    # collector connected with the decrypted password and logged it nowhere
    collector.stop()
    assert pw not in pathlib.Path(collector.log).read_text(errors="replace")
    assert api.patch(f"/api/broker/{bid}", json={"password": ""}).json()["password_set"] is False


# ---------- Changing the target without a new password discards the stored one ----------
def test_target_change_discards_password(api):
    b = create_broker(api, username="reader", password="S3cret-PW-xyz-4711")
    bid = b["id"]
    r = api.patch(f"/api/broker/{bid}", json={"host": b["host"], "port": b["port"], "name": "equal"}).json()
    assert r["password_set"] is True  # same values: unchanged
    assert r.get("password_discarded") is False
    r2 = api.patch(f"/api/broker/{bid}", json={"host": "foreign.example"}).json()
    assert r2["password_set"] is False
    assert r2["password_discarded"] is True  # not silently, the UI must be able to warn
    assert sql("SELECT password_enc FROM broker WHERE id=%s" % bid)[0][0] is None
    api.patch(f"/api/broker/{bid}", json={"password": "newValue-PW-1"})
    assert api.patch(f"/api/broker/{bid}", json={"port": 2883}).json()["password_set"] is False
    api.patch(f"/api/broker/{bid}", json={"password": "newValue-PW-2"})
    assert api.patch(f"/api/broker/{bid}", json={"host": "other.example", "password": "newValue-PW-3"}).json()["password_set"] is True


def test_patch_only_host_reports_discarded_password_without_revealing_it(api):
    b = create_broker(api, username="reader", password="S3cret-PW-nur-test-91")
    r = api.patch(f"/api/broker/{b['id']}", json={"host": "another.example"})
    assert r.status_code == 200
    assert r.json()["password_discarded"] is True and r.json()["password_set"] is False
    assert "S3cret-PW-nur-test-91" not in r.text
    r = api.patch(f"/api/broker/{b['id']}", json={"host": "third.example"})   # no password anymore: nothing to discard
    assert r.json()["password_discarded"] is False


def test_patch_locks_the_row_while_it_decides(api):
    """Race protection: reading and UPDATE run under SELECT ... FOR UPDATE. If someone holds the row lock, the PATCH waits."""
    import threading
    import psycopg
    from conftest import DB_URL
    b = create_broker(api, username="reader", password="S3cret-PW-lock-77")
    bid = b["id"]
    result = {}
    with psycopg.connect(DB_URL) as foreign:
        foreign.execute("SELECT 1 FROM broker WHERE id=%s FOR UPDATE", (bid,))
        t = threading.Thread(target=lambda: result.update(r=api.patch(f"/api/broker/{bid}", json={"host": "lock.example"})))
        t.start()
        t.join(1.5)
        assert t.is_alive(), "PATCH ignored the row lock"
        foreign.execute("UPDATE broker SET host='zwischendurch.example', port=2000 WHERE id=%s", (bid,))
        foreign.commit()
    t.join(10)
    assert not t.is_alive() and result["r"].status_code == 200
    # The PATCH saw the state after the foreign commit: new target, password discarded, exactly once
    assert result["r"].json()["password_discarded"] is True
    assert sql("SELECT host, password_enc FROM broker WHERE id=%s" % bid)[0] == ("lock.example", None)


def test_patch_unknown_broker_gives_404(api):
    assert api.patch("/api/broker/999999", json={"host": "x.example"}).status_code == 404
    assert api.patch("/api/broker/999999", json={"password": "x"}).status_code == 404


# ---------- Restart keeps everything (E) ----------
def test_restart_keeps_everything(api, collector, pub):
    b = create_broker(api)
    bid = b["id"]
    connected(api, bid)
    a = api.post("/api/selection", json={"broker_id": bid, "pattern": "newValue/start"}).json()
    rid = a["series_id"]
    api.patch(f"/api/series/{rid}", json={"name": "Meine Reihe", "unit": "kWh", "description": "Test", "room": "Basement",
                                          "tags": ["a", "b"], "kind": "counter"})
    sql("INSERT INTO dashboard (name, layout) VALUES ('d1','{\"x\":1}'),('d2','{}')", fetch=False)
    time.sleep(POLL_WAIT)
    ready(api, bid, pub)
    time.sleep(POLL_WAIT)
    pub("newValue/start", "5")
    wait(lambda: len(series_values(rid)) == 1, 10, text="first value")
    # restart collector, then restart database
    collector.stop()
    collector.start()
    stack("restart", "db")
    db_ready()
    connected(api, bid, timeout=40)
    assert [r["name"] for r in api.get("/api/series").json()] == ["Meine Reihe"]
    r = api.get(f"/api/series/{rid}").json()
    assert (r["unit"], r["room"], r["tags"], r["kind"]) == ("kWh", "Basement", ["a", "b"], "counter")
    assert sql("SELECT count(*) FROM dashboard")[0][0] == 2 and len(series_values(rid)) == 1
    assert len(api.get("/api/selection").json()) == 1
    ready(api, bid, pub)
    time.sleep(POLL_WAIT)
    pub("newValue/start", "9")
    wait(lambda: len(series_values(rid)) == 2, 15, text="recording continues")
    assert series_values(rid)[1] == (9, 4)    # delta across the restart


# ---------- Broker gone and back (F) ----------
def test_broker_gone_and_back_again(api, collector, pub):
    b = create_broker(api)
    bid = b["id"]
    connected(api, bid)
    a = api.post("/api/selection", json={"broker_id": bid, "pattern": "gap/x"}).json()
    rid = a["series_id"]
    time.sleep(POLL_WAIT)
    ready(api, bid, pub)
    time.sleep(POLL_WAIT)
    pub("gap/x", "1")
    wait(lambda: len(series_values(rid)) == 1, 10)
    t_off = sql("SELECT now()")[0][0]
    stack("stop", "mosquitto")
    try:
        connected(api, bid, "disconnected", timeout=20)
        time.sleep(4)
    finally:
        t_on = sql("SELECT now()")[0][0]
        stack("start", "mosquitto")
    connected(api, bid, "connected", timeout=40)     # reconnects on its own
    time.sleep(POLL_WAIT)
    ready(api, bid, pub)
    pub("gap/x", "2")
    wait(lambda: len(series_values(rid)) == 2, 10)
    times = [z for (z,) in sql("SELECT time FROM reading WHERE series_id=%s", (rid,))]
    assert not [z for z in times if t_off < z < t_on]       # gap only in the outage period
    kinds = [a for (a,) in sql("SELECT kind FROM event WHERE kind IN ('connected','disconnected') ORDER BY id")]
    assert kinds == ["connected", "disconnected", "connected"]
    # wait time up to 60 s is the default
    env = {k: v for k, v in __import__("os").environ.items() if k != "METR_MQTT_RETRY_MAX"}
    out = subprocess.run([sys.executable, "-c", "from app.collector import core; print(core.WAIT_MAX)"],
                         cwd=PROJECT, env=env, capture_output=True, text=True).stdout.strip()
    assert out == "60"


# ---------- Silent failure: connection open, broker no longer responds (F) ----------
class SilentBroker:
    """Minimal MQTT broker. First connection: CONNACK and SUBACK, then silent (reads, never answers).
    Further connections: normal, PINGREQ is answered."""

    def __init__(self):
        import socket
        import threading
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(5)
        self.port = self.srv.getsockname()[1]
        self.connections = 0
        self.t_still = None
        self.socks = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        import threading
        while True:
            try:
                s, _ = self.srv.accept()
            except OSError:
                return
            self.connections += 1
            self.socks.append(s)
            threading.Thread(target=self._serve, args=(s, self.connections), daemon=True).start()

    def _serve(self, s, nr):
        try:
            while True:
                header = s.recv(1)
                if not header:
                    return
                length, mult = 0, 1
                while True:
                    b = s.recv(1)[0]
                    length += (b & 127) * mult
                    mult *= 128
                    if not b & 128:
                        break
                rest = b""
                while len(rest) < length:
                    rest += s.recv(length - len(rest))
                type = header[0] >> 4
                if type == 1:                                    # CONNECT -> CONNACK
                    s.sendall(bytes([0x20, 2, 0, 0]))           # MQTT 3.1.1: flags 0, return code 0
                elif type == 8:                                  # SUBSCRIBE -> SUBACK
                    s.sendall(bytes([0x90, 3]) + rest[:2] + bytes([0]))
                    if nr == 1:
                        self.t_still = time.time()              # no response from here on
                elif type == 12 and nr > 1:                      # PINGREQ -> PINGRESP
                    s.sendall(bytes([0xD0, 0]))
        except OSError:
            return

    def stop(self):
        self.srv.close()
        for s in self.socks:
            try:
                s.close()
            except OSError:
                pass


IDLE_LIMIT = 60   # seconds from the broker's last response until status and event "disconnected"


def test_silent_failure_is_detected_within_limit(api, collector):
    b = SilentBroker()
    try:
        r = api.post("/api/broker", json={"name": "still", "host": "127.0.0.1", "port": b.port})
        assert r.status_code == 201, r.text
        bid = r.json()["id"]
        connected(api, bid)
        wait(lambda: b.t_still, 10, 0.1, "broker silent")
        t0 = b.t_still
        # status becomes "disconnected" although the connection stays open (no FIN, no RST)
        connected(api, bid, "disconnected", timeout=IDLE_LIMIT + 5)
        duration = time.time() - t0
        assert duration <= IDLE_LIMIT, f"Detection after {duration:.0f} s"
        ev = wait(lambda: sql("SELECT time, extract(epoch FROM time) FROM event WHERE kind='disconnected' AND broker_id=%s",
                               (bid,)), 10, 0.3, "Ereignis getrennt")
        assert len(ev) == 1
        assert t0 - 1 <= float(ev[0][1]) <= t0 + IDLE_LIMIT      # time of detection, not of reconnection
        # reconnection without restarting the service; no duplicate event
        connected(api, bid, "connected", timeout=30)
        assert b.connections >= 2
        kinds = lambda: [a for (a,) in sql("SELECT kind FROM event WHERE kind IN ('connected','disconnected') ORDER BY id")]   # noqa: E731
        wait(lambda: kinds() == ["connected", "disconnected", "connected"], 10, 0.3, "events connected, disconnected, connected")
    finally:
        b.stop()


def test_event_carries_time_of_detection(fresh):
    from datetime import datetime, timedelta, timezone
    from app.collector.core import Core
    k = Core()
    t = datetime.now(timezone.utc) - timedelta(minutes=5)
    k.event("disconnected", "x", None, t)      # write only later, e.g. after a database outage
    k._write_events()
    (z,) = sql("SELECT time FROM event WHERE kind='disconnected'")[0]
    assert abs((z - t).total_seconds()) < 1


# ---------- Write failures stay visible (incident 12/2026: CHECK violation on INSERT into series, status said ok) ----------
def test_write_failure_is_visible_in_status_and_events(api, key, tmp_path, monkeypatch, pub):
    import httpx
    from conftest import CollectorProcess
    # The failure ends after this many seconds without a failed write (intended behavior, then event write_recovered). Only the first
    # failing value is lost; steps 1 and 2 must stay well inside this time even on a slow or busy machine, otherwise the failure
    # would end in between and start again (second write_error event, or "write_error": None in the collector status).
    quiet = 20
    monkeypatch.setenv("METR_WRITE_ERROR_SECONDS", str(quiet))
    # No leftovers of earlier tests or suites on a reused database: events of this kind and a trigger from an aborted run
    sql("DROP TRIGGER IF EXISTS test_refuse ON reading", fetch=False)
    sql("DROP FUNCTION IF EXISTS test_refuse()", fetch=False)
    sql("ALTER TABLE series ALTER COLUMN direction SET DEFAULT 'consumption'", fetch=False)
    sql("DELETE FROM event WHERE kind IN ('write_error', 'write_recovered')", fetch=False)
    col = CollectorProcess(tmp_path / "collector.log", key)
    col.start()
    status = lambda: api.get("/api/status").json()   # noqa: E731
    count = lambda: httpx.get(os.environ["METR_COLLECTOR_URL"] + "/status", timeout=3).json()["write_error"]["count"]   # noqa: E731
    try:
        bid = create_broker(api)["id"]
        connected(api, bid)
        api.post("/api/selection", json={"broker_id": bid, "pattern": "broken/+"})
        time.sleep(POLL_WAIT)
        ready(api, bid, pub)
        time.sleep(POLL_WAIT)
        st = status()
        assert (st["collector"], st["database"]) == ("ok", "ok")
        # 1. the database refuses new series (a column default that violates the CHECK)
        sql("ALTER TABLE series ALTER COLUMN direction SET DEFAULT 'invalid'", fetch=False)
        pub("broken/a", "1")
        st = wait(lambda: (s := status())["collector"] != "ok" and s, 10, 0.3, "status not ok")
        assert (st["collector"], st["database"]) == ("write_error", "write_error")
        assert "CheckViolation" in (st["database_problem"] or ""), st
        ev = wait(lambda: sql("SELECT text FROM event WHERE kind='write_error'"), 10, 0.3, "event write_error")
        assert len(ev) == 1 and "CheckViolation" in ev[0][0], ev
        time.sleep(POLL_WAIT * 2)      # the loop's next successful database actions do not reset it
        assert (status()["collector"], status()["database"]) == ("write_error", "write_error")
        assert sql("SELECT count(*) FROM series WHERE topic LIKE 'broken/%'")[0][0] == 0
        # 2. series work again, but the values are refused (trigger on reading): stays visible, no second start event
        sql("ALTER TABLE series ALTER COLUMN direction SET DEFAULT 'consumption'", fetch=False)
        sql("CREATE FUNCTION test_refuse() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'refused'; END $$", fetch=False)
        sql("CREATE TRIGGER test_refuse BEFORE INSERT ON reading FOR EACH ROW EXECUTE FUNCTION test_refuse()", fetch=False)
        n = count()
        pub("broken/c", "3")
        wait(lambda: count() > n + 1, 10, 0.3, "storage reports refused values")
        assert status()["database"] == "write_error"
        assert sql("SELECT count(*) FROM event WHERE kind='write_error'")[0][0] == 1
        # 3. writes work again: the held values are stored, the status is ok after the quiet time, event write_recovered
        sql("DROP TRIGGER test_refuse ON reading", fetch=False)
        wait(lambda: sql("SELECT count(*) FROM reading m JOIN series r ON r.id=m.series_id WHERE r.topic='broken/c'")[0][0] == 1,
             10, 0.3, "held value stored")
        st = wait(lambda: (s := status())["database"] == "ok" and s, quiet + 30, 0.5, "status ok again")
        assert st["collector"] == "ok" and st["database_problem"] is None, st
        wait(lambda: sql("SELECT count(*) FROM event WHERE kind='write_recovered'")[0][0] == 1, 10, 0.3, "event write_recovered")
        assert sql("SELECT count(*) FROM event WHERE kind='write_error'")[0][0] == 1   # one event per failure, none after recovery
    finally:
        col.stop()
        sql("DROP TRIGGER IF EXISTS test_refuse ON reading", fetch=False)
        sql("DROP FUNCTION IF EXISTS test_refuse()", fetch=False)
        sql("ALTER TABLE series ALTER COLUMN direction SET DEFAULT 'consumption'", fetch=False)


# ---------- No publish (G) ----------
def test_no_publish_source_text():
    hit = []
    for p in (PROJECT / "app").rglob("*.py"):
        for i, z in enumerate(p.read_text().splitlines(), 1):
            if re.search(r"\bpublish\b", z, re.I) and not z.lstrip().startswith("#"):
                hit.append(f"{p.name}:{i}:{z.strip()}")
    assert hit == [], hit


def test_no_publish_at_broker(api, collector, pub, spy):
    b = create_broker(api, username="u", password="p")
    connected(api, b["id"])
    api.post("/api/selection", json={"broker_id": b["id"], "pattern": "g/#"})
    time.sleep(POLL_WAIT * 2)
    assert spy.messages == []                     # collector published nothing
    pub("g/probe", "1")                                # positive control: the spy really listens
    wait(lambda: len(spy.messages) == 1, 5)
    time.sleep(1)
    assert [t for t, _ in spy.messages] == ["g/probe"]


# ---------- Day boundary, DST, metrics after deletion ----------
def _refresh(start, end):
    with psycopg.connect(DB_URL, autocommit=True) as c:
        for v in ("metrics_hourly", "metrics_daily"):
            c.execute(f"CALL refresh_continuous_aggregate('{v}', %s::timestamptz, %s::timestamptz)", (start, end))


def _create_series(api):
    b = create_broker(api)
    return api.post("/api/selection", json={"broker_id": b["id"], "pattern": "k/time", "kind": "counter"}).json()["series_id"]


def test_day_boundary_summer_winter_time(api):
    rid = _create_series(api)
    points = [  # (UTC time, value)  winter changeover 25.10.2026 (25 h), summer changeover 29.03.2026 (23 h)
        ("2026-10-24 22:00:00+00", 1), ("2026-10-25 22:59:00+00", 2), ("2026-10-25 23:00:00+00", 3),
        ("2026-03-28 23:00:00+00", 1), ("2026-03-29 21:59:00+00", 2), ("2026-03-29 22:00:00+00", 3)]
    for z, v in points:
        sql("INSERT INTO reading VALUES (%s,%s,%s,%s)", (rid, z, v, 1), fetch=False)
    _refresh("2026-03-20", "2026-11-01")
    days = {t["time"]: t for t in api.get(f"/api/series/{rid}/values", params={"level": "day", "start": "2026-03-01T00:00:00", "end": "2026-11-01T00:00:00"}).json()}
    assert days["2026-10-25T00:00:00+02:00"]["count"] == 2      # 25-hour day: both values in one day
    assert days["2026-10-26T00:00:00+01:00"]["count"] == 1
    assert days["2026-03-29T00:00:00+01:00"]["count"] == 2      # 23-hour day
    assert days["2026-03-30T00:00:00+02:00"]["count"] == 1
    length = sql("SELECT (SELECT bucket FROM metrics_daily WHERE series_id=%s AND bucket>='2026-10-26 00:00+01'::timestamptz - interval '2 days' ORDER BY bucket LIMIT 1 OFFSET 1) "
                 "- (SELECT bucket FROM metrics_daily WHERE series_id=%s AND bucket>='2026-10-26 00:00+01'::timestamptz - interval '2 days' ORDER BY bucket LIMIT 1)", (rid, rid))[0][0]
    assert length.total_seconds() == 25 * 3600
    defaults = api.get(f"/api/series/{rid}/values", params={"level": "hour", "start": "2026-10-25T00:00:00", "end": "2026-10-26T12:00:00"}).json()
    assert all(s["time"][-6:] in ("+02:00", "+01:00") for s in defaults) and sum(s["consumption"] for s in defaults) == 3


def test_metrics_stay_after_deleting_the_raw_values(api):
    rid = _create_series(api)
    alt = "now() - interval '100 days'"
    sql(f"INSERT INTO reading SELECT %s, {alt} + i * interval '10 minutes', i, 1 FROM generate_series(0, 17) i", (rid,), fetch=False)
    sql("INSERT INTO reading VALUES (%s, now() - interval '1 day', 7, 1)", (rid,), fetch=False)
    with psycopg.connect(DB_URL, autocommit=True) as c:
        for v in ("metrics_hourly", "metrics_daily"):
            c.execute(f"CALL refresh_continuous_aggregate('{v}', now() - interval '110 days', now() - interval '2 hours')")
    before = sql("SELECT sum(count), sum(consumption) FROM metrics_hourly WHERE series_id=%s AND bucket < now() - interval '90 days'", (rid,))[0]
    assert before == (18, 18)
    # actually run retention and refresh as policies (jobs)
    ids = [j for (j,) in sql("SELECT job_id FROM timescaledb_information.jobs WHERE proc_name IN "
                             "('policy_retention','policy_refresh_continuous_aggregate') ORDER BY proc_name DESC, job_id")]
    assert len(ids) == 3
    with psycopg.connect(DB_URL, autocommit=True) as c:
        for j in ids:
            for attempt in range(10):   # the background job may refresh at the same time (LockNotAvailable)
                try:
                    c.execute("CALL run_job(%s)", (j,))
                    break
                except psycopg.errors.LockNotAvailable:
                    if attempt == 9:
                        raise
                    time.sleep(1)
    raw_old = sql("SELECT count(*) FROM reading WHERE series_id=%s AND time < now() - interval '90 days'", (rid,))[0][0]
    assert raw_old == 0                                           # raw values are gone
    assert sql("SELECT count(*) FROM reading WHERE series_id=%s", (rid,))[0][0] == 1
    after = sql("SELECT sum(count), sum(consumption) FROM metrics_hourly WHERE series_id=%s AND bucket < now() - interval '90 days'", (rid,))[0]
    assert after == (18, 18)                                    # metrics remain
    assert sql("SELECT sum(count) FROM metrics_daily WHERE series_id=%s AND bucket < now() - interval '90 days'", (rid,))[0][0] == 18


def test_discovery_probe_cli():
    out = subprocess.run([sys.executable, "-m", "app.collector.discovery", "--broker", f"{MQTT_HOST}:{MQTT_PORT}", "--seconds", "2"],
                         cwd=PROJECT, capture_output=True, text=True)
    assert out.returncode == 0 and re.search(r"\d+ Topics", out.stdout), out.stdout + out.stderr


# ---------- Pre-fill metadata automatically ----------
from app import metadata as md   # noqa: E402


def test_metadata_derivation_only_unambiguous_cases():
    assert md.derive_unit("ems-esp/boiler_data", "curflowtemp") == "°C"
    assert md.derive_unit("house/kitchen/Temperature", "") == "°C"
    assert md.derive_unit("z2m/sensor", "humidity") == "%"
    assert md.derive_unit("source/group/power", "") == "W"
    assert md.derive_unit("counter/x", "energy") == "kWh"
    assert md.derive_unit("source/group/pressure", "") == ""            # pressure: do not guess
    assert md.derive_unit("ems-esp/boiler_data", "heatingpump") == ""  # pump: empty
    assert md.derive_unit("ems-esp/boiler_data", "burnmaxpower") == ""  # no unambiguous word part
    assert md.derive_unit("a/b", "status") == ""
    assert md.derive_description("ems-esp/boiler_data", "hc2.flowtemphc") == "ems-esp / boiler data · field hc2 › flowtemphc"
    assert md.derive_description("house/kitchen/temperature", "") == "house / kitchen / temperature"


def test_metadata_discovery_read():
    cfg = {"name": "Vorlauf HK2", "state_topic": "ems-esp/thermostat_data", "unit_of_measurement": "°C",
           "value_template": "{{ value_json.hc2.flowtemphc | round(1) }}", "device": {"name": "EMS-ESP"}}
    st, field, meta = md.ha_read("homeassistant/sensor/ems/vl/config", json.dumps(cfg))
    assert (st, field) == ("ems-esp/thermostat_data", "hc2.flowtemphc")
    assert meta == {"unit": "°C", "name": "Vorlauf HK2", "description": "Vorlauf HK2 (EMS-ESP)"}
    cfg2 = {"name": "x", "state_topic": "t/x", "value_template": "{{ value_json['a-b'] }}"}
    assert md.ha_read("homeassistant/sensor/y/config", json.dumps(cfg2))[1] == "a-b"
    assert md.ha_read("homeassistant/sensor/y/config", json.dumps({"name": "x", "state_topic": "t/x"}))[1] == ""
    assert md.ha_read("homeassistant/sensor/y/config", "kein json") is None
    assert md.ha_read("different/sensor/y/config", json.dumps(cfg)) is None
    assert md.ha_read("homeassistant/sensor/y/config", json.dumps({"name": "x"})) is None


def _meta(rid):
    return sql("SELECT name, unit, description, meta_source, meta_auto, meta_manual FROM series WHERE id=%s", (rid,))[0]


def test_metadata_discovery_and_derivation_in_collector(api, collector, pub):
    b = create_broker(api)
    bid = b["id"]
    connected(api, bid)
    cfg = {"name": "Vorlauf HK2", "state_topic": "ems/thermo", "unit_of_measurement": "°C",
           "value_template": "{{ value_json.hc2.flowtemphc }}"}
    pub("homeassistant/sensor/ems/vl/config", json.dumps(cfg), retain=True)
    try:
        a1 = api.post("/api/selection", json={"broker_id": bid, "pattern": "ems/thermo", "field": "hc2.flowtemphc"}).json()
        a2 = api.post("/api/selection", json={"broker_id": bid, "pattern": "house/kitchen/temperature"}).json()
        a3 = api.post("/api/selection", json={"broker_id": bid, "pattern": "house/kitchen/status"}).json()
        a4 = api.post("/api/selection", json={"broker_id": bid, "pattern": "house/bad/power"}).json()
        api.patch(f"/api/series/{a4['series_id']}", json={"unit": "kW"})          # manual input
        wait(lambda: _meta(a1["series_id"])[3] == "discovery", 15, text="discovery pre-filled")
        wait(lambda: _meta(a2["series_id"])[1] == "°C", 15, text="derivation pre-filled")
        # The backfill runs at most every 5 s over the series that exist at that moment. A series created just after a pass
        # is filled by the next one, so wait for the end state of every series before asserting on it (on a busy machine the
        # four series can land in different passes).
        wait(lambda: _meta(a3["series_id"])[2] == "house / kitchen / status", 20, text="description of the uncertain series")
        wait(lambda: _meta(a4["series_id"])[4] == ["description"], 20, text="description of the series with manual unit")
        assert _meta(a1["series_id"]) == ("Vorlauf HK2", "°C", "Vorlauf HK2", "discovery", ["description", "name", "unit"], [])
        n, e, description, q, auto, manual = _meta(a2["series_id"])
        assert (n, e, q, auto) == ("house/kitchen/temperature", "°C", "derivation", ["description", "unit"])
        assert description == "house / kitchen / temperature"
        assert _meta(a3["series_id"])[1] == ""                                       # uncertain: empty
        assert _meta(a3["series_id"])[2] == "house / kitchen / status"
        assert _meta(a4["series_id"])[1] == "kW"                                     # manual input remains
        assert _meta(a4["series_id"])[4] == ["description"]
        # API shows the marker; a user change removes the field from it and wins permanently
        r = api.get(f"/api/series/{a2['series_id']}").json()
        assert r["meta_source"] == "derivation" and r["meta_auto"] == ["description", "unit"]
        r = api.patch(f"/api/series/{a2['series_id']}", json={"unit": "K", "name": "house/kitchen/temperature"}).json()
        assert r["unit"] == "K" and r["meta_auto"] == ["description"] and r["meta_source"] == "derivation"
        api.patch(f"/api/series/{a2['series_id']}", json={"description": ""})        # user deliberately clears
        r = api.get(f"/api/series/{a2['series_id']}").json()
        assert r["meta_auto"] == [] and r["meta_source"] == ""
        time.sleep(7)                                                               # more than one backfill cycle
        assert _meta(a2["series_id"])[1:3] == ("K", "")                              # not overwritten again
    finally:
        pub("homeassistant/sensor/ems/vl/config", "", retain=True)


def test_metadata_backfill_is_idempotent_and_spares_manual_input(api):
    """One-time backfill of existing series (without the collector, directly against the database)."""
    from app import db
    b = create_broker(api)
    ids = [api.post("/api/selection", json={"broker_id": b["id"], "pattern": m}).json()["series_id"]
           for m in ("a/temperature", "a/humidity", "a/pump", "a/handeingabe_temp")]
    api.patch(f"/api/series/{ids[3]}", json={"unit": "Degrees", "description": "meine Beschreibung"})
    with db.connect() as c:
        assert md.backfill(c) == 3
        assert md.backfill(c) == 0                                               # second run changes nothing
    assert _meta(ids[0])[1] == "°C" and _meta(ids[1])[1] == "%" and _meta(ids[2])[1] == ""
    assert _meta(ids[3])[1:3] == ("Degrees", "meine Beschreibung") and _meta(ids[3])[4] == []


def test_metadata_backfill_does_not_overwrite_a_user_change_made_during_the_pass(api):
    """The backfill reads the series, then writes. A user change saved in between (here: right after the read) must stay."""
    import types
    from app import db
    b = create_broker(api)
    rid = api.post("/api/selection", json={"broker_id": b["id"], "pattern": "race/power"}).json()["series_id"]

    class UserSavesAfterRead:
        def __init__(self, c): self.c, self.done = c, False
        def execute(self, q, p=None):
            r = self.c.execute(q, p)
            if not self.done and q.lstrip().startswith("SELECT"):
                self.done = True
                rows = r.fetchall()
                api.patch(f"/api/series/{rid}", json={"unit": "kW"})          # the user, between read and write
                return types.SimpleNamespace(fetchall=lambda: rows)
            return r

    with db.connect() as c:
        md.backfill(UserSavesAfterRead(c))
        assert _meta(rid)[1] == "kW" and "unit" not in _meta(rid)[4] and "unit" in _meta(rid)[5], _meta(rid)   # the user's value remains
        md.backfill(c)                                                              # next pass: still nothing to overwrite
    assert _meta(rid)[1] == "kW"


# ---------- Migration to time-weighted metrics ----------
OLD_METRIC = """CREATE MATERIALIZED VIEW {n}
WITH (timescaledb.continuous) AS
SELECT series_id, {b} AS bucket,
       min(value) AS minimum, max(value) AS maximum, avg(value) AS mean,
       count(*) AS count, sum(delta) AS consumption
FROM reading GROUP BY series_id, {b} WITH NO DATA"""


def test_migration_to_time_weighted_metrics(api):
    """Reproduces the state before the update (old views with avg, readings without predecessor, old metric without raw values);
    db.anwenden migrates, recalculates, archives and has no effect on the second run."""
    from app import db
    rid = _create_series(api)
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("DROP MATERIALIZED VIEW metrics_daily CASCADE")
        c.execute("DROP MATERIALIZED VIEW metrics_hourly CASCADE")
        c.execute("DROP TRIGGER reading_previous ON reading")
        c.execute("DROP TRIGGER reading_successor ON reading")
        c.execute("ALTER TABLE reading DROP COLUMN prev_value, DROP COLUMN prev_time")
        c.execute("DROP TABLE migration")
        c.execute(OLD_METRIC.format(n="metrics_hourly", b="time_bucket(INTERVAL '1 hour', time)"))
        c.execute(OLD_METRIC.format(n="metrics_daily", b="time_bucket(INTERVAL '1 day', time, 'Europe/Berlin')"))
        h = c.execute("SELECT date_trunc('hour', now()) - interval '3 hours'").fetchone()[0]
        c.execute("INSERT INTO reading VALUES (%s, now() - interval '100 days', 7, 1)", (rid,))
        for m, wt in ((0, 0.0), (50, 100.0), (60, 0.0)):
            c.execute("INSERT INTO reading VALUES (%s, %s::timestamptz + %s * interval '1 minute', %s, NULL)", (rid, h, m, wt))
        for v in ("metrics_hourly", "metrics_daily"):
            c.execute(f"CALL refresh_continuous_aggregate('{v}', NULL, now() - interval '1 hour')")
        c.execute("DELETE FROM reading WHERE time < now() - interval '90 days'")   # like retention
    assert sql("SELECT mean FROM metrics_hourly WHERE series_id=%s AND bucket=%s", (rid, h))[0][0] == pytest.approx(50.0)
    db.apply()
    st = sql("SELECT mean, mean_raw, coverage FROM metrics_hourly WHERE series_id=%s AND bucket=%s", (rid, h))
    assert st[0][0] == pytest.approx(100 / 6) and st[0][1] == pytest.approx(50.0) and st[0][2] == pytest.approx(3600)
    assert sql("SELECT count(*), sum(count) FROM metrics_hourly_archive WHERE series_id=%s", (rid,))[0] == (1, 1)
    assert sql("SELECT count(*) FROM metrics_daily_archive WHERE series_id=%s", (rid,))[0][0] == 1
    assert sql("SELECT count(*) FROM reading WHERE series_id=%s AND prev_time IS NOT NULL", (rid,))[0][0] == 2
    done = sql("SELECT done FROM migration WHERE name='metrics_time_weighted_refresh'")[0][0]
    assert done is not None
    # policies (refresh) are back
    assert sql("SELECT count(*) FROM timescaledb_information.jobs WHERE proc_name='policy_refresh_continuous_aggregate'")[0][0] == 2
    db.apply()   # second run: nothing left to do
    assert sql("SELECT count(*) FROM metrics_hourly_archive")[0][0] == 1
    assert sql("SELECT done FROM migration WHERE name='metrics_time_weighted_refresh'")[0][0] == done
    # new values get their predecessor from the trigger, including a late older value
    sql("INSERT INTO reading (series_id, time, value) VALUES (%s, %s::timestamptz + interval '30 minutes', 40)", (rid, h), fetch=False)
    assert sql("SELECT prev_value FROM reading WHERE series_id=%s AND time=%s::timestamptz + interval '50 minutes'", (rid, h))[0][0] == 40
