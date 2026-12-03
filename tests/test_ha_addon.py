"""Home Assistant add-on (homeassistant/): files and config.yaml against the add-on schema (own check, plus the
official linter if METR_TEST_ADDON_LINTER points to app-linter), then the image with a simulated supervisor (only with
METR_TEST_ADDON_IMAGE): own Docker network like hassio (172.30.32.0/23), mock on 172.30.32.2 as supervisor
(/core/websocket, /core/api/config) and ingress proxy, add-on on 172.30.32.10.

Verifiable only on a real Home Assistant OS (see DOCS.md and report): build by the supervisor on the device, ingress
via the frontend (session, sidebar, panel_admin), real SUPERVISOR_TOKEN and its rights, HEALTHCHECK as
restart trigger, cold backup and restore, aarch64 hardware."""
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

from conftest import PROJECT, wait

HA = PROJECT / "homeassistant"
ADDON = HA / "metr"
CONFIG = yaml.safe_load((ADDON / "config.yaml").read_text())
DOCKERFILE = (ADDON / "Dockerfile").read_text()
RUN = (ADDON / "run.sh").read_text()

# Keys and values per the supervisor's add-on schema (excerpt: everything this add-on uses)
ARCH = {"amd64", "aarch64", "armv7", "armhf", "i386"}
TYPES = re.compile(r"^(str|bool|int|float|url|email|password|port|match\(.+\)|list\([^|()]+(\|[^|()]+)*\))\??$")


def png_size(p: pathlib.Path) -> tuple[int, int]:
    raw = p.read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", p
    return struct.unpack(">II", raw[16:24])


def test_addon_files_and_repository():
    for f in ("config.yaml", "Dockerfile", "run.sh", "DOCS.md", "README.md", "CHANGELOG.md", "icon.png", "logo.png",
              "translations/de.yaml", "translations/en.yaml"):
        assert (ADDON / f).is_file(), f
    assert not (ADDON / "build.yaml").exists()            # deprecated by the supervisor: everything in the Dockerfile
    assert png_size(ADDON / "icon.png") == (128, 128) and png_size(ADDON / "logo.png") == (250, 100)
    # repository.yaml: in homeassistant/ in the source repo, in the root folder in the exported (public) layout
    repo_file = next(f for f in (HA / "repository.yaml", PROJECT / "repository.yaml") if f.is_file())
    repo = yaml.safe_load(repo_file.read_text())
    assert set(repo) == {"name", "url", "maintainer"} and repo["url"].startswith("https://github.com/")
    export = PROJECT / "veroeffentlichen" / "export.sh"      # present only in the private source repo
    if export.is_file():
        text = export.read_text()
        assert "homeassistant" in text and "repository.yaml" in text   # sits in the root folder of the public repo
    assert os.access(ADDON / "run.sh", os.X_OK)


def test_config_against_addon_schema():
    c = CONFIG
    for k in ("name", "version", "slug", "description", "arch"):
        assert c.get(k), k
    assert isinstance(c["version"], str) and re.fullmatch(r"\d+\.\d+\.\d+", c["version"])
    assert re.fullmatch(r"[a-z0-9_]+", c["slug"])
    assert set(c["arch"]) == {"amd64", "aarch64"} and set(c["arch"]) <= ARCH
    assert c["ingress"] is True and c["ingress_port"] == 8095 and c["ingress_stream"] is True
    assert c["panel_icon"].startswith("mdi:") and c["homeassistant_api"] is True and c["backup"] == "cold"
    assert "panel_admin" not in c                          # default true: administrators only
    for outdated in ("watchdog", "startup", "image", "build_from", "auth_api"):
        assert outdated not in c, outdated                 # deprecated, default value or not wanted (local build)
    for p, w in c["ports"].items():
        assert re.fullmatch(r"\d+/(tcp|udp)", p) and (w is None or isinstance(w, int))
    assert set(c["ports_description"]) == set(c["ports"])
    schema, options = c["schema"], c["options"]
    for k, t in schema.items():
        assert TYPES.match(t), (k, t)
    for k, v in options.items():                          # every option has a type and matches it
        t = schema[k]
        if t.startswith("list("):
            assert v in t[5:t.index(")")].split("|"), (k, v)
        elif t.rstrip("?") == "bool":
            assert isinstance(v, bool), k
        else:
            assert isinstance(v, str), k
    for k, t in schema.items():                            # optional values (type with ?) are not in options
        assert (k in options) != t.endswith("?"), k
    for language in ("de", "en"):
        tr = yaml.safe_load((ADDON / "translations" / f"{language}.yaml").read_text())
        assert set(tr["configuration"]) == set(schema), language
        assert all(v.get("name") and v.get("description") for v in tr["configuration"].values())
        assert set(tr["network"]) == set(c["ports"]), language
    # Version: config.yaml = default in the Dockerfile = top entry in the changelog
    assert f"ARG BUILD_VERSION={c['version']}" in DOCKERFILE
    assert re.search(r"^## (\S+)", (ADDON / "CHANGELOG.md").read_text(), re.M).group(1) == c["version"]


def test_dockerfile_and_start():
    # same database as the Compose package (digest), application from the image of the same version, health check
    digest = re.search(r"timescaledb:2\.32\.1-pg17@(sha256:[0-9a-f]{64})", (PROJECT / "package" / "docker-compose.yml").read_text()).group(1)
    assert re.search(rf"^FROM timescale/timescaledb:2\.32\.1-pg17@{digest}$", DOCKERFILE, re.M)
    assert re.search(r"^FROM \$\{METR_IMAGE\}:\$\{BUILD_VERSION\} AS metr$", DOCKERFILE, re.M)
    assert "HEALTHCHECK" in DOCKERFILE and "/api/login" in DOCKERFILE
    # Start: database on the socket only, collector local only, services never as root, ingress and supervisor source on
    assert "listen_addresses=''" in RUN and "--auth-host=reject" in RUN
    for part in ("METR_COLLECTOR_BIND=127.0.0.1", "METR_INGRESS=on", "METR_HA_SUPERVISOR=on", "METR_LOGIN=on", "METR_MCP_NO_TOKEN=off",
                 "METR_UPDATE_CHECK=off", "gosu 10010:10010", "wait -n", "/data/options.json"):
        assert part in RUN, part
    r = subprocess.run(["bash", "-n", str(ADDON / "run.sh")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(not os.environ.get("METR_TEST_ADDON_LINTER"), reason="METR_TEST_ADDON_LINTER not set (app-linter from frenck/action-addon-linter)")
def test_official_linter():
    r = subprocess.run([os.environ["METR_TEST_ADDON_LINTER"], "--format", "text", str(ADDON)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "No problems found" in r.stdout, r.stdout + r.stderr


# ---------- Image with simulated supervisor ----------
IMAGE = os.environ.get("METR_TEST_ADDON_IMAGE", "")
P = os.environ.get("METR_TEST_PREFIX", "mqttstat-test")
D = os.environ.get("METR_TEST_DOCKER", "sudo -n docker").split()
TOKEN = "supervisortoken." + "f00d" * 12
PROXY, ADDON_IP, NETWORK = "172.30.32.2", "172.30.32.10", f"{P}-hassio"
INGRESS = f"http://{PROXY}:8099/api/hassio_ingress/testsitzung"


def docker(*a, check=True, timeout=120):
    r = subprocess.run([*D, *a], capture_output=True, text=True, timeout=timeout)
    if check:
        assert r.returncode == 0, f"docker {a}: {r.stderr}"
    return r


@pytest.fixture(scope="module")
def addon(tmp_path_factory):
    if not IMAGE:
        pytest.skip("METR_TEST_ADDON_IMAGE not set (build the add-on image: tests/run.sh ha with METR_TEST_ADDON=1)")
    data = tmp_path_factory.mktemp("addon-data")
    (data / "options.json").write_text(json.dumps({"language": "auto", "mcp": False}))
    names = [f"{P}-supervisor", f"{P}-addon"]
    docker("rm", "-f", *names, check=False)
    docker("network", "rm", NETWORK, check=False)
    docker("network", "create", "--subnet", "172.30.32.0/23", "--gateway", "172.30.32.1", NETWORK)
    try:
        docker("run", "-d", "--name", names[0], "--network", NETWORK, "--ip", PROXY, "--network-alias", "supervisor",
               "-v", f"{PROJECT / 'tests'}:/t:ro", "--entrypoint", "/opt/metr/bin/python", IMAGE, "/t/ha_mock.py",
               "--port", "80", "--path", "/core/websocket", "--token", TOKEN, "--timezone", "Europe/Vienna",
               "--ingress", "8099", "--target", f"http://{ADDON_IP}:8095")
        docker("run", "-d", "--name", names[1], "--network", NETWORK, "--ip", ADDON_IP, "-e", f"SUPERVISOR_TOKEN={TOKEN}",
               "-v", f"{data}:/data", IMAGE)
        def reachable():
            state = docker("inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", names[1]).stdout.split()
            if state[0] in ("exited", "dead"):   # fail at once with the log instead of waiting for the time limit
                out = docker("logs", names[1], check=False)
                pytest.fail(f"The add-on stopped with exit code {state[1]}:\n{(out.stdout + out.stderr)[-1500:]}")
            return httpx.get(f"{INGRESS}/api/login", timeout=3).status_code == 200
        wait(reachable, 240, 2, "add-on via ingress")
        yield {"data": data, "name": names[1]}
    finally:
        r = docker("logs", names[1], check=False)
        log = r.stdout + r.stderr
        docker("rm", "-f", *names, check=False)
        docker("network", "rm", NETWORK, check=False)
        # Database files belong to the user postgres in the container: delete them inside the container
        docker("run", "--rm", "-v", f"{data}:/data", "--entrypoint", "sh", IMAGE, "-c", "rm -rf /data/* /data/.[!.]*", check=False)
        shutil.rmtree(data, ignore_errors=True)
        assert TOKEN not in log                            # token never in the add-on log


def ingress(method, path, **kw):
    kw.setdefault("timeout", 10)
    return httpx.request(method, f"{INGRESS}{path}", **kw)


def test_addon_ingress_supervisor_source_and_recording(addon):
    a = ingress("GET", "/api/login").json()
    assert a == {"login": True, "loggedIn": True, "username": "Test Admin", "must_change": False, "ingress": True}
    info = ingress("GET", "/api/info").json()
    assert info["timezone"] == "Europe/Vienna" and info["version"] == CONFIG["version"]    # time zone from Home Assistant
    q = wait(lambda: next((b for b in ingress("GET", "/api/broker").json() if b["type"] == "ha" and b["status"] == "connected"), None),
              60, 1, "supervisor source connected")
    assert q["supervisor"] and q["token_set"] and q["url"] == "http://supervisor/core" and TOKEN not in json.dumps(q)
    tree = wait(lambda: ingress("GET", f"/api/broker/{q['id']}/tree").json()["topics"], 30, 1, "tree")
    t = next(x for x in tree if x["topic"] == "sensor/outdoor")
    assert t["info"]["area"] == "Garden" and t["info"]["name"] == "Außentemperatur"
    # Record via ingress (writing: Origin matches the host under which HA was called)
    o = {"Origin": f"http://{PROXY}:8099"}
    for mu in ("sensor/outdoor", "sensor/electricity_total"):
        r = ingress("POST", "/api/selection", json={"broker_id": q["id"], "pattern": mu}, headers=o)
        assert r.status_code == 201, r.text
    assert ingress("POST", "/api/selection", json={"broker_id": q["id"], "pattern": "switch/pump"},
                   headers={"Origin": "http://evil.example"}).status_code == 403
    # Values and metadata (the collector fills them in at a 5 s interval) for both series
    series_list = wait(lambda: (x := [r for r in ingress("GET", "/api/series").json() if r["topic"] in ("sensor/outdoor", "sensor/electricity_total")
                                  and r["last_value_time"] and r["unit"]]) and len(x) == 2 and x, 40, 1, "values and metadata from HA")
    assert len(series_list) == 2
    s = next(r for r in series_list if r["topic"] == "sensor/electricity_total")
    assert s["kind"] == "counter" and s["unit"] == "kWh" and s["room"] in ("", "Garden")
    w = ingress("GET", f"/api/series/{s['id']}/values").json()
    assert w and w[0]["value"] >= 1000


def test_addon_ui_under_ingress_path(addon):
    html = ingress("GET", "/").text
    scripts = re.findall(r'src="([^"]+\.js)"', html)
    assert scripts and all(x.startswith("./") for x in scripts)          # relative: works under the prefix
    js = ingress("GET", "/" + scripts[0][2:])
    assert js.status_code == 200 and "hassio_ingress" not in js.text   # no fixed path: the base comes from the address


def test_addon_protection_outside_ingress(addon):
    header = {"X-Remote-User-Name": "evil", "X-Remote-User-Display-Name": "Evil", "X-Ingress-Path": "/x"}
    # directly to the add-on (sender is not the ingress proxy): headers do not count, login required
    r = httpx.get(f"http://{ADDON_IP}:8095/api/broker", headers=header, timeout=10)
    assert r.status_code == 401
    assert httpx.get(f"http://{ADDON_IP}:8095/api/login", headers=header, timeout=10).json()["loggedIn"] is False
    # Database and collector are not reachable in the network
    for port in (5432, 8096):
        r = subprocess.run([*D, "exec", f"{P}-supervisor", "/opt/metr/bin/python", "-c",
                            f"import socket; socket.create_connection(('{ADDON_IP}', {port}), 3)"], capture_output=True, timeout=30)
        assert r.returncode != 0, port
    # MCP off via option
    assert ingress("POST", "/mcp", json={}).status_code == 404


def test_addon_restart_keeps_data_and_service_end_stops(addon):
    before = ingress("GET", "/api/series").json()
    docker("restart", addon["name"], timeout=120)
    wait(lambda: ingress("GET", "/api/login", timeout=3).status_code == 200, 180, 2, "after restart")
    after = ingress("GET", "/api/series").json()
    assert {r["id"] for r in before} <= {r["id"] for r in after}
    assert len([b for b in ingress("GET", "/api/broker").json() if b["type"] == "ha"]) == 1   # no second source
    # If a service ends (here the collector), the add-on stops with an error (the supervisor restarts it)
    docker("exec", addon["name"], "pkill", "-f", "app.collector")
    wait(lambda: docker("inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", addon["name"]).stdout.strip() == "false 1",
          30, 1, "add-on stopped")
