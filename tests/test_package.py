"""Package for third-party installations: login, MCP access key, base URL, update check, updater limits,
own ingest port, time zone, backup. Runs in the suite paket (tests/run.sh paket)."""
import hashlib
import importlib
import json
import os
import pathlib
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from conftest import PROJECT, free_port, sql

HEADER = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
NEW_PW = "ein-long-password-42"


@pytest.fixture
def foreign(fresh, monkeypatch):
    """App as in a third-party installation: login on, MCP only with key, http address."""
    from fastapi.testclient import TestClient
    from app import login, db
    from app.api.main import app
    monkeypatch.setenv("METR_LOGIN", "on")
    monkeypatch.setenv("METR_MCP_NO_TOKEN", "off")
    monkeypatch.setenv("METR_BASE_URL", "http://rechner.example:8095")
    login.lock.error.clear()
    with db.connect() as k:
        login.set_up(k)
    with TestClient(app) as cl:
        yield cl
    login.lock.error.clear()


def signIn(cl, name="admin", pw="admin"):
    return cl.post("/api/login", json={"name": name, "password": pw})


# ---------- Login ----------
def test_first_start_admin_admin_with_forced_change(foreign):
    assert foreign.get("/api/login").json() == {"login": True, "loggedIn": False, "username": None, "must_change": False}
    assert foreign.get("/api/series").status_code == 401
    r = signIn(foreign)
    assert r.status_code == 200 and r.json()["must_change"] is True
    ck = r.headers["set-cookie"].lower()
    assert "httponly" in ck and "samesite=strict" in ck and "secure" not in ck   # http address: no Secure
    assert foreign.get("/api/series").status_code == 403                            # forced change
    assert foreign.get("/api/login").json()["must_change"] is True
    # Rules for the new password
    assert foreign.post("/api/login/password", json={"old": "admin", "newValue": "short"}).status_code == 422
    assert foreign.post("/api/login/password", json={"old": "admin", "newValue": "admin"}).status_code == 422
    assert foreign.post("/api/login/password", json={"old": "wrong", "newValue": NEW_PW}).status_code == 403
    old_cookie = foreign.cookies.get("metr_telemetry_session")
    r = foreign.post("/api/login/password", json={"old": "admin", "newValue": NEW_PW})
    assert r.status_code == 200 and r.json()["must_change"] is False
    assert foreign.get("/api/series").status_code == 200
    # old session no longer valid, admin/admin no longer valid
    from app import login
    assert login.read_session(old_cookie) is None
    foreign.cookies.clear()
    assert signIn(foreign).status_code == 401
    assert signIn(foreign, pw=NEW_PW).json()["must_change"] is False
    h = sql("SELECT hash FROM app_user WHERE name='admin'")[0][0]
    assert h.startswith("$argon2id$") and NEW_PW not in h
    assert all(len(t) == 64 for (t,) in sql("SELECT token_hash FROM session"))   # only SHA-256 stored
    # Logging out ends the session
    foreign.post("/api/logout")
    foreign.cookies.clear()
    assert foreign.get("/api/series").status_code == 401


def test_wrong_password_and_rate_limit(foreign):
    for _ in range(5):
        assert signIn(foreign, pw="wrong").status_code == 401
    r = signIn(foreign)                      # correct password, but locked
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert signIn(foreign, name="unknown", pw="x").status_code == 429   # same address locked
    from app import login
    login.lock.error.clear()
    assert signIn(foreign).status_code == 200


def test_unknown_user_same_message(foreign):
    a, b = signIn(foreign, name="nobody", pw="x"), signIn(foreign, pw="wrong")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_foreign_origin_rejected(foreign):
    signIn(foreign)
    r = foreign.post("/api/login/password", json={"old": "admin", "newValue": NEW_PW}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert foreign.post("/api/login/password", json={"old": "admin", "newValue": NEW_PW},
                      headers={"Origin": "http://testserver"}).status_code == 200


def test_login_off_as_before(foreign, monkeypatch):
    monkeypatch.setenv("METR_LOGIN", "off")
    assert foreign.get("/api/series").status_code == 200
    assert foreign.get("/api/login").json()["login"] is False
    assert foreign.post("/api/login/password", json={"old": "a", "newValue": NEW_PW}).status_code == 409


def test_ingest_and_ui_outside_the_login(foreign, monkeypatch):
    monkeypatch.setenv("METR_LOGIN", "off")
    q = foreign.post("/api/ingest/sources", json={"name": "Gerät", "allowed_ips": ["192.0.2.7"]})
    monkeypatch.setenv("METR_LOGIN", "on")
    s = q.json()["key"]
    # The test client's sender is not allowed: 403 from the ingest itself, not 401 from the login
    assert foreign.get(f"/ingest/{s}/a?value=1").status_code == 403
    assert foreign.get("/ingest/wrong-wrong-wrong-wrong/a?value=1").status_code == 401
    assert foreign.get("/").status_code in (200, 404)        # UI (if built) without login
    assert foreign.get("/api/info").status_code == 401


# ---------- MCP access ----------
def _mcp(cl, token=None):
    h = dict(HEADER, **({"Authorization": f"Bearer {token}"} if token else {}))
    return cl.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})


def test_mcp_default_off_then_only_with_key(foreign):
    assert _mcp(foreign).status_code == 401
    signIn(foreign)
    foreign.post("/api/login/password", json={"old": "admin", "newValue": NEW_PW})
    assert foreign.get("/api/mcp").json()["mode"] == "off"
    r = foreign.put("/api/mcp", json={"enabled": True}).json()
    assert r["mode"] == "token" and r["address"] == "http://rechner.example:8095/mcp" and len(r["token"]) >= 40
    t1 = r["token"]
    assert "token" not in foreign.get("/api/mcp").json()                     # visible only once
    assert sql("SELECT value FROM setting WHERE key='mcp_token_hash'")[0][0] == hashlib.sha256(t1.encode()).hexdigest()
    foreign.cookies.clear()                                                   # MCP needs no session
    assert _mcp(foreign).status_code == 401
    assert _mcp(foreign, "wrong").status_code == 401
    ok = _mcp(foreign, t1)
    assert ok.status_code == 200 and len(ok.json()["result"]["tools"]) >= 11
    # a foreign host works with the key (no host protection needed)
    h = dict(HEADER, Authorization=f"Bearer {t1}", Host="192.0.2.99:8095")
    assert foreign.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 200
    signIn(foreign, pw=NEW_PW)
    t2 = foreign.post("/api/mcp/token").json()["token"]
    assert _mcp(foreign, t1).status_code == 401 and _mcp(foreign, t2).status_code == 200
    foreign.put("/api/mcp", json={"enabled": False})
    assert _mcp(foreign, t2).status_code == 401


def test_mcp_without_token_by_environment(fresh, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    monkeypatch.setenv("METR_MCP_NO_TOKEN", "on")
    monkeypatch.setenv("METR_MCP_HOSTS", "statistics.example:3563")
    with TestClient(app) as cl:
        h = dict(HEADER, Host="statistics.example:3563")
        assert cl.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 200
        h = dict(HEADER, Host="evil.example")                                # host protection stays on
        assert cl.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code in (403, 421)
        assert cl.put("/api/mcp", json={"enabled": False}).status_code == 409
        assert cl.get("/api/mcp").json()["mode"] == "open"


# ---------- Base URL and time zone ----------
def test_base_url_in_links(monkeypatch):
    from app import mcp_write
    monkeypatch.setenv("METR_BASE_URL", "http://mein-pc.example:9000/")
    assert mcp_write._link(7, "24h") == "http://mein-pc.example:9000/#/dashboard/7?range=24h"
    monkeypatch.delenv("METR_BASE_URL")
    monkeypatch.setenv("METR_PORT", "8123")
    assert mcp_write._link(1) == "http://localhost:8123/#/dashboard/1"


def test_ingest_address_from_base_url_and_port(monkeypatch):
    from app import config
    from app.api import ingest
    monkeypatch.delenv("METR_INGEST_URL", raising=False)
    monkeypatch.setenv("METR_BASE_URL", "http://192.0.2.20:8095")
    monkeypatch.setenv("METR_INGEST_PORT", "8098")
    assert ingest.example("abc")["url"] == "http://192.0.2.20:8098/ingest/abc/<name>?value=<v>"
    monkeypatch.setenv("METR_INGEST_DEFAULT_IPS", "")
    assert config.ingest_default_ips() == []


def test_timezone_in_schema(monkeypatch):
    from app import db
    monkeypatch.setenv("METR_TIMEZONE", "America/New_York")
    assert any("'America/New_York'" in a for a in db.statements())
    monkeypatch.setenv("METR_TIMEZONE", "Kein/Location")
    with pytest.raises(Exception):
        db.statements()


# ---------- Own ingest port ----------
def test_ingest_port_only_ingest(fresh, monkeypatch, tmp_path, key):
    port, ep = free_port(), free_port()
    env = dict(os.environ, METR_PORT=str(port), METR_INGEST_PORT_INTERNAL=str(ep), METR_LOGIN="on", METR_SECRET_KEY_FILE=str(key))
    log = open(tmp_path / "app.log", "wb")
    p = subprocess.Popen([sys.executable, "-m", "app.start"], cwd=PROJECT, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        def code(url):
            try:
                return urllib.request.urlopen(url, timeout=3).status
            except urllib.error.HTTPError as e:
                return e.code
        end_at = time.time() + 60
        while time.time() < end_at:
            try:
                if code(f"http://127.0.0.1:{port}/api/login") == 200 and code(f"http://127.0.0.1:{ep}/ingest/x/y") in (401, 403):
                    break
            except OSError:
                pass
            time.sleep(0.5)
        assert code(f"http://127.0.0.1:{port}/api/login") == 200
        assert code(f"http://127.0.0.1:{ep}/api/login") == 404       # UI/API not on the ingest port
        assert code(f"http://127.0.0.1:{ep}/") == 404
        assert code(f"http://127.0.0.1:{ep}/mcp") == 404
        assert code(f"http://127.0.0.1:{ep}/ingest/invalid/a?value=1") == 401
    finally:
        p.terminate()
        p.wait(15)
        log.close()


# ---------- Update check ----------
class _Response:
    def __init__(self, code, data):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


def test_update_check_with_dummy(foreign, monkeypatch):
    from app import config
    from app.api import system
    signIn(foreign)
    foreign.post("/api/login/password", json={"old": "admin", "newValue": NEW_PW})
    calls = []

    def get(url, **kw):
        calls.append((url, kw))
        return _Response(200, {"tag_name": "v1.4.0", "html_url": "https://github.com/x/y/releases/tag/v1.4.0", "body": "Neu"})
    monkeypatch.setattr(system.httpx, "get", get)
    monkeypatch.setenv("METR_BUILD_VERSION", "1.3.2")
    monkeypatch.setenv("METR_UPDATE_CHECK", "on")
    monkeypatch.setenv("METR_UPDATE_REPO", "example/metr-telemetry")
    system._state.update(time=0.0)
    d = foreign.get("/api/update").json()
    assert d["available"] is True and d["latest"] == "1.4.0" and d["current"] == "1.3.2" and d["button"] is False
    url, kw = calls[0]
    assert url == "https://api.github.com/repos/example/metr-telemetry/releases/latest"
    assert set(kw["headers"]) == {"Accept", "User-Agent"} and "1.3.2" not in json.dumps(kw)   # no data besides the request
    foreign.get("/api/update")
    assert len(calls) == 1                                    # cached (6 h)
    monkeypatch.setenv("METR_BUILD_VERSION", "1.4.0")
    assert foreign.get("/api/update").json()["available"] is False
    # turned off: no request
    monkeypatch.setenv("METR_UPDATE_CHECK", "off")
    system._state.update(time=0.0)
    assert foreign.get("/api/update").json()["check"] is False and len(calls) == 1
    assert config.update_repo() == "example/metr-telemetry"
    monkeypatch.setenv("METR_UPDATE_REPO", "../evil")
    assert config.update_repo() == ""
    # without updater: the button returns 409 with a note about the manual update
    r = foreign.post("/api/update")
    assert r.status_code == 409 and "docker compose pull" in r.json()["detail"]


def test_semver_comparison():
    from app.api.system import is_newer
    assert is_newer("1.10.0", "1.9.9") and is_newer("v2.0.0", "1.99.99") and is_newer("1.2.0", "1.2.0-rc1")
    assert not is_newer("1.2.0", "1.2.0") and not is_newer("1.1.9", "1.2.0") and not is_newer("broken", "1.0.0")
    assert is_newer("0.1.0", "0.0.0-dev")


# ---------- Updater ----------
@pytest.fixture
def updater(tmp_path, monkeypatch):
    """Updater with a mock for docker that only writes down its arguments."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "calls.txt"
    # a pull of one image for three services makes Compose print "Skipped - Image is already being pulled by app"
    (bin_ / "docker").write_text(f"#!/bin/sh\necho \"$@\" >> {log}\nsleep 0.3\n"
                                 "case \"$*\" in *\" pull \"*) echo 'backup Skipped - Image is already being pulled by app';; esac\n")
    (bin_ / "docker").chmod(0o755)
    port, token = free_port(), "u" * 48
    env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", METR_COMPOSE_PROJECT="metr-test", METR_INSTALL_DIR="/srv/metr",
               METR_UPDATER_TOKEN=token, METR_UPDATER_PORT=str(port))
    p = subprocess.Popen([sys.executable, str(PROJECT / "updater" / "updater.py")], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def request(method, path, tok=token, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body,
                                     headers={"Authorization": f"Bearer {tok}"} if tok else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    end_at = time.time() + 15
    while time.time() < end_at:
        try:
            request("GET", "/state")
            break
        except OSError:
            time.sleep(0.2)
    yield request, log
    p.terminate()
    p.wait(10)


def test_updater_limits(updater):
    request, log = updater
    assert request("GET", "/state", tok=None)[0] == 401
    assert request("POST", "/update", tok="wrong" * 10)[0] == 401
    assert request("POST", "/command", body=b'{"cmd":"rm -rf /"}')[0] == 404
    assert request("POST", "/update?service=db&image=evil")[0] == 404     # no parameters
    code, d = request("POST", "/update", body=b'{"image":"evil/image","services":["db"]}')
    assert code == 202 and d == {"started": True}
    assert request("POST", "/update")[0] == 409                           # already running
    end_at = time.time() + 20
    while request("GET", "/state")[1]["running"] and time.time() < end_at:
        time.sleep(0.2)
    st = request("GET", "/state")[1]
    assert st["result"] == "ok" and st["end"] is not None
    assert not any("Skipped" in z for z in st["table_rows"]), st["table_rows"]     # the backup did run (first step); no misleading line
    assert any("Step backup" in z for z in st["table_rows"])
    basis = "compose -p metr-test --project-directory /srv/metr -f /install/docker-compose.yml --env-file /install/.env"
    assert log.read_text().splitlines() == [
        f"{basis} exec -T backup python -m app.backup now pre-update",
        f"{basis} pull app collector backup",
        f"{basis} up -d --no-deps app collector backup"]
    assert "evil" not in log.read_text()
    assert request("POST", "/update")[0] == 202
    assert request("GET", "/state")[1]["end"] is None                      # a new run starts without the end time of the old one


def test_updater_without_project_does_nothing(tmp_path):
    env = dict(os.environ, METR_COMPOSE_PROJECT="Boese Projekt; rm", METR_INSTALL_DIR="/x", METR_UPDATER_TOKEN="t" * 40)
    code = "import importlib.util,sys;s=importlib.util.spec_from_file_location('u',sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);print(len(m.STEPS))"
    r = subprocess.run([sys.executable, "-c", code, str(PROJECT / "updater" / "updater.py")], env=env, capture_output=True, text=True)
    assert r.stdout.strip() == "0", r.stderr


# ---------- Backup ----------
def test_backup_keeps_the_last(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "pg_dump").write_text("#!/bin/sh\nwhile [ $# -gt 0 ]; do [ \"$1\" = -f ] && echo dump > \"$2\"; shift; done\n")
    (bin_ / "pg_dump").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("METR_BACKUP_DIR", str(tmp_path / "s"))
    from app import backup
    for i in range(5):
        (tmp_path / "s").mkdir(exist_ok=True)
        (tmp_path / "s" / f"pre-update-2026010{i}-000000.dump").write_text("alt")
    new_value = backup.now("pre-update")
    rest = sorted(p.name for p in (tmp_path / "s").glob("pre-update-*.dump"))
    assert len(rest) == 3 and new_value.name in rest and new_value.read_text() == "dump\n"
    assert not list((tmp_path / "s").glob("*.part"))


# ---------- Bilingual (de/en) ----------
def test_dictionaries_same_keys_and_placeholders():
    import re
    from app import i18n
    de, en = i18n._I18N["de"], i18n._I18N["en"]
    assert set(de) == set(en), sorted(set(de) ^ set(en))
    ph = lambda s: sorted(set(re.findall(r"\{(\w*)\}", s)))   # noqa: E731
    assert [k for k in de if ph(de[k]) != ph(en[k])] == []
    assert [k for k in de if not de[k].strip() or not en[k].strip()] == []
    for k in de:   # every text can be formatted with its placeholders
        de[k].format(**{p: 1 for p in ph(de[k])})
        en[k].format(**{p: 1 for p in ph(en[k])})


def test_language_from_header_line_and_parameter(foreign, monkeypatch):
    from app import i18n
    assert i18n.language_from_header("de-DE,de;q=0.9,en;q=0.8") == "de"
    assert i18n.language_from_header("fr;q=0.9, en;q=0.5") == "en"
    assert i18n.language_from_header("fr") is None
    monkeypatch.setenv("METR_LANGUAGE", "de")
    f = lambda **kw: foreign.post("/api/login", json={"name": "x", "password": "y"}, **kw)   # noqa: E731
    en = f(headers={"Accept-Language": "en-US,en;q=0.9"}).json()["detail"]
    de = f(headers={"Accept-Language": "de"}).json()["detail"]
    none = f().json()["detail"]          # without header: language of the installation (de)
    assert en == i18n._I18N["en"]["login_wrong"] and de == i18n._I18N["de"]["login_wrong"] == none
    # The query parameter language takes precedence over Accept-Language
    r = foreign.post("/api/login?language=en", json={"name": "x", "password": "y"}, headers={"Accept-Language": "de"})
    assert r.json()["detail"] == en
    monkeypatch.setenv("METR_LANGUAGE", "")
    assert f().json()["detail"] == en    # no setting: English
    assert i18n.t_installation("login_wrong") == en


def test_info_returns_installation_language(fresh, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    with TestClient(app) as cl:
        monkeypatch.setenv("METR_LANGUAGE", "en")
        assert cl.get("/api/info").json()["language"] == "en"
        monkeypatch.setenv("METR_LANGUAGE", "")
        assert cl.get("/api/info").json()["language"] == ""


def test_mcp_descriptions_english():
    import re
    from app import mcp_write, mcp_server
    i18n = [mcp_server.INSTRUCTIONS]
    for f in mcp_server.TOOLS + mcp_write.TOOLS + mcp_write.TOOLS_ASYNC:
        assert f.__doc__, f.__name__
        i18n.append(f.__doc__)
    german = re.compile(r"[äöüÄÖÜß]|\b(und|oder|nicht|der|die|das|mit|für|wird|Werte|Reihe|Nutzer|Zeitraum)\b")
    for t in i18n:
        assert not german.search(t), german.search(t).group(0) + " in: " + t[:80]


def _csv_series(kind="counter"):
    b = sql("INSERT INTO broker (name, host) VALUES ('B','192.0.2.1') RETURNING id")[0][0]
    rid = sql("INSERT INTO series (broker_id, topic, name, unit, kind) VALUES (%s,'t/z','Zähler','kWh',%s) RETURNING id",
              (b, kind))[0][0]
    sql("SELECT remove_retention_policy('reading', if_exists => true)", fetch=False)
    from datetime import datetime, timezone
    t0 = datetime(2026, 3, 10, 9, 0, 0, tzinfo=timezone.utc)
    sql("INSERT INTO reading (series_id, time, value, delta) VALUES (%s,%s,10.5,NULL), (%s,%s,12.25,1.75)",
        (rid, t0, rid, t0.replace(minute=0, second=30)), fetch=False)
    return rid


def test_csv_separator_and_decimal_by_language(api):
    rid = _csv_series()
    get = lambda **kw: api.get("/api/export.csv", **kw).content.decode().lstrip("﻿").splitlines()   # noqa: E731
    p = {"seriesList": str(rid)}
    z = get(params=p, headers={"Accept-Language": "de"})
    assert z[0] == "Zeit (Europe/Berlin);Zähler [kWh]" and z[1] == "2026-03-10 10:00:00;10,5"
    z = get(params=p, headers={"Accept-Language": "en"})
    assert z[0] == "Time (Europe/Berlin),Zähler [kWh]" and z[1] == "2026-03-10 10:00:00,10.5"
    # explicit parameters beat the language; language=en beats Accept-Language
    z = get(params={**p, "separator": "tab", "decimal": "point"}, headers={"Accept-Language": "de"})
    assert z[1] == "2026-03-10 10:00:00\t10.5"
    z = get(params={**p, "separator": "semicolon", "decimal": "point"}, headers={"Accept-Language": "en"})
    assert z[1] == "2026-03-10 10:00:00;10.5"
    z = get(params={**p, "language": "en"}, headers={"Accept-Language": "de"})
    assert z[0].startswith("Time (") and z[1].endswith("10.5")
    # Comma as separator and comma as decimal mark: the field is quoted
    z = get(params={**p, "separator": "comma", "decimal": "comma"})
    assert z[1] == '2026-03-10 10:00:00,"10,5"'
    # Header row of the metric level
    z = get(params={**p, "level": "hour"}, headers={"Accept-Language": "en"})
    assert z[0] == "Time (Europe/Berlin),Zähler [kWh] Minimum,Zähler [kWh] Maximum,Zähler [kWh] Average,Zähler [kWh] Consumption"
    z = get(params={**p, "level": "hour"}, headers={"Accept-Language": "de"})
    assert z[0] == "Zeit (Europe/Berlin);Zähler [kWh] Minimum;Zähler [kWh] Maximum;Zähler [kWh] Mittel;Zähler [kWh] Verbrauch"
    # Errors and invalid values
    assert api.get("/api/export.csv", params={**p, "separator": "x"}).status_code == 422
    assert api.get("/api/export.csv", params={**p, "decimal": "x"}).status_code == 422
    r = api.get("/api/export.csv", params={"seriesList": "9999"}, headers={"Accept-Language": "en"})
    assert r.status_code == 404 and r.json()["detail"] == "Series 9999 not found"
    r = api.get("/api/export.csv", params={"seriesList": "9999"}, headers={"Accept-Language": "de"})
    assert r.json()["detail"] == "Reihe 9999 nicht gefunden"


def test_install_script_language():
    """install.sh: METR_LANGUAGE or LANG selects the language. Only the text block is tested (the installation itself needs Docker)."""
    sourcetext = (PROJECT / "package" / "install.sh").read_text(encoding="utf-8")
    block = sourcetext[sourcetext.index("# ---------- Texts"):sourcetext.index("report() {")]
    assert "METR_LANGUAGE=$METR_LANGUAGE" in sourcetext   # appears in the generated .env
    # Both languages define the same T_ variables
    de, en = block.split("\nelse\n")
    names = lambda t: sorted({z.split("=")[0] for z in t.splitlines() if z.startswith("T_")})   # noqa: E731
    assert names(de) == names(en) and len(names(de)) > 15

    def run(**environment):
        env = {"PATH": os.environ["PATH"], **environment}
        r = subprocess.run(["bash", "-c", 'PRODUCT=x\n' + block + '\necho "$METR_LANGUAGE|$T_DONE"'], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()
    assert run(METR_LANGUAGE="en", LANG="de_DE.UTF-8") == "en|Done."
    assert run(METR_LANGUAGE="DE") == "de|Fertig."
    assert run(LANG="de_DE.UTF-8") == "de|Fertig."
    assert run(LANG="C", LC_ALL="fr_FR.UTF-8") == "en|Done."
    assert run(METR_LANGUAGE="xx", LANG="de_AT.UTF-8") == "de|Fertig."
    assert run() == "en|Done."
