"""Flow of the end-to-end test against a freshly installed instance (standard library only).
Called from tests/e2e_fresh_install.sh. Part 1: login, forced password change, broker, recording, HTTP input, MCP,
backup. Part 2: update via button to the new version, data stays."""
import argparse
import http.cookiejar
import json
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

PW = "e2e-password-lang-1"
a = argparse.ArgumentParser()
for n in ("url", "ingest", "version", "broker", "mqtt-container", "docker", "target", "project"):
    a.add_argument("--" + n, required=True)
a.add_argument("--part", type=int, required=True)
A = a.parse_args()
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
error = 0


def ok(name, bed, info=""):
    global error
    print(("  passed: " if bed else "  FAILED: ") + name + ("" if bed else f" {info}"), flush=True)
    error += 0 if bed else 1


def request(method, path, body=None, basis=None, header=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request((basis or A.url) + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(header or {})})
    try:
        with op.open(req, timeout=15) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw and r.headers.get_content_type() == "application/json" else raw.decode())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode()


def wait(fn, sec, text):
    end_at = time.time() + sec
    while time.time() < end_at:
        try:
            v = fn()
            if v:
                return v
        except (OSError, KeyError, ValueError, TypeError):
            pass
        time.sleep(1)
    ok(text, False, "timeout")
    sys.exit(1)


def send(topic, value):
    subprocess.run(A.docker.split() + ["exec", A.mqtt_container, "mosquitto_pub", "-t", topic, "-m", str(value)], check=True, timeout=30)


def compose(*args):
    return subprocess.run(A.docker.split() + ["compose", "-p", A.project, *args], cwd=A.dest, capture_output=True, text=True, timeout=300)


if A.part == 1:
    ok("without login: /api blocked", request("GET", "/api/series")[0] == 401)
    ok("wrong password rejected", request("POST", "/api/login", {"name": "admin", "password": "no"})[0] == 401)
    c, d = request("POST", "/api/login", {"name": "admin", "password": "admin"})
    ok("admin/admin logs in, change required", c == 200 and d["must_change"] is True, d)
    ok("before the change: 403", request("GET", "/api/series")[0] == 403)
    c, d = request("POST", "/api/login/password", {"old": "admin", "newValue": PW})
    ok("password changed", c == 200 and d["must_change"] is False, d)
    c, info = request("GET", "/api/info")
    ok(f"version {A.version}, time zone, login on", c == 200 and info["version"] == A.version and info["login"] and info["timezone"] == "Europe/Berlin", info)
    ok("updater set up (button)", info["update_button"] is True, info)
    c, b = request("POST", "/api/broker", {"name": "Test-Broker", "host": A.broker, "port": 1883})
    ok("broker added", c == 201, b)
    wait(lambda: request("GET", f"/api/broker/{b['id']}")[1]["status"] == "connected", 60, "broker connected")
    ok("broker connected", True)

    def in_tree():
        send("e2e/heating/flow", 40)
        return any(t["topic"] == "e2e/heating/flow" for t in request("GET", f"/api/broker/{b['id']}/tree")[1]["topics"])
    wait(in_tree, 60, "topic in the tree")
    ok("topic appears in the tree", True)
    c, aw = request("POST", "/api/selection", {"broker_id": b["id"], "pattern": "e2e/heating/flow"})
    ok("topic selected for recording", c == 201 and aw["series_id"], aw)
    rid = aw["series_id"]

    def values():
        send("e2e/heating/flow", 41.5)
        return len(request("GET", f"/api/series/{rid}/values")[1]) >= 1
    wait(values, 60, "values recorded")
    ok("values recorded", True)
    # HTTP input on its own port (sender comes via the Docker proxy: allow the network of the Docker gateways)
    c, q = request("POST", "/api/ingest/sources", {"name": "Gerät", "allowed_ips": ["172.16.0.0/12", "127.0.0.1"], "direct": True})
    ok("HTTP source created, example uses the ingest port", c == 201 and f":{A.ingest.rsplit(':', 1)[1]}/ingest/" in q["example"]["url"], q.get("example"))
    c, t = request("GET", f"/ingest/{q['key']}/e2e/outdoor?value=3,5", basis=A.ingest)
    ok("value accepted via the ingest port", c == 200 and "recorded" in t, (c, t))
    ok("UI/API blocked on the ingest port", request("GET", "/api/info", basis=A.ingest)[0] == 404)
    # MCP: off, then with key
    mcp = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    acc = {"Accept": "application/json, text/event-stream"}
    ok("MCP without key blocked", request("POST", "/mcp", mcp, header=acc)[0] == 401)
    c, m = request("PUT", "/api/mcp", {"enabled": True})
    c2, tl = request("POST", "/mcp", mcp, header={**acc, "Authorization": f"Bearer {m.get('token', '')}"})
    ok("MCP with key: tool list", c == 200 and c2 == 200 and len(tl["result"]["tools"]) >= 11, (c, c2))
    # Manual backup; the file is in the folder backups/
    r = compose("exec", "-T", "backup", "python", "-m", "app.backup", "now", "manual")
    files = list(pathlib.Path(A.dest, "backups").glob("manual-*.dump"))
    ok("backup created (pg_dump in the container)", r.returncode == 0 and files and files[0].stat().st_size > 1000, r.stderr[-300:])
    c, u = request("GET", "/api/update")
    ok("update status retrievable", c == 200 and u["current"] == A.version and u["button"] is True, u)
else:
    c, d = request("POST", "/api/login", {"name": "admin", "password": PW})
    ok("login with own password", c == 200 and d["must_change"] is False, d)
    series_before = request("GET", "/api/series")[1]
    c, d = request("POST", "/api/update")
    ok("update started via button", c == 202, d)
    ok("second click rejected (already running)", request("POST", "/api/update")[0] in (409, 503, 502))

    def finished():
        c, l = request("GET", "/api/update/run")
        if c == 200 and not l["running"] and l["result"]:
            return l
    run = wait(finished, 900, "update finished")
    ok("updater reports ok", run["result"] == "ok", run)
    print("   " + "\n   ".join(run["table_rows"][-12:]))
    info = wait(lambda: (lambda r: r[1] if r[0] == 200 and r[1]["version"] == A.version else None)(request("GET", "/api/info")), 180,
                 "new version running")
    ok(f"app reports {A.version} after the update", info["version"] == A.version, info)
    ok("session still valid, series unchanged", [r["id"] for r in request("GET", "/api/series")[1]] == [r["id"] for r in series_before])
    ok("backup created before the update", len(list(pathlib.Path(A.dest, "backups").glob("pre-update-*.dump"))) == 1)
    rid = series_before[0]["id"]
    before = len(request("GET", f"/api/series/{rid}/values")[1])
    def new_value():
        send("e2e/heating/flow", 42)
        return len(request("GET", f"/api/series/{rid}/values")[1]) > before
    wait(new_value, 90, "recording after the update")
    ok("recording continues after the update", True)
    ps = compose("ps", "--format", "{{.Service}} {{.State}}").stdout
    ok("all services running (db, collector, app, backup, updater)", all(f"{s} running" in ps for s in ("db", "collector", "app", "backup", "updater")), ps)

print(f"\n{'PASSED' if not error else 'FAILED'}: part {A.part}, {error} errors")
sys.exit(1 if error else 0)
