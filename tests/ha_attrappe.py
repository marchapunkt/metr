"""Attrappe der Home-Assistant-WebSocket-API (und des Supervisors) für Tests.

Kann: auth (ein Token), get_states, config/{area,device,entity}_registry/list, subscribe_events, ping/pong,
Zustände setzen (sendet state_changed an alle Abonnenten), Neustart auf demselben Port, "stumm" (antwortet nicht mehr,
für den Keepalive-Test). Merkt sich, ob das Token je anders als in der Anmeldenachricht ankam (darf nie passieren).
Als Supervisor-Attrappe (Add-on-Test): Pfad /core/websocket, dazu GET /core/api/config (Zeitzone, Sprache).

Aufruf als Programm: python ha_attrappe.py --port 80 --pfad /core/websocket --token <t> [--zeitzone Europe/Berlin]
                     [--ingress 8099 --ziel http://addon:8095]
Mit --ingress spielt sie zusätzlich den Ingress-Proxy des Supervisors: /api/hassio_ingress/<token>/<rest> geht an
<ziel>/<rest>, mit X-Ingress-Path, X-Remote-User-Id/-Name/-Display-Name, X-Forwarded-For/-Host/-Proto und
X-Hass-Source; Antworten werden durchgereicht (auch der Live-Strom).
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


class HaAttrappe:
    def __init__(self, token: str, pfad: str = "/api/websocket", port: int = 0, host: str = "127.0.0.1",
                 zeitzone: str = "Europe/Berlin", sprache: str = "de"):
        self.token, self.pfad, self.port, self.host = token, pfad, port, host
        self.zeitzone, self.sprache = zeitzone, sprache
        self.zustaende: dict[str, dict] = {}
        self.bereiche = [{"area_id": "kueche", "name": "Küche"}, {"area_id": "garten", "name": "Garten"}]
        self.geraete = [{"id": "geraet1", "area_id": "garten"}]
        self.entitaeten: list[dict] = []
        self.abos: list[tuple] = []          # (ws, id, event_type)
        self.lock = threading.Lock()
        self.stumm = False
        self.anmeldungen = 0
        self.abgelehnt = 0
        self.nachrichten: list[str] = []     # alles, was ankam (ohne die Anmeldenachricht)
        self.server = None

    # --- Steuerung ---
    def start(self):
        self.server = serve(self._sitzung, self.host, self.port, process_request=self._http, max_size=2 ** 24)
        self.port = self.server.socket.getsockname()[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server = None
        with self.lock:
            for ws, _, _ in self.abos:
                try:
                    ws.close()
                except Exception:  # noqa: BLE001
                    pass
            self.abos = []

    def neustart(self, pause: float = 1.0):
        self.stop()
        time.sleep(pause)
        self.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def setze(self, entity_id: str, state, attributes: dict | None = None, senden: bool = True):
        neu = {"entity_id": entity_id, "state": str(state), "attributes": attributes or {},
               "last_changed": "2026-12-01T10:00:00+00:00", "last_updated": "2026-12-01T10:00:00+00:00"}
        with self.lock:
            alt = self.zustaende.get(entity_id)
            self.zustaende[entity_id] = neu
            abos = [(ws, i) for ws, i, et in self.abos if et == "state_changed"]
        if senden:
            for ws, i in abos:
                try:
                    ws.send(json.dumps({"id": i, "type": "event", "event": {
                        "event_type": "state_changed", "data": {"entity_id": entity_id, "old_state": alt, "new_state": neu}}}))
                except Exception:  # noqa: BLE001 (Verbindung weg)
                    pass

    def register_geaendert(self):
        with self.lock:
            abos = [(ws, i) for ws, i, et in self.abos if et == "entity_registry_updated"]
        for ws, i in abos:
            ws.send(json.dumps({"id": i, "type": "event", "event": {"event_type": "entity_registry_updated", "data": {}}}))

    # --- Server ---
    def _http(self, conn, request):
        if request.path == "/core/api/config":   # Supervisor-Attrappe: Zeitzone und Sprache von HA
            auth = request.headers.get("Authorization", "")
            if auth != f"Bearer {self.token}":
                return Response(401, "Unauthorized", Headers(), b"")
            body = json.dumps({"time_zone": self.zeitzone, "language": self.sprache, "version": VERSION}).encode()
            return Response(200, "OK", Headers([("Content-Type", "application/json")]), body)
        if request.path != self.pfad:
            return conn.respond(http.HTTPStatus.NOT_FOUND, "nicht hier\n")
        return None

    def _sitzung(self, ws):
        ws.send(json.dumps({"type": "auth_required", "ha_version": VERSION}))
        try:
            m = json.loads(ws.recv(timeout=10))
        except Exception:  # noqa: BLE001
            return
        if m.get("type") != "auth" or m.get("access_token") != self.token:
            self.abgelehnt += 1
            ws.send(json.dumps({"type": "auth_invalid", "message": "Invalid access token or password"}))
            return
        self.anmeldungen += 1
        ws.send(json.dumps({"type": "auth_ok", "ha_version": VERSION}))
        try:
            for roh in ws:
                self.nachrichten.append(roh)
                if self.stumm:
                    continue
                m = json.loads(roh)
                i, typ = m.get("id"), m.get("type")
                if typ == "ping":
                    ws.send(json.dumps({"id": i, "type": "pong"}))
                elif typ == "get_states":
                    with self.lock:
                        erg = list(self.zustaende.values())
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": erg}))
                elif typ == "config/area_registry/list":
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": self.bereiche}))
                elif typ == "config/device_registry/list":
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": self.geraete}))
                elif typ == "config/entity_registry/list":
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": self.entitaeten}))
                elif typ == "subscribe_events":
                    with self.lock:
                        self.abos.append((ws, i, m.get("event_type")))
                    ws.send(json.dumps({"id": i, "type": "result", "success": True, "result": None}))
                else:
                    ws.send(json.dumps({"id": i, "type": "result", "success": False,
                                        "error": {"code": "unknown_command", "message": "Unknown command."}}))
        except Exception:  # noqa: BLE001 (Verbindung zu)
            pass
        finally:
            with self.lock:
                self.abos = [a for a in self.abos if a[0] is not ws]


def ingress_starten(port: int, ziel: str):
    import http.client
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlsplit
    z = urlsplit(ziel)
    WEG = {"host", "connection", "keep-alive", "transfer-encoding", "upgrade", "proxy-connection", "x-remote-user-id",
           "x-remote-user-name", "x-remote-user-display-name", "x-ingress-path", "x-forwarded-for", "x-forwarded-host"}

    class Proxy(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def _weiter(self):
            teile = self.path.split("/", 4)          # ['', 'api', 'hassio_ingress', token, rest]
            if len(teile) < 4 or teile[1:3] != ["api", "hassio_ingress"]:
                self.send_error(404)
                return
            praefix = "/".join(teile[:4])
            rest = "/" + (teile[4] if len(teile) > 4 else "")
            laenge = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(laenge) if laenge else None
            kopf = {k: v for k, v in self.headers.items() if k.lower() not in WEG}
            kopf.update({"X-Ingress-Path": praefix, "X-Remote-User-Id": "a1b2c3", "X-Remote-User-Name": "testadmin",
                         "X-Remote-User-Display-Name": "Test Admin", "X-Forwarded-For": self.client_address[0],
                         "X-Forwarded-Host": self.headers.get("Host", ""), "X-Forwarded-Proto": "http",
                         "X-Hass-Source": "core.ingress"})
            c = http.client.HTTPConnection(z.hostname, z.port or 80, timeout=30)
            try:
                c.request(self.command, rest, body=body, headers=kopf)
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
                    stueck = r.read1(65536)
                    if not stueck:
                        break
                    self.wfile.write(stueck)
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                c.close()

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _weiter

    srv = ThreadingHTTPServer(("0.0.0.0", port), Proxy)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=80)
    p.add_argument("--pfad", default="/core/websocket")
    p.add_argument("--token", required=True)
    p.add_argument("--zeitzone", default="Europe/Berlin")
    p.add_argument("--sprache", default="de")
    p.add_argument("--ingress", type=int, default=0)
    p.add_argument("--ziel", default="")
    a = p.parse_args()
    h = HaAttrappe(a.token, a.pfad, a.port, "0.0.0.0", a.zeitzone, a.sprache).start()
    if a.ingress:
        ingress_starten(a.ingress, a.ziel)
    h.entitaeten = [{"entity_id": "sensor.aussen", "area_id": "garten", "device_id": None}]
    h.setze("sensor.aussen", "7.5", {"friendly_name": "Außentemperatur", "unit_of_measurement": "°C",
                                     "device_class": "temperature", "state_class": "measurement"})
    h.setze("sensor.strom_gesamt", "1000.0", {"friendly_name": "Strom gesamt", "unit_of_measurement": "kWh",
                                              "device_class": "energy", "state_class": "total_increasing"})
    h.setze("switch.pumpe", "off", {"friendly_name": "Pumpe"})
    print(f"Attrappe bereit auf Port {h.port}", flush=True)
    # Wert alle 2 s ändern (für die Aufzeichnung im Add-on-Test)
    n = 0
    while True:
        time.sleep(2)
        n += 1
        h.setze("sensor.aussen", f"{7.5 + n * 0.1:.1f}", h.zustaende["sensor.aussen"]["attributes"])
        h.setze("sensor.strom_gesamt", f"{1000 + n * 0.5:.1f}", h.zustaende["sensor.strom_gesamt"]["attributes"])


if __name__ == "__main__":
    main()
