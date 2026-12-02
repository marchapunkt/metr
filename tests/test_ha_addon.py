"""Home-Assistant-Add-on (homeassistant/): Dateien und config.yaml gegen das Add-on-Schema (eigene Prüfung, dazu der
offizielle Linter, wenn METR_TEST_ADDON_LINTER auf app-linter zeigt), dann das Image mit simuliertem Supervisor (nur mit
METR_TEST_ADDON_IMAGE): eigenes Docker-Netz wie hassio (172.30.32.0/23), Attrappe auf 172.30.32.2 als Supervisor
(/core/websocket, /core/api/config) und Ingress-Proxy, Add-on auf 172.30.32.10.

Nur auf echtem Home Assistant OS prüfbar (siehe DOCS.md und Bericht): Bau durch den Supervisor auf dem Gerät, Ingress
über das Frontend (Sitzung, Seitenleiste, panel_admin), echtes SUPERVISOR_TOKEN und dessen Rechte, HEALTHCHECK als
Neustart-Auslöser, kalte Sicherung und Wiederherstellung, aarch64-Hardware."""
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import time

import httpx
import pytest
import yaml

from conftest import PROJEKT, warte

HA = PROJEKT / "homeassistant"
ADDON = HA / "metr"
CONFIG = yaml.safe_load((ADDON / "config.yaml").read_text())
DOCKERFILE = (ADDON / "Dockerfile").read_text()
RUN = (ADDON / "run.sh").read_text()

# Schlüssel und Werte nach dem Add-on-Schema des Supervisors (Auszug: alles, was dieses Add-on nutzt)
ARCH = {"amd64", "aarch64", "armv7", "armhf", "i386"}
TYPEN = re.compile(r"^(str|bool|int|float|url|email|password|port|match\(.+\)|list\([^|()]+(\|[^|()]+)*\))\??$")


def png_groesse(p: pathlib.Path) -> tuple[int, int]:
    roh = p.read_bytes()
    assert roh[:8] == b"\x89PNG\r\n\x1a\n", p
    return struct.unpack(">II", roh[16:24])


def test_addon_dateien_und_repository():
    for f in ("config.yaml", "Dockerfile", "run.sh", "DOCS.md", "README.md", "CHANGELOG.md", "icon.png", "logo.png",
              "translations/de.yaml", "translations/en.yaml"):
        assert (ADDON / f).is_file(), f
    assert not (ADDON / "build.yaml").exists()            # vom Supervisor abgekündigt: alles im Dockerfile
    assert png_groesse(ADDON / "icon.png") == (128, 128) and png_groesse(ADDON / "logo.png") == (250, 100)
    repo = yaml.safe_load((HA / "repository.yaml").read_text())
    assert set(repo) == {"name", "url", "maintainer"} and repo["url"].startswith("https://github.com/")
    export = PROJEKT / "veroeffentlichen" / "export.sh"      # nur im privaten Quell-Repo vorhanden
    if export.is_file():
        text = export.read_text()
        assert "homeassistant" in text and "repository.yaml" in text   # liegt im öffentlichen Repo im Wurzelordner
    assert os.access(ADDON / "run.sh", os.X_OK)


def test_config_gegen_addon_schema():
    c = CONFIG
    for k in ("name", "version", "slug", "description", "arch"):
        assert c.get(k), k
    assert isinstance(c["version"], str) and re.fullmatch(r"\d+\.\d+\.\d+", c["version"])
    assert re.fullmatch(r"[a-z0-9_]+", c["slug"])
    assert set(c["arch"]) == {"amd64", "aarch64"} and set(c["arch"]) <= ARCH
    assert c["ingress"] is True and c["ingress_port"] == 8095 and c["ingress_stream"] is True
    assert c["panel_icon"].startswith("mdi:") and c["homeassistant_api"] is True and c["backup"] == "cold"
    assert "panel_admin" not in c                          # Standard true: nur Administratoren
    for veraltet in ("watchdog", "startup", "image", "build_from", "auth_api"):
        assert veraltet not in c, veraltet                 # abgekündigt, Standardwert oder nicht gewollt (lokaler Bau)
    for p, w in c["ports"].items():
        assert re.fullmatch(r"\d+/(tcp|udp)", p) and (w is None or isinstance(w, int))
    assert set(c["ports_description"]) == set(c["ports"])
    schema, optionen = c["schema"], c["options"]
    for k, t in schema.items():
        assert TYPEN.match(t), (k, t)
    for k, v in optionen.items():                          # jede Option hat einen Typ und passt dazu
        t = schema[k]
        if t.startswith("list("):
            assert v in t[5:t.index(")")].split("|"), (k, v)
        elif t.rstrip("?") == "bool":
            assert isinstance(v, bool), k
        else:
            assert isinstance(v, str), k
    for k, t in schema.items():                            # optionale Werte (Typ mit ?) stehen nicht in options
        assert (k in optionen) != t.endswith("?"), k
    for sprache in ("de", "en"):
        tr = yaml.safe_load((ADDON / "translations" / f"{sprache}.yaml").read_text())
        assert set(tr["configuration"]) == set(schema), sprache
        assert all(v.get("name") and v.get("description") for v in tr["configuration"].values())
        assert set(tr["network"]) == set(c["ports"]), sprache
    # Version: config.yaml = Vorgabe im Dockerfile = oberster Eintrag im Changelog
    assert f"ARG BUILD_VERSION={c['version']}" in DOCKERFILE
    assert re.search(r"^## (\S+)", (ADDON / "CHANGELOG.md").read_text(), re.M).group(1) == c["version"]


def test_dockerfile_und_start():
    # gleiche Datenbank wie das Compose-Paket (Digest), Anwendung aus dem Image gleicher Version, Gesundheitsprüfung
    digest = re.search(r"timescaledb:2\.32\.1-pg17@(sha256:[0-9a-f]{64})", (PROJEKT / "paket" / "docker-compose.yml").read_text()).group(1)
    assert re.search(rf"^FROM timescale/timescaledb:2\.32\.1-pg17@{digest}$", DOCKERFILE, re.M)
    assert re.search(r"^FROM \$\{METR_IMAGE\}:\$\{BUILD_VERSION\} AS metr$", DOCKERFILE, re.M)
    assert "HEALTHCHECK" in DOCKERFILE and "/api/anmeldung" in DOCKERFILE
    # Start: Datenbank nur am Socket, Collector nur lokal, Dienste nie als root, Ingress und Supervisor-Quelle an
    assert "listen_addresses=''" in RUN and "--auth-host=reject" in RUN
    for teil in ("METR_COLLECTOR_BIND=127.0.0.1", "METR_INGRESS=on", "METR_HA_SUPERVISOR=on", "METR_LOGIN=on", "METR_MCP_NO_TOKEN=off",
                 "METR_UPDATE_CHECK=off", "gosu 10010:10010", "wait -n", "/data/options.json"):
        assert teil in RUN, teil
    r = subprocess.run(["bash", "-n", str(ADDON / "run.sh")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(not os.environ.get("METR_TEST_ADDON_LINTER"), reason="METR_TEST_ADDON_LINTER nicht gesetzt (app-linter von frenck/action-addon-linter)")
def test_offizieller_linter():
    r = subprocess.run([os.environ["METR_TEST_ADDON_LINTER"], "--format", "text", str(ADDON)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "No problems found" in r.stdout, r.stdout + r.stderr


# ---------- Image mit simuliertem Supervisor ----------
BILD = os.environ.get("METR_TEST_ADDON_IMAGE", "")
P = os.environ.get("METR_TEST_PREFIX", "mqttstat-test")
D = os.environ.get("METR_TEST_DOCKER", "sudo -n docker").split()
TOKEN = "supervisortoken." + "f00d" * 12
PROXY, ADDON_IP, NETZ = "172.30.32.2", "172.30.32.10", f"{P}-hassio"
INGRESS = f"http://{PROXY}:8099/api/hassio_ingress/testsitzung"


def docker(*a, pruefen=True, timeout=120):
    r = subprocess.run([*D, *a], capture_output=True, text=True, timeout=timeout)
    if pruefen:
        assert r.returncode == 0, f"docker {a}: {r.stderr}"
    return r


@pytest.fixture(scope="module")
def addon(tmp_path_factory):
    if not BILD:
        pytest.skip("METR_TEST_ADDON_IMAGE nicht gesetzt (Add-on-Image bauen: tests/run.sh ha mit METR_TEST_ADDON=1)")
    daten = tmp_path_factory.mktemp("addon-daten")
    (daten / "options.json").write_text(json.dumps({"sprache": "auto", "mcp": False}))
    namen = [f"{P}-supervisor", f"{P}-addon"]
    docker("rm", "-f", *namen, pruefen=False)
    docker("network", "rm", NETZ, pruefen=False)
    docker("network", "create", "--subnet", "172.30.32.0/23", "--gateway", "172.30.32.1", NETZ)
    try:
        docker("run", "-d", "--name", namen[0], "--network", NETZ, "--ip", PROXY, "--network-alias", "supervisor",
               "-v", f"{PROJEKT / 'tests'}:/t:ro", "--entrypoint", "/opt/metr/bin/python", BILD, "/t/ha_attrappe.py",
               "--port", "80", "--pfad", "/core/websocket", "--token", TOKEN, "--zeitzone", "Europe/Vienna",
               "--ingress", "8099", "--ziel", f"http://{ADDON_IP}:8095")
        docker("run", "-d", "--name", namen[1], "--network", NETZ, "--ip", ADDON_IP, "-e", f"SUPERVISOR_TOKEN={TOKEN}",
               "-v", f"{daten}:/data", BILD)
        warte(lambda: httpx.get(f"{INGRESS}/api/anmeldung", timeout=3).status_code == 200, 240, 2, "Add-on über Ingress")
        yield {"daten": daten, "name": namen[1]}
    finally:
        r = docker("logs", namen[1], pruefen=False)
        log = r.stdout + r.stderr
        docker("rm", "-f", *namen, pruefen=False)
        docker("network", "rm", NETZ, pruefen=False)
        # Datenbank-Dateien gehören dem Benutzer postgres im Container: im Container löschen
        docker("run", "--rm", "-v", f"{daten}:/data", "--entrypoint", "sh", BILD, "-c", "rm -rf /data/* /data/.[!.]*", pruefen=False)
        shutil.rmtree(daten, ignore_errors=True)
        assert TOKEN not in log                            # Token nie im Protokoll des Add-ons


def ingress(methode, pfad, **kw):
    kw.setdefault("timeout", 10)
    return httpx.request(methode, f"{INGRESS}{pfad}", **kw)


def test_addon_ingress_supervisor_quelle_und_aufzeichnung(addon):
    a = ingress("GET", "/api/anmeldung").json()
    assert a == {"login": True, "angemeldet": True, "benutzer": "Test Admin", "muss_wechseln": False, "ingress": True}
    info = ingress("GET", "/api/info").json()
    assert info["zeitzone"] == "Europe/Vienna" and info["version"] == "0.1.0"    # Zeitzone aus Home Assistant
    q = warte(lambda: next((b for b in ingress("GET", "/api/broker").json() if b["typ"] == "ha" and b["status"] == "verbunden"), None),
              60, 1, "Supervisor-Quelle verbunden")
    assert q["supervisor"] and q["token_gesetzt"] and q["url"] == "http://supervisor/core" and TOKEN not in json.dumps(q)
    baum = warte(lambda: ingress("GET", f"/api/broker/{q['id']}/baum").json()["topics"], 30, 1, "Baum")
    t = next(x for x in baum if x["topic"] == "sensor/aussen")
    assert t["info"]["bereich"] == "Garten" and t["info"]["name"] == "Außentemperatur"
    # Aufzeichnen über Ingress (schreibend: Origin passt zum Host, unter dem HA aufgerufen wurde)
    o = {"Origin": f"http://{PROXY}:8099"}
    for mu in ("sensor/aussen", "sensor/strom_gesamt"):
        r = ingress("POST", "/api/auswahl", json={"broker_id": q["id"], "muster": mu}, headers=o)
        assert r.status_code == 201, r.text
    assert ingress("POST", "/api/auswahl", json={"broker_id": q["id"], "muster": "switch/pumpe"},
                   headers={"Origin": "http://boese.example"}).status_code == 403
    # Werte und Metadaten (der Collector füllt sie im 5-s-Takt nach) für beide Reihen
    reihen = warte(lambda: (x := [r for r in ingress("GET", "/api/reihen").json() if r["topic"] in ("sensor/aussen", "sensor/strom_gesamt")
                                  and r["letzter_wert_zeit"] and r["einheit"]]) and len(x) == 2 and x, 40, 1, "Werte und Metadaten aus HA")
    assert len(reihen) == 2
    s = next(r for r in reihen if r["topic"] == "sensor/strom_gesamt")
    assert s["art"] == "zaehler" and s["einheit"] == "kWh" and s["raum"] in ("", "Garten")
    w = ingress("GET", f"/api/reihen/{s['id']}/werte").json()
    assert w and w[0]["wert"] >= 1000


def test_addon_oberflaeche_unter_ingress_pfad(addon):
    html = ingress("GET", "/").text
    skripte = re.findall(r'src="([^"]+\.js)"', html)
    assert skripte and all(x.startswith("./") for x in skripte)          # relativ: funktioniert unter dem Präfix
    js = ingress("GET", "/" + skripte[0][2:])
    assert js.status_code == 200 and "hassio_ingress" not in js.text   # kein fester Pfad: Basis kommt aus der Adresse


def test_addon_schutz_ausserhalb_ingress(addon):
    kopf = {"X-Remote-User-Name": "boese", "X-Remote-User-Display-Name": "Boese", "X-Ingress-Path": "/x"}
    # direkt ans Add-on (Absender ist nicht der Ingress-Proxy): Kopfzeilen zählen nicht, Anmeldung nötig
    r = httpx.get(f"http://{ADDON_IP}:8095/api/broker", headers=kopf, timeout=10)
    assert r.status_code == 401
    assert httpx.get(f"http://{ADDON_IP}:8095/api/anmeldung", headers=kopf, timeout=10).json()["angemeldet"] is False
    # Datenbank und Collector sind im Netz nicht erreichbar
    for port in (5432, 8096):
        r = subprocess.run([*D, "exec", f"{P}-supervisor", "/opt/metr/bin/python", "-c",
                            f"import socket; socket.create_connection(('{ADDON_IP}', {port}), 3)"], capture_output=True, timeout=30)
        assert r.returncode != 0, port
    # MCP per Option aus
    assert ingress("POST", "/mcp", json={}).status_code == 404


def test_addon_neustart_behaelt_daten_und_dienstende_stoppt(addon):
    vorher = ingress("GET", "/api/reihen").json()
    docker("restart", addon["name"], timeout=120)
    warte(lambda: ingress("GET", "/api/anmeldung", timeout=3).status_code == 200, 180, 2, "nach Neustart")
    nachher = ingress("GET", "/api/reihen").json()
    assert {r["id"] for r in vorher} <= {r["id"] for r in nachher}
    assert len([b for b in ingress("GET", "/api/broker").json() if b["typ"] == "ha"]) == 1   # keine zweite Quelle
    # Endet ein Dienst (hier der Collector), stoppt das Add-on mit Fehler (Supervisor startet es neu)
    docker("exec", addon["name"], "pkill", "-f", "app.collector")
    warte(lambda: docker("inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", addon["name"]).stdout.strip() == "false 1",
          30, 1, "Add-on beendet")
