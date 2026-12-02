"""Own database server instead of the bundled one: METR against a separately started TimescaleDB container (own
network, other credentials, non-superuser owner), and clear messages for a wrong password, a server without
TimescaleDB, the Apache edition of TimescaleDB and a foreign role. Part of the suite paket (tests/run.sh paket).
Containers use the prefix METR_TEST_PREFIX (default mqttstat-test) plus "-extdb" and are removed afterwards."""
import os
import subprocess
import time
import uuid

import psycopg
from psycopg import sql as psql
import pytest

from conftest import freier_port

D = os.environ.get("METR_TEST_DOCKER", "sudo -n docker").split()
P = os.environ.get("METR_TEST_PREFIX", "mqttstat-test") + "-extdb"
TIMESCALE = "timescale/timescaledb:2.32.1-pg17"
POSTGRES = "postgres:17-alpine"
ADMIN_PW = "admin-" + uuid.uuid4().hex
# a password with characters that break naive URLs; it must never show up in a message
METR_PW = "p@ss:w/rd?#%&x " + uuid.uuid4().hex[:8]


def docker(*args, check=True, timeout=300):
    r = subprocess.run([*D, *args], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise AssertionError(f"docker {args[:3]}: {r.stderr[-500:]}")
    return r


@pytest.fixture(scope="module")
def network():
    name = f"{P}-net"
    docker("network", "rm", name, check=False)
    docker("network", "create", name)
    yield name
    docker("network", "rm", name, check=False)


def start_server(network, name, image, *command):
    """Start a database server, wait until the admin can connect; returns its port on 127.0.0.1."""
    docker("rm", "-f", name, check=False)
    port = freier_port()
    docker("run", "-d", "--name", name, "--network", network, "-p", f"127.0.0.1:{port}:5432",
           "-e", "POSTGRES_USER=admin", "-e", f"POSTGRES_PASSWORD={ADMIN_PW}", "-e", "POSTGRES_DB=postgres",
           image, *command)
    ende = time.time() + 120
    while True:
        try:
            # the image restarts once after its init scripts: wait for two good connections in a row
            for _ in range(2):
                psycopg.connect(admin_url(port), connect_timeout=3).close()
                time.sleep(2)
            return port
        except psycopg.OperationalError:
            if time.time() > ende:
                raise AssertionError(docker("logs", name, check=False).stderr[-800:])
            time.sleep(1)


def admin_url(port, db="postgres"):
    return f"host=127.0.0.1 port={port} dbname={db} user=admin password={ADMIN_PW}"


def prepare(port, extension=True):
    """What an administrator does once: user metr (no superuser, may create roles), database metr owned by it,
    extension created by the admin."""
    with psycopg.connect(admin_url(port), autocommit=True) as c:
        c.execute(psql.SQL("CREATE ROLE metr LOGIN CREATEROLE PASSWORD {}").format(psql.Literal(METR_PW)))
        c.execute("CREATE DATABASE metr OWNER metr")
    if extension:
        with psycopg.connect(admin_url(port, "metr"), autocommit=True) as c:
            c.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")


@pytest.fixture
def external_env(monkeypatch, schluessel):
    """Environment like docker-compose.yml with METR_DB_* (no METR_DB_URL)."""
    def setzen(port, password=METR_PW):
        monkeypatch.delenv("METR_DB_URL", raising=False)
        for k, v in {"METR_DB_HOST": "127.0.0.1", "METR_DB_PORT": str(port), "METR_DB_NAME": "metr",
                     "METR_DB_USER": "metr", "METR_DB_PASSWORD": password, "METR_DB_SSLMODE": "prefer",
                     "METR_LOGIN": "off", "METR_READER_PASSWORD": "reader-" + uuid.uuid4().hex}.items():
            monkeypatch.setenv(k, v)
    return setzen


@pytest.fixture(scope="module")
def timescale_server(network):
    name = f"{P}-timescale"
    port = start_server(network, name, TIMESCALE)
    prepare(port)
    yield port
    docker("rm", "-f", name, check=False)


def test_external_server_writes_and_reads(timescale_server, external_env):
    from fastapi.testclient import TestClient
    from app import db
    from app.api import eingang
    from app.api.main import app
    external_env(timescale_server)
    assert db.external() and "127.0.0.1" in db.target() and METR_PW not in db.target()
    assert db.check() is None
    with TestClient(app) as api:
        st = api.get("/api/status").json()
        assert st["datenbank"] == "ok" and st["datenbank_problem"] is None
        # write a value through the HTTP input, read it back through the API and directly from the server
        os.environ["METR_INGEST_PROXIES"] = "testclient"
        eingang.eimer.stand.clear()
        q = api.post("/api/eingang/quellen", json={"name": "Device", "erlaubte_ips": ["192.0.2.7"]}).json()
        api.get(f"/eingang/{q['schluessel']}/room/temperature?wert=21.5", headers={"X-Forwarded-For": "192.0.2.7"})
        aw = api.post("/api/auswahl", json={"broker_id": q["id"], "muster": "room/temperature"}).json()
        r = api.get(f"/eingang/{q['schluessel']}/room/temperature?wert=22.25", headers={"X-Forwarded-For": "192.0.2.7"})
        assert r.status_code == 200, r.text
        assert api.get(f"/api/reihen/{aw['reihe_id']}").status_code == 200
        os.environ.pop("METR_INGEST_PROXIES", None)
    with psycopg.connect(admin_url(timescale_server, "metr")) as c:
        assert [w for (w,) in c.execute("SELECT wert FROM messwert")] == [22.25]
        # only its own database: roles marked, nothing in the database postgres
        kommentare = dict(c.execute("SELECT rolname, shobj_description(oid, 'pg_authid') FROM pg_roles "
                                    "WHERE rolname IN ('leser', 'agent_schreiber')").fetchall())
        assert set(kommentare) == {"leser", "agent_schreiber"} and all(v.startswith("METR") for v in kommentare.values())
    with psycopg.connect(admin_url(timescale_server)) as c:
        assert c.execute("SELECT to_regclass('public.reihe')").fetchone()[0] is None
    # a second start against the same server (migrations run again) stays fine
    assert db.check() is None
    db.anwenden()


def test_wrong_password_clear_message(timescale_server, external_env, caplog):
    from fastapi.testclient import TestClient
    from app import db, texte
    from app.api.main import app
    wrong = "wrong-" + uuid.uuid4().hex
    external_env(timescale_server, password=wrong)
    problem = db.check()
    assert problem and problem[0] == "db_auth"
    start = time.time()
    with TestClient(app) as api:   # starts although the database refuses: no crash, no crash loop
        st = api.get("/api/status", headers={"Accept-Language": "en"}).json()
    assert time.time() - start < 15
    assert st["datenbank"] == "fehler" and "METR_DB_PASSWORD" in st["datenbank_problem"]
    text_de = texte._TEXTE["de"]["db_auth"].format(**problem[1])
    for t in (st["datenbank_problem"], text_de, caplog.text):
        assert wrong not in t and METR_PW not in t


@pytest.fixture(scope="module")
def plain_postgres(network):
    if docker("image", "inspect", POSTGRES, check=False).returncode != 0:
        docker("pull", "-q", POSTGRES, timeout=600)
    name = f"{P}-postgres"
    port = start_server(network, name, POSTGRES)
    prepare(port, extension=False)
    yield port
    docker("rm", "-f", name, check=False)


def test_server_without_timescaledb(plain_postgres, external_env):
    from app import db, texte
    external_env(plain_postgres)
    problem = db.check()
    assert problem and problem[0] == "db_no_timescaledb", problem
    assert "TimescaleDB" in texte._TEXTE["en"]["db_no_timescaledb"].format(**problem[1])


def test_apache_edition_refused(network, external_env):
    name = f"{P}-apache"
    port = start_server(network, name, TIMESCALE, "postgres", "-c", "timescaledb.license=apache")
    try:
        prepare(port)
        external_env(port)
        from app import db
        assert db.check() == ("db_timescaledb_apache", {})
    finally:
        docker("rm", "-f", name, check=False)


def test_foreign_role_untouched(network, external_env):
    name = f"{P}-foreign"
    port = start_server(network, name, TIMESCALE)
    try:
        prepare(port)
        with psycopg.connect(admin_url(port), autocommit=True) as c:
            c.execute("CREATE ROLE leser LOGIN PASSWORD 'belongs-to-another-app'")
        external_env(port)
        from app import db
        assert db.check() == ("db_role_foreign", {"role": "leser"})
        with psycopg.connect(admin_url(port), autocommit=True) as c:
            assert c.execute("SELECT shobj_description(oid, 'pg_authid') FROM pg_roles WHERE rolname='leser'").fetchone()[0] is None
    finally:
        docker("rm", "-f", name, check=False)
