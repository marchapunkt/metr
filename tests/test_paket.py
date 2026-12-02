"""Paket für fremde Installationen: Login, MCP-Zugangsschlüssel, Basis-URL, Update-Prüfung, Updater-Grenzen,
eigener Eingangs-Port, Zeitzone, Sicherung. Läuft in der Suite paket (tests/run.sh paket)."""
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

from conftest import PROJEKT, freier_port, sql

HEADER = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
NEU_PW = "ein-langes-passwort-42"


@pytest.fixture
def fremd(frisch, monkeypatch):
    """App wie bei einer Fremdinstallation: Login an, MCP nur mit Schlüssel, http-Adresse."""
    from fastapi.testclient import TestClient
    from app import anmeldung, db
    from app.api.main import app
    monkeypatch.setenv("METR_LOGIN", "on")
    monkeypatch.setenv("METR_MCP_NO_TOKEN", "off")
    monkeypatch.setenv("METR_BASE_URL", "http://rechner.example:8095")
    anmeldung.sperre.fehler.clear()
    with db.verbinden() as k:
        anmeldung.einrichten(k)
    with TestClient(app) as cl:
        yield cl
    anmeldung.sperre.fehler.clear()


def anmelden(cl, name="admin", pw="admin"):
    return cl.post("/api/anmeldung", json={"name": name, "passwort": pw})


# ---------- Login ----------
def test_erststart_admin_admin_mit_wechselzwang(fremd):
    assert fremd.get("/api/anmeldung").json() == {"login": True, "angemeldet": False, "benutzer": None, "muss_wechseln": False}
    assert fremd.get("/api/reihen").status_code == 401
    r = anmelden(fremd)
    assert r.status_code == 200 and r.json()["muss_wechseln"] is True
    ck = r.headers["set-cookie"].lower()
    assert "httponly" in ck and "samesite=strict" in ck and "secure" not in ck   # http-Adresse: kein Secure
    assert fremd.get("/api/reihen").status_code == 403                            # Wechselzwang
    assert fremd.get("/api/anmeldung").json()["muss_wechseln"] is True
    # Regeln für das neue Passwort
    assert fremd.post("/api/anmeldung/passwort", json={"alt": "admin", "neu": "kurz"}).status_code == 422
    assert fremd.post("/api/anmeldung/passwort", json={"alt": "admin", "neu": "admin"}).status_code == 422
    assert fremd.post("/api/anmeldung/passwort", json={"alt": "falsch", "neu": NEU_PW}).status_code == 403
    alt_cookie = fremd.cookies.get("metr_telemetry_sitzung")
    r = fremd.post("/api/anmeldung/passwort", json={"alt": "admin", "neu": NEU_PW})
    assert r.status_code == 200 and r.json()["muss_wechseln"] is False
    assert fremd.get("/api/reihen").status_code == 200
    # alte Sitzung gilt nicht mehr, admin/admin nicht mehr
    from app import anmeldung
    assert anmeldung.sitzung_lesen(alt_cookie) is None
    fremd.cookies.clear()
    assert anmelden(fremd).status_code == 401
    assert anmelden(fremd, pw=NEU_PW).json()["muss_wechseln"] is False
    h = sql("SELECT hash FROM benutzer WHERE name='admin'")[0][0]
    assert h.startswith("$argon2id$") and NEU_PW not in h
    assert all(len(t) == 64 for (t,) in sql("SELECT token_hash FROM sitzung"))   # nur SHA-256 gespeichert
    # Abmelden beendet die Sitzung
    fremd.post("/api/abmeldung")
    fremd.cookies.clear()
    assert fremd.get("/api/reihen").status_code == 401


def test_falsches_passwort_und_rate_limit(fremd):
    for _ in range(5):
        assert anmelden(fremd, pw="falsch").status_code == 401
    r = anmelden(fremd)                      # richtiges Passwort, aber gesperrt
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert anmelden(fremd, name="unbekannt", pw="x").status_code == 429   # gleiche Adresse gesperrt
    from app import anmeldung
    anmeldung.sperre.fehler.clear()
    assert anmelden(fremd).status_code == 200


def test_unbekannter_benutzer_gleiche_meldung(fremd):
    a, b = anmelden(fremd, name="niemand", pw="x"), anmelden(fremd, pw="falsch")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_fremde_herkunft_abgewiesen(fremd):
    anmelden(fremd)
    r = fremd.post("/api/anmeldung/passwort", json={"alt": "admin", "neu": NEU_PW}, headers={"Origin": "http://boese.example"})
    assert r.status_code == 403
    assert fremd.post("/api/anmeldung/passwort", json={"alt": "admin", "neu": NEU_PW},
                      headers={"Origin": "http://testserver"}).status_code == 200


def test_login_aus_wie_bisher(fremd, monkeypatch):
    monkeypatch.setenv("METR_LOGIN", "off")
    assert fremd.get("/api/reihen").status_code == 200
    assert fremd.get("/api/anmeldung").json()["login"] is False
    assert fremd.post("/api/anmeldung/passwort", json={"alt": "a", "neu": NEU_PW}).status_code == 409


def test_eingang_und_oberflaeche_ausserhalb_des_logins(fremd, monkeypatch):
    monkeypatch.setenv("METR_LOGIN", "off")
    q = fremd.post("/api/eingang/quellen", json={"name": "Gerät", "erlaubte_ips": ["192.0.2.7"]})
    monkeypatch.setenv("METR_LOGIN", "on")
    s = q.json()["schluessel"]
    # Absender des Testclients ist nicht erlaubt: 403 vom Eingang selbst, nicht 401 vom Login
    assert fremd.get(f"/eingang/{s}/a?wert=1").status_code == 403
    assert fremd.get("/eingang/falsch-falsch-falsch-falsch/a?wert=1").status_code == 401
    assert fremd.get("/").status_code in (200, 404)        # Oberfläche (falls gebaut) ohne Anmeldung
    assert fremd.get("/api/info").status_code == 401


# ---------- MCP-Zugang ----------
def _mcp(cl, token=None):
    h = dict(HEADER, **({"Authorization": f"Bearer {token}"} if token else {}))
    return cl.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})


def test_mcp_standard_aus_dann_nur_mit_schluessel(fremd):
    assert _mcp(fremd).status_code == 401
    anmelden(fremd)
    fremd.post("/api/anmeldung/passwort", json={"alt": "admin", "neu": NEU_PW})
    assert fremd.get("/api/mcp").json()["modus"] == "aus"
    r = fremd.put("/api/mcp", json={"an": True}).json()
    assert r["modus"] == "token" and r["adresse"] == "http://rechner.example:8095/mcp" and len(r["token"]) >= 40
    t1 = r["token"]
    assert "token" not in fremd.get("/api/mcp").json()                     # nur einmal sichtbar
    assert sql("SELECT wert FROM einstellung WHERE schluessel='mcp_token_hash'")[0][0] == hashlib.sha256(t1.encode()).hexdigest()
    fremd.cookies.clear()                                                   # MCP braucht keine Sitzung
    assert _mcp(fremd).status_code == 401
    assert _mcp(fremd, "falsch").status_code == 401
    ok = _mcp(fremd, t1)
    assert ok.status_code == 200 and len(ok.json()["result"]["tools"]) >= 11
    # fremder Host geht mit Schlüssel (kein Host-Schutz nötig)
    h = dict(HEADER, Authorization=f"Bearer {t1}", Host="192.0.2.99:8095")
    assert fremd.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 200
    anmelden(fremd, pw=NEU_PW)
    t2 = fremd.post("/api/mcp/token").json()["token"]
    assert _mcp(fremd, t1).status_code == 401 and _mcp(fremd, t2).status_code == 200
    fremd.put("/api/mcp", json={"an": False})
    assert _mcp(fremd, t2).status_code == 401


def test_mcp_ohne_token_per_umgebung(frisch, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    monkeypatch.setenv("METR_MCP_NO_TOKEN", "on")
    monkeypatch.setenv("METR_MCP_HOSTS", "statistik.example:3563")
    with TestClient(app) as cl:
        h = dict(HEADER, Host="statistik.example:3563")
        assert cl.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 200
        h = dict(HEADER, Host="boese.example")                                # Host-Schutz bleibt an
        assert cl.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code in (403, 421)
        assert cl.put("/api/mcp", json={"an": False}).status_code == 409
        assert cl.get("/api/mcp").json()["modus"] == "offen"


# ---------- Basis-URL und Zeitzone ----------
def test_basis_url_in_links(monkeypatch):
    from app import mcp_schreiben
    monkeypatch.setenv("METR_BASE_URL", "http://mein-pc.example:9000/")
    assert mcp_schreiben._link(7, "24h") == "http://mein-pc.example:9000/#/dashboard/7?zeitraum=24h"
    monkeypatch.delenv("METR_BASE_URL")
    monkeypatch.setenv("METR_PORT", "8123")
    assert mcp_schreiben._link(1) == "http://localhost:8123/#/dashboard/1"


def test_eingang_adresse_aus_basis_url_und_port(monkeypatch):
    from app import konfig
    from app.api import eingang
    monkeypatch.delenv("METR_INGEST_URL", raising=False)
    monkeypatch.setenv("METR_BASE_URL", "http://192.0.2.20:8095")
    monkeypatch.setenv("METR_INGEST_PORT", "8098")
    assert eingang.beispiel("abc")["url"] == "http://192.0.2.20:8098/eingang/abc/<name>?wert=<v>"
    monkeypatch.setenv("METR_INGEST_DEFAULT_IPS", "")
    assert konfig.eingang_standard_ips() == []


def test_zeitzone_in_schema(monkeypatch):
    from app import db
    monkeypatch.setenv("METR_TIMEZONE", "America/New_York")
    assert any("'America/New_York'" in a for a in db.anweisungen())
    monkeypatch.setenv("METR_TIMEZONE", "Kein/Ort")
    with pytest.raises(Exception):
        db.anweisungen()


# ---------- Eigener Eingangs-Port ----------
def test_eingangs_port_nur_eingang(frisch, monkeypatch, tmp_path, schluessel):
    port, ep = freier_port(), freier_port()
    env = dict(os.environ, METR_PORT=str(port), METR_INGEST_PORT_INTERNAL=str(ep), METR_LOGIN="on", METR_SECRET_KEY_FILE=str(schluessel))
    log = open(tmp_path / "app.log", "wb")
    p = subprocess.Popen([sys.executable, "-m", "app.start"], cwd=PROJEKT, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        def code(url):
            try:
                return urllib.request.urlopen(url, timeout=3).status
            except urllib.error.HTTPError as e:
                return e.code
        ende = time.time() + 60
        while time.time() < ende:
            try:
                if code(f"http://127.0.0.1:{port}/api/anmeldung") == 200 and code(f"http://127.0.0.1:{ep}/eingang/x/y") in (401, 403):
                    break
            except OSError:
                pass
            time.sleep(0.5)
        assert code(f"http://127.0.0.1:{port}/api/anmeldung") == 200
        assert code(f"http://127.0.0.1:{ep}/api/anmeldung") == 404       # Oberfläche/API nicht am Eingangs-Port
        assert code(f"http://127.0.0.1:{ep}/") == 404
        assert code(f"http://127.0.0.1:{ep}/mcp") == 404
        assert code(f"http://127.0.0.1:{ep}/eingang/ungueltig/a?wert=1") == 401
    finally:
        p.terminate()
        p.wait(15)
        log.close()


# ---------- Update-Prüfung ----------
class _Antwort:
    def __init__(self, code, daten):
        self.status_code, self._d = code, daten

    def json(self):
        return self._d


def test_update_pruefung_mit_attrappe(fremd, monkeypatch):
    from app import konfig
    from app.api import system
    anmelden(fremd)
    fremd.post("/api/anmeldung/passwort", json={"alt": "admin", "neu": NEU_PW})
    aufrufe = []

    def get(url, **kw):
        aufrufe.append((url, kw))
        return _Antwort(200, {"tag_name": "v1.4.0", "html_url": "https://github.com/x/y/releases/tag/v1.4.0", "body": "Neu"})
    monkeypatch.setattr(system.httpx, "get", get)
    monkeypatch.setenv("METR_BUILD_VERSION", "1.3.2")
    monkeypatch.setenv("METR_UPDATE_CHECK", "on")
    monkeypatch.setenv("METR_UPDATE_REPO", "beispiel/metr-telemetry")
    system._stand.update(zeit=0.0)
    d = fremd.get("/api/update").json()
    assert d["verfuegbar"] is True and d["neueste"] == "1.4.0" and d["aktuell"] == "1.3.2" and d["knopf"] is False
    url, kw = aufrufe[0]
    assert url == "https://api.github.com/repos/beispiel/metr-telemetry/releases/latest"
    assert set(kw["headers"]) == {"Accept", "User-Agent"} and "1.3.2" not in json.dumps(kw)   # keine Daten außer der Anfrage
    fremd.get("/api/update")
    assert len(aufrufe) == 1                                    # zwischengespeichert (6 h)
    monkeypatch.setenv("METR_BUILD_VERSION", "1.4.0")
    assert fremd.get("/api/update").json()["verfuegbar"] is False
    # abgeschaltet: keine Anfrage
    monkeypatch.setenv("METR_UPDATE_CHECK", "off")
    system._stand.update(zeit=0.0)
    assert fremd.get("/api/update").json()["pruefen"] is False and len(aufrufe) == 1
    assert konfig.update_repo() == "beispiel/metr-telemetry"
    monkeypatch.setenv("METR_UPDATE_REPO", "../boese")
    assert konfig.update_repo() == ""
    # ohne Updater: Knopf liefert 409 mit Hinweis auf das manuelle Update
    r = fremd.post("/api/update")
    assert r.status_code == 409 and "docker compose pull" in r.json()["detail"]


def test_semver_vergleich():
    from app.api.system import neuer
    assert neuer("1.10.0", "1.9.9") and neuer("v2.0.0", "1.99.99") and neuer("1.2.0", "1.2.0-rc1")
    assert not neuer("1.2.0", "1.2.0") and not neuer("1.1.9", "1.2.0") and not neuer("kaputt", "1.0.0")
    assert neuer("0.1.0", "0.0.0-dev")


# ---------- Updater ----------
@pytest.fixture
def updater(tmp_path, monkeypatch):
    """Updater mit einer Attrappe für docker, die nur ihre Argumente aufschreibt."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    protokoll = tmp_path / "aufrufe.txt"
    (bin_ / "docker").write_text(f"#!/bin/sh\necho \"$@\" >> {protokoll}\nsleep 0.3\n")
    (bin_ / "docker").chmod(0o755)
    port, token = freier_port(), "u" * 48
    env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", METR_COMPOSE_PROJECT="metr-test", METR_INSTALL_DIR="/srv/metr",
               METR_UPDATER_TOKEN=token, METR_UPDATER_PORT=str(port))
    p = subprocess.Popen([sys.executable, str(PROJEKT / "updater" / "updater.py")], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def anfrage(methode, pfad, tok=token, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{pfad}", method=methode, data=body,
                                     headers={"Authorization": f"Bearer {tok}"} if tok else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    ende = time.time() + 15
    while time.time() < ende:
        try:
            anfrage("GET", "/stand")
            break
        except OSError:
            time.sleep(0.2)
    yield anfrage, protokoll
    p.terminate()
    p.wait(10)


def test_updater_grenzen(updater):
    anfrage, protokoll = updater
    assert anfrage("GET", "/stand", tok=None)[0] == 401
    assert anfrage("POST", "/aktualisieren", tok="falsch" * 10)[0] == 401
    assert anfrage("POST", "/befehl", body=b'{"cmd":"rm -rf /"}')[0] == 404
    assert anfrage("POST", "/aktualisieren?dienst=db&image=boese")[0] == 404     # keine Parameter
    code, d = anfrage("POST", "/aktualisieren", body=b'{"image":"boese/image","dienste":["db"]}')
    assert code == 202 and d == {"gestartet": True}
    assert anfrage("POST", "/aktualisieren")[0] == 409                           # läuft schon
    ende = time.time() + 20
    while anfrage("GET", "/stand")[1]["laeuft"] and time.time() < ende:
        time.sleep(0.2)
    st = anfrage("GET", "/stand")[1]
    assert st["ergebnis"] == "ok"
    basis = "compose -p metr-test --project-directory /srv/metr -f /install/docker-compose.yml --env-file /install/.env"
    assert protokoll.read_text().splitlines() == [
        f"{basis} exec -T sicherung python -m app.sicherung jetzt vor-update",
        f"{basis} pull app collector sicherung",
        f"{basis} up -d --no-deps app collector sicherung"]
    assert "boese" not in protokoll.read_text()


def test_updater_ohne_projekt_tut_nichts(tmp_path):
    env = dict(os.environ, METR_COMPOSE_PROJECT="Boese Projekt; rm", METR_INSTALL_DIR="/x", METR_UPDATER_TOKEN="t" * 40)
    code = "import importlib.util,sys;s=importlib.util.spec_from_file_location('u',sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);print(len(m.SCHRITTE))"
    r = subprocess.run([sys.executable, "-c", code, str(PROJEKT / "updater" / "updater.py")], env=env, capture_output=True, text=True)
    assert r.stdout.strip() == "0", r.stderr


# ---------- Sicherung ----------
def test_sicherung_behaelt_die_letzten(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "pg_dump").write_text("#!/bin/sh\nwhile [ $# -gt 0 ]; do [ \"$1\" = -f ] && echo dump > \"$2\"; shift; done\n")
    (bin_ / "pg_dump").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("METR_BACKUP_DIR", str(tmp_path / "s"))
    from app import sicherung
    for i in range(5):
        (tmp_path / "s").mkdir(exist_ok=True)
        (tmp_path / "s" / f"vor-update-2026010{i}-000000.dump").write_text("alt")
    neu = sicherung.jetzt("vor-update")
    reste = sorted(p.name for p in (tmp_path / "s").glob("vor-update-*.dump"))
    assert len(reste) == 3 and neu.name in reste and neu.read_text() == "dump\n"
    assert not list((tmp_path / "s").glob("*.teil"))


# ---------- Auslöser unter neuem Namen ----------
def test_alter_ausloesername_wird_ersetzt(frisch):
    from app import db
    alt = "reihe_" + "alt_schuetzen"
    sql(f"CREATE FUNCTION {alt}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$", fetch=False)
    sql(f"CREATE TRIGGER {alt} BEFORE UPDATE ON reihe FOR EACH ROW EXECUTE FUNCTION {alt}()", fetch=False)
    db.anwenden()
    namen = {r[0] for r in sql("SELECT tgname FROM pg_trigger WHERE tgrelid='reihe'::regclass AND NOT tgisinternal")}
    assert "reihe_nutzer_schuetzen" in namen and alt not in namen


# ---------- Zweisprachigkeit (de/en) ----------
def test_woerterbuecher_gleiche_schluessel_und_platzhalter():
    import re
    from app import texte
    de, en = texte._TEXTE["de"], texte._TEXTE["en"]
    assert set(de) == set(en), sorted(set(de) ^ set(en))
    ph = lambda s: sorted(set(re.findall(r"\{(\w*)\}", s)))   # noqa: E731
    assert [k for k in de if ph(de[k]) != ph(en[k])] == []
    assert [k for k in de if not de[k].strip() or not en[k].strip()] == []
    for k in de:   # jeder Text lässt sich mit seinen Platzhaltern formatieren
        de[k].format(**{p: 1 for p in ph(de[k])})
        en[k].format(**{p: 1 for p in ph(en[k])})


def test_sprache_aus_kopfzeile_und_parameter(fremd, monkeypatch):
    from app import texte
    assert texte.sprache_aus_kopf("de-DE,de;q=0.9,en;q=0.8") == "de"
    assert texte.sprache_aus_kopf("fr;q=0.9, en;q=0.5") == "en"
    assert texte.sprache_aus_kopf("fr") is None
    monkeypatch.setenv("METR_LANGUAGE", "de")
    f = lambda **kw: fremd.post("/api/anmeldung", json={"name": "x", "passwort": "y"}, **kw)   # noqa: E731
    en = f(headers={"Accept-Language": "en-US,en;q=0.9"}).json()["detail"]
    de = f(headers={"Accept-Language": "de"}).json()["detail"]
    ohne = f().json()["detail"]          # ohne Kopfzeile: Sprache der Installation (de)
    assert en == texte._TEXTE["en"]["anmeldung_falsch"] and de == texte._TEXTE["de"]["anmeldung_falsch"] == ohne
    # Query-Parameter sprache hat Vorrang vor Accept-Language
    r = fremd.post("/api/anmeldung?sprache=en", json={"name": "x", "passwort": "y"}, headers={"Accept-Language": "de"})
    assert r.json()["detail"] == en
    monkeypatch.setenv("METR_LANGUAGE", "")
    assert f().json()["detail"] == en    # ohne Angabe: Englisch
    assert texte.t_installation("anmeldung_falsch") == en


def test_info_liefert_installationssprache(frisch, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.main import app
    with TestClient(app) as cl:
        monkeypatch.setenv("METR_LANGUAGE", "en")
        assert cl.get("/api/info").json()["sprache"] == "en"
        monkeypatch.setenv("METR_LANGUAGE", "")
        assert cl.get("/api/info").json()["sprache"] == ""


def test_mcp_beschreibungen_englisch():
    import re
    from app import mcp_schreiben, mcp_server
    texte = [mcp_server.ANLEITUNG]
    for f in mcp_server.WERKZEUGE + mcp_schreiben.WERKZEUGE + mcp_schreiben.WERKZEUGE_ASYNC:
        assert f.__doc__, f.__name__
        texte.append(f.__doc__)
    deutsch = re.compile(r"[äöüÄÖÜß]|\b(und|oder|nicht|der|die|das|mit|für|wird|Werte|Reihe|Nutzer|Zeitraum)\b")
    for t in texte:
        assert not deutsch.search(t), deutsch.search(t).group(0) + " in: " + t[:80]


def _csv_reihe(art="zaehler"):
    b = sql("INSERT INTO broker (name, host) VALUES ('B','192.0.2.1') RETURNING id")[0][0]
    rid = sql("INSERT INTO reihe (broker_id, topic, name, einheit, art) VALUES (%s,'t/z','Zähler','kWh',%s) RETURNING id",
              (b, art))[0][0]
    sql("SELECT remove_retention_policy('messwert', if_exists => true)", fetch=False)
    from datetime import datetime, timezone
    t0 = datetime(2026, 3, 10, 9, 0, 0, tzinfo=timezone.utc)
    sql("INSERT INTO messwert (reihe_id, zeit, wert, delta) VALUES (%s,%s,10.5,NULL), (%s,%s,12.25,1.75)",
        (rid, t0, rid, t0.replace(minute=0, second=30)), fetch=False)
    return rid


def test_csv_trenner_und_dezimal_nach_sprache(api):
    rid = _csv_reihe()
    holen = lambda **kw: api.get("/api/export.csv", **kw).content.decode().lstrip("﻿").splitlines()   # noqa: E731
    p = {"reihen": str(rid)}
    z = holen(params=p, headers={"Accept-Language": "de"})
    assert z[0] == "Zeit (Europe/Berlin);Zähler [kWh]" and z[1] == "2026-03-10 10:00:00;10,5"
    z = holen(params=p, headers={"Accept-Language": "en"})
    assert z[0] == "Time (Europe/Berlin),Zähler [kWh]" and z[1] == "2026-03-10 10:00:00,10.5"
    # explizite Parameter schlagen die Sprache; sprache=en schlägt Accept-Language
    z = holen(params={**p, "trenner": "tab", "dezimal": "punkt"}, headers={"Accept-Language": "de"})
    assert z[1] == "2026-03-10 10:00:00\t10.5"
    z = holen(params={**p, "trenner": "semikolon", "dezimal": "punkt"}, headers={"Accept-Language": "en"})
    assert z[1] == "2026-03-10 10:00:00;10.5"
    z = holen(params={**p, "sprache": "en"}, headers={"Accept-Language": "de"})
    assert z[0].startswith("Time (") and z[1].endswith("10.5")
    # Komma als Trenner und Komma als Dezimalzeichen: das Feld wird in Anführungszeichen gesetzt
    z = holen(params={**p, "trenner": "komma", "dezimal": "komma"})
    assert z[1] == '2026-03-10 10:00:00,"10,5"'
    # Kopfzeilen der Kennzahl-Ebene
    z = holen(params={**p, "ebene": "stunde"}, headers={"Accept-Language": "en"})
    assert z[0] == "Time (Europe/Berlin),Zähler [kWh] Minimum,Zähler [kWh] Maximum,Zähler [kWh] Average,Zähler [kWh] Consumption"
    z = holen(params={**p, "ebene": "stunde"}, headers={"Accept-Language": "de"})
    assert z[0] == "Zeit (Europe/Berlin);Zähler [kWh] Minimum;Zähler [kWh] Maximum;Zähler [kWh] Mittel;Zähler [kWh] Verbrauch"
    # Fehler und ungültige Werte
    assert api.get("/api/export.csv", params={**p, "trenner": "x"}).status_code == 422
    assert api.get("/api/export.csv", params={**p, "dezimal": "x"}).status_code == 422
    r = api.get("/api/export.csv", params={"reihen": "9999"}, headers={"Accept-Language": "en"})
    assert r.status_code == 404 and r.json()["detail"] == "Series 9999 not found"
    r = api.get("/api/export.csv", params={"reihen": "9999"}, headers={"Accept-Language": "de"})
    assert r.json()["detail"] == "Reihe 9999 nicht gefunden"


def test_install_skript_sprache():
    """install.sh: METR_LANGUAGE oder LANG wählt die Sprache. Getestet wird nur der Textblock (die Installation selbst braucht Docker)."""
    quelltext = (PROJEKT / "paket" / "install.sh").read_text(encoding="utf-8")
    block = quelltext[quelltext.index("# ---------- Texte"):quelltext.index("melde() {")]
    assert "METR_LANGUAGE=$METR_LANGUAGE" in quelltext   # steht in der erzeugten .env
    # Beide Sprachen definieren dieselben T_-Variablen
    de, en = block.split("\nelse\n")
    namen = lambda t: sorted({z.split("=")[0] for z in t.splitlines() if z.startswith("T_")})   # noqa: E731
    assert namen(de) == namen(en) and len(namen(de)) > 15

    def lauf(**umgebung):
        env = {"PATH": os.environ["PATH"], **umgebung}
        r = subprocess.run(["bash", "-c", 'PRODUKT=x\n' + block + '\necho "$METR_LANGUAGE|$T_FERTIG"'], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()
    assert lauf(METR_LANGUAGE="en", LANG="de_DE.UTF-8") == "en|Done."
    assert lauf(METR_LANGUAGE="DE") == "de|Fertig."
    assert lauf(LANG="de_DE.UTF-8") == "de|Fertig."
    assert lauf(LANG="C", LC_ALL="fr_FR.UTF-8") == "en|Done."
    assert lauf(METR_LANGUAGE="xx", LANG="de_AT.UTF-8") == "de|Fertig."
    assert lauf() == "en|Done."
