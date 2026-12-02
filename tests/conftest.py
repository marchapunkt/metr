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

PROJEKT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJEKT))

DB_URL = os.environ.get("METR_TEST_DB_URL", "postgresql://test:test@127.0.0.1:55432/test")
MQTT = os.environ.get("METR_TEST_MQTT", "127.0.0.1:51883")
MQTT_HOST, MQTT_PORT = MQTT.split(":")[0], int(MQTT.split(":")[1])
WRAPPER = os.environ.get("METR_TEST_WRAPPER", str(PROJEKT / "tests" / "stack.sh"))
os.environ["METR_DB_URL"] = DB_URL
# Bisherige Tests laufen wie eine Installation hinter einer Netzgrenze (Login aus, MCP ohne Schlüssel); die neuen
# Tests (test_paket.py) setzen die Werte einer Fremdinstallation selbst.
for _k, _v in {"METR_LOGIN": "off", "METR_MCP_NO_TOKEN": "on", "METR_BASE_URL": "https://statistik.example:3563",
               "METR_INGEST_DEFAULT_IPS": "192.0.2.7", "METR_UPDATE_CHECK": "off", "METR_TIMEZONE": "Europe/Berlin", "METR_LANGUAGE": "de"}.items():
    os.environ.setdefault(_k, _v)


def stack(*args):
    r = subprocess.run(["bash", WRAPPER, *args], capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, f"Teststack {args}: {r.stdout} {r.stderr}"


def warte(bedingung, timeout=20.0, schritt=0.2, text="Bedingung"):
    ende = time.time() + timeout
    letzt = None
    while time.time() < ende:
        try:
            letzt = bedingung()
            if letzt:
                return letzt
        except Exception as e:  # noqa: BLE001 (Test-Hilfe)
            letzt = e
        time.sleep(schritt)
    raise AssertionError(f"Zeitüberschreitung: {text} (letzt: {letzt!r})")


def db_bereit():
    warte(lambda: psycopg.connect(DB_URL, connect_timeout=3).close() or True, 60, 1, "Datenbank")


@pytest.fixture
def schluessel(tmp_path, monkeypatch):
    from app import geheim
    pfad = tmp_path / "schluessel"
    geheim.neu(str(pfad))
    monkeypatch.setenv("METR_SECRET_KEY_FILE", str(pfad))
    return pfad


@pytest.fixture
def frisch(schluessel):
    from app import db
    db_bereit()
    db.zuruecksetzen()
    db.anwenden()
    yield
    

def sql(text, params=None, fetch=True):
    with psycopg.connect(DB_URL, autocommit=True) as c:
        cur = c.execute(text, params)
        return cur.fetchall() if fetch and cur.description else None


@pytest.fixture
def api(frisch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    return TestClient(app)


def freier_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CollectorProzess:
    def __init__(self, pfad_log, schluessel, warte_max="3"):
        self.port, self.log, self.schluessel, self.warte_max = freier_port(), pfad_log, schluessel, warte_max
        self.p = None

    def start(self):
        env = dict(os.environ, METR_DB_URL=DB_URL, METR_COLLECTOR_PORT=str(self.port), METR_POLL_SECONDS="0.5",
                   METR_MQTT_RETRY_MAX=self.warte_max, METR_SECRET_KEY_FILE=str(self.schluessel))
        self.f = open(self.log, "ab")
        self.p = subprocess.Popen([sys.executable, "-m", "app.collector"], cwd=PROJEKT, env=env,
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
def collector(frisch, tmp_path, schluessel):
    c = CollectorProzess(tmp_path / "collector.log", schluessel)
    c.start()
    yield c
    c.stop()


@pytest.fixture
def pub():
    """Veröffentlicht als Test-Gerät (nur die Tests dürfen publizieren)."""
    cl = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="test-publisher")
    cl.connect(MQTT_HOST, MQTT_PORT)
    cl.loop_start()

    def senden(topic, payload, retain=False):
        info = cl.publish(topic, payload, qos=1, retain=retain)
        info.wait_for_publish(5)

    yield senden
    cl.loop_stop()
    cl.disconnect()


class Spion:
    def __init__(self):
        self.nachrichten = []
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="test-spion")
        self.c.on_message = lambda cl, ud, m: self.nachrichten.append((m.topic, bytes(m.payload)))
        self.c.on_connect = lambda cl, ud, f, rc, p=None: cl.subscribe("#")
        self.c.connect(MQTT_HOST, MQTT_PORT)
        self.c.loop_start()

    def stop(self):
        self.c.loop_stop()
        self.c.disconnect()


@pytest.fixture
def spion():
    s = Spion()
    time.sleep(0.5)
    yield s
    s.stop()


def broker_anlegen(api, **kw):
    r = api.post("/api/broker", json={"name": "test", "host": MQTT_HOST, "port": MQTT_PORT, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def verbunden(api, bid, soll="verbunden", timeout=20):
    return warte(lambda: api.get(f"/api/broker/{bid}").json()["status"] == soll, timeout, 0.3, f"Broker {soll}")


def baum_hat(api, bid, topic, timeout=15):
    return warte(lambda: any(t["topic"] == topic for t in api.get(f"/api/broker/{bid}/baum").json().get("topics", [])),
                 timeout, 0.3, f"Topic {topic} im Baum")


def bereit(api, bid, pub):
    """Wartet, bis das Abonnement steht (Probe-Topic erscheint im Baum)."""
    ende = time.time() + 20
    while time.time() < ende:
        pub("sync/probe", "1")
        try:
            if any(t["topic"] == "sync/probe" for t in api.get(f"/api/broker/{bid}/baum").json().get("topics", [])):
                return
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.4)
    raise AssertionError("Abonnement nicht bereit")


def reihenwerte(rid):
    return sql("SELECT wert, delta FROM messwert WHERE reihe_id=%s ORDER BY zeit", (rid,))
