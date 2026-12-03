"""Mock of the Home Assistant WebSocket API (and of the supervisor) for tests.

Supports: auth (one token), get_states, config/{area,device,entity}_registry/list, subscribe_events, ping/pong,
setting states (sends state_changed to all subscribers), restart on the same port, "stumm" (mute: no longer answers,
for the keepalive test). Records whether the token ever arrived other than in the login message (must never happen).
As supervisor mock (add-on test): path /core/websocket, plus GET /core/api/config (time zone, language).

Run as a program: python ha_mock.py --port 80 --pfad /core/websocket --token <t> [--zeitzone Europe/Berlin]
                     [--ingress 8099 --ziel http://addon:8095]
With --ingress it also plays the supervisor's ingress proxy: /api/hassio_ingress/<token>/<rest> goes to
<ziel>/<rest>, with X-Ingress-Path, X-Remote-User-Id/-Name/-Display-Name, X-Forwarded-For/-Host/-Proto and
X-Hass-Source; responses are passed through (including the live stream).
"""
import argparse
import http
import json
import threading
import time

from websockets.datastructures import Headers
from websockets.http11 import Response
from websockets.sync.server import serve

VERSION = "2026.11.3"


class HaMock:
    def __init__(self, token: str, path: str = "/api/websocket", port: int = 0, host: str = "127.0.0.1",
                 timezone: str = "Europe/Berlin", language: str = "de"):
        self.token, self.path, self.port, self.host = token, path, port, host
        self.timezone, self.language = timezone, language
        self.states: dict[str, dict] = {}
        self.areas = [{"area_id": "kitchen", "name": "Küche"}, {"area_id": "garden", "name": "Garden"}]
        self.devices = [{"id": "device1", "area_id": "garden"}]
        self.entities: list[dict] = []
        self.subscriptions: list[tuple] = []          # (ws, id, event_type)
        self.lock = threading.Lock()
        self.mute = False
        self.logins = 0
        self.rejected = 0
        self.messages: list[str] = []     # everything that arrived (without the login message)
        self.server = None

    # --- Control ---
    def start(self):
        self.server = serve(self._session, self.host, self.port, process_request=self._http, max_size=2 ** 24)
        self.port = self.server.socket.getsockname()[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server = None
        with self.lock:
            for ws, _, _ in self.subscriptions:
                try:
                    ws.close()
                except Exception:  # noqa: BLE001
                    pass
            self.subscriptions = []

    def restart(self, pause: float = 1.0):
        self.stop()
        time.sleep(pause)
        self.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def set(self, entity_id: str, state, attributes: dict | None = None, send: bool = True):
        new_value = {"entity_id": entity_id, "state": str(state), "attributes": attributes or {},
               "last_changed": "2026-12-01T10:00:00+00:00", "last_updated": "2026-12-01T10:00:00+00:00"}
        with self.lock:
            alt = self.states.get(entity_id)
            self.states[entity_id] = new_value
            subscriptions = [(ws, i) for ws, i, et in self.subscriptions if et == "state_changed"]
        if send:
            for ws, i in subscriptions:
                try:
                    ws.send(json.dumps({"id": i, "type": "event", "event": {
                        "event_type": "state_changed", "data": {"entity_id": entity_id, "old_state": alt, "new_state": new_value}}}))
                except Exception:  # noqa: BLE001 (connection gone)
                    pass

    def register_updated(self):
        with self.lock:
            subscriptions = [(ws, i) for ws, i, et in self.subscriptions if et == "entity_registry_updated"]
        for ws, i in subscriptions:
            ws.send(json.dumps({"id": i, "type": "event", "event": {"event_type": "entity_registry_updated", "data": {}}}))

    # --- Server ---
    def _http(self, conn, request):
        if request.path == "/core/api/config":   # supervisor mock: time zone and language of HA
            auth = request.headers.get("Authorization", "")
            if auth != f"Bearer {self.token}":
                return Response(401, "Unauthorized", Headers(), b"")
            body = json.dumps({"time_zone": self.timezone, "language": self.language, "version": VERSION}).encode()
            return Response(200, "OK", Headers([("Content-Type", "application/json")]), body)
        if request.path != self.path:
            return conn.respond(http.HTTPStatus.NOT_FOUND, "not here\n")
        return None

    def _session(self, ws):
        ws.send(json.dumps({"type": "auth_required", "ha_version": VERSION}))
        try:
            m = json.loads(ws.recv(timeout=10))
        except Exception:  # noqa: BLE001
            return
        if m.get("type") != "auth" or m.get("access_token") != self.token:
            self.rejected += 1
            ws.send(json.dumps({"type": "auth_invalid", "message": "Invalid access token or password"}))
            return
        self.logins += 1
        ws.send(json.dumps({"type": "auth_ok", "ha_version": VERSION}))
        try:
            for raw in ws:
                self.messages.append(raw)
                if self.mute:
                    continue
                m = json.loads(raw)
                i, type = m.get("id"), m.get("type")
                if type == "ping":
                    ws.send(json.dumps({"id": i, "type": "pong"}))
                elif type == "get_states":
                    with self.lock:
                        erg = list(self.states.values())
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": erg}))
                elif type == "config/area_registry/list":
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": self.areas}))
                elif type == "config/device_registry/list":
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": self.devices}))
                elif type == "config/entity_registry/list":
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": self.entities}))
                elif type == "subscribe_events":
                    with self.lock:
                        self.subscriptions.append((ws, i, m.get("event_type")))
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": None}))
                else:
                    ws.send(json.dumps({"id": i, "type": "result", "success": False,
                                        "error": {"code": "unknown_command", "message": "Unknown command."}}))
        except Exception:  # noqa: BLE001 (connection closed)
            pass
        finally:
            with self.lock:
                self.subscriptions = [a for a in self.subscriptions if a[0] is not ws]


def start_ingress(port: int, dest: str):
    import http.client
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlsplit
    z = urlsplit(dest)
    GONE = {"host", "connection", "keep-alive", "transfer-encoding", "upgrade", "proxy-connection", "x-remote-user-id",
           "x-remote-user-name", "x-remote-user-display-name", "x-ingress-path", "x-forwarded-for", "x-forwarded-host"}

    class Proxy(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def _continue(self):
            parts = self.path.split("/", 4)          # ['', 'api', 'hassio_ingress', token, rest]
            if len(parts) < 4 or parts[1:3] != ["api", "hassio_ingress"]:
                self.send_error(404)
                return
            prefix = "/".join(parts[:4])
            rest = "/" + (parts[4] if len(parts) > 4 else "")
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            header = {k: v for k, v in self.headers.items() if k.lower() not in GONE}
            header.update({"X-Ingress-Path": prefix, "X-Remote-User-Id": "a1b2c3", "X-Remote-User-Name": "testadmin",
                         "X-Remote-User-Display-Name": "Test Admin", "X-Forwarded-For": self.client_address[0],
                         "X-Forwarded-Host": self.headers.get("Host", ""), "X-Forwarded-Proto": "http",
                         "X-Hass-Source": "core.ingress"})
            c = http.client.HTTPConnection(z.hostname, z.port or 80, timeout=30)
            try:
                c.request(self.command, rest, body=body, headers=header)
                r = c.getresponse()
            except OSError:
                self.send_error(502)
                return
            self.send_response(r.status, r.reason)
            for k, v in r.getheaders():
                if k.lower() not in ("connection", "transfer-encoding", "keep-alive"):
                    self.send_header(k, v)
            self.end_headers()
            try:
                while True:
                    part = r.read1(65536)
                    if not part:
                        break
                    self.wfile.write(part)
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                c.close()

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _continue

    srv = ThreadingHTTPServer(("0.0.0.0", port), Proxy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=80)
    p.add_argument("--path", default="/core/websocket")
    p.add_argument("--token", required=True)
    p.add_argument("--timezone", default="Europe/Berlin")
    p.add_argument("--language", default="de")
    p.add_argument("--ingress", type=int, default=0)
    p.add_argument("--target", default="")
    a = p.parse_args()
    h = HaMock(a.token, a.path, a.port, "0.0.0.0", a.timezone, a.language).start()
    if a.ingress:
        start_ingress(a.ingress, a.target)
    h.entities = [{"entity_id": "sensor.outdoor", "area_id": "garden", "device_id": None}]
    h.set("sensor.outdoor", "7.5", {"friendly_name": "Außentemperatur", "unit_of_measurement": "°C",
                                     "device_class": "temperature", "state_class": "measurement"})
    h.set("sensor.electricity_total", "1000.0", {"friendly_name": "Strom gesamt", "unit_of_measurement": "kWh",
                                              "device_class": "energy", "state_class": "total_increasing"})
    h.set("switch.pump", "off", {"friendly_name": "Pump"})
    print(f"Mock ready on port {h.port}", flush=True)
    # Change the value every 2 s (for the recording in the add-on test)
    n = 0
    while True:
        time.sleep(2)
        n += 1
        h.set("sensor.outdoor", f"{7.5 + n * 0.1:.1f}", h.states["sensor.outdoor"]["attributes"])
        h.set("sensor.electricity_total", f"{1000 + n * 0.5:.1f}", h.states["sensor.electricity_total"]["attributes"])


if __name__ == "__main__":
    main()
