import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time

import paho.mqtt.client as mqtt
import psycopg
import pytest

PROJECT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

DB_URL = os.environ.get("METR_TEST_DB_URL", "postgresql://test:test@127.0.0.1:55432/test")
MQTT = os.environ.get("METR_TEST_MQTT", "127.0.0.1:51883")
MQTT_HOST, MQTT_PORT = MQTT.split(":")[0], int(MQTT.split(":")[1])
WRAPPER = os.environ.get("METR_TEST_WRAPPER", str(PROJECT / "tests" / "stack.sh"))
os.environ["METR_DB_URL"] = DB_URL
# Existing tests run like an installation behind a network boundary (login off, MCP without key); the new
# tests (test_package.py) set the values of a third-party installation themselves.
for _k, _v in {"METR_LOGIN": "off", "METR_MCP_NO_TOKEN": "on", "METR_BASE_URL": "https://statistics.example:3563",
               "METR_INGEST_DEFAULT_IPS": "192.0.2.7", "METR_UPDATE_CHECK": "off", "METR_TIMEZONE": "Europe/Berlin", "METR_LANGUAGE": "de"}.items():
    os.environ.setdefault(_k, _v)


def stack(*args):
    r = subprocess.run(["bash", WRAPPER, *args], capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, f"Test stack {args}: {r.stdout} {r.stderr}"


def wait(condition, timeout=20.0, step=0.2, text="condition"):
    end_at = time.time() + timeout
    last = None
    while time.time() < end_at:
        try:
            last = condition()
            if last:
                return last
        except Exception as e:  # noqa: BLE001 (test helper)
            last = e
        time.sleep(step)
    raise AssertionError(f"Timeout: {text} (last: {last!r})")


def db_ready():
    wait(lambda: psycopg.connect(DB_URL, connect_timeout=3).close() or True, 60, 1, "database")


@pytest.fixture
def key(tmp_path, monkeypatch):
    from app import secret
    path = tmp_path / "key"
    secret.new_value(str(path))
    monkeypatch.setenv("METR_SECRET_KEY_FILE", str(path))
    return path


@pytest.fixture
def fresh(key):
    from app import db
    db_ready()
    db.reset()
    db.apply()
    yield
    

def sql(text, params=None, fetch=True):
    with psycopg.connect(DB_URL, autocommit=True) as c:
        cur = c.execute(text, params)
        return cur.fetchall() if fetch and cur.description else None


@pytest.fixture
def api(fresh):
    from fastapi.testclient import TestClient
    from app.api.main import app
    return TestClient(app)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CollectorProcess:
    def __init__(self, path_log, key, wait_max="3"):
        self.port, self.log, self.key, self.wait_max = free_port(), path_log, key, wait_max
        self.p = None

    def start(self):
        env = dict(os.environ, METR_DB_URL=DB_URL, METR_COLLECTOR_PORT=str(self.port), METR_POLL_SECONDS="0.5",
                   METR_MQTT_RETRY_MAX=self.wait_max, METR_SECRET_KEY_FILE=str(self.key))
        self.f = open(self.log, "ab")
        self.p = subprocess.Popen([sys.executable, "-m", "app.collector"], cwd=PROJECT, env=env,
                                  stdout=self.f, stderr=subprocess.STDOUT)
        os.environ["METR_COLLECTOR_URL"] = f"http://127.0.0.1:{self.port}"

    def stop(self):
        if self.p and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(10)
            except subprocess.TimeoutExpired:
                self.p.kill()
        self.f.close()


@pytest.fixture
def collector(fresh, tmp_path, key):
    c = CollectorProcess(tmp_path / "collector.log", key)
    c.start()
    yield c
    c.stop()


@pytest.fixture
def pub():
    """Publishes as a test device (only the tests may publish)."""
    cl = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="test-publisher")
    cl.connect(MQTT_HOST, MQTT_PORT)
    cl.loop_start()

    def send(topic, payload, retain=False):
        info = cl.publish(topic, payload, qos=1, retain=retain)
        info.wait_for_publish(5)

    yield send
    cl.loop_stop()
    cl.disconnect()


class Spy:
    def __init__(self):
        self.messages = []
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="test-spy")
        self.c.on_message = lambda cl, ud, m: self.messages.append((m.topic, bytes(m.payload)))
        self.c.on_connect = lambda cl, ud, f, rc, p=None: cl.subscribe("#")
        self.c.connect(MQTT_HOST, MQTT_PORT)
        self.c.loop_start()

    def stop(self):
        self.c.loop_stop()
        self.c.disconnect()


@pytest.fixture
def spy():
    s = Spy()
    time.sleep(0.5)
    yield s
    s.stop()


def create_broker(api, **kw):
    r = api.post("/api/broker", json={"name": "test", "host": MQTT_HOST, "port": MQTT_PORT, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def connected(api, bid, soll="connected", timeout=20):
    return wait(lambda: api.get(f"/api/broker/{bid}").json()["status"] == soll, timeout, 0.3, f"Broker {soll}")


def tree_has(api, bid, topic, timeout=15):
    return wait(lambda: any(t["topic"] == topic for t in api.get(f"/api/broker/{bid}/tree").json().get("topics", [])),
                 timeout, 0.3, f"Topic {topic} im Baum")


def ready(api, bid, pub):
    """Waits until the subscription is active (probe topic appears in the tree)."""
    end_at = time.time() + 20
    while time.time() < end_at:
        pub("sync/probe", "1")
        try:
            if any(t["topic"] == "sync/probe" for t in api.get(f"/api/broker/{bid}/tree").json().get("topics", [])):
                return
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.4)
    raise AssertionError("Subscription not ready")


def series_values(rid):
    return sql("SELECT value, delta FROM reading WHERE series_id=%s ORDER BY time", (rid,))
