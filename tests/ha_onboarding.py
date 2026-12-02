"""Frisches Home Assistant im Testcontainer einrichten und ein langlebiges Zugangstoken anlegen (ohne Browser).

Ablauf: warten, bis HA antwortet (höchstens 240 s) -> Onboarding-Schritt "Benutzer" per API (liefert einen
Autorisierungscode) -> /auth/token (Zugangstoken, 30 min) -> WebSocket auth/long_lived_access_token (10 Jahre).
Das Token landet in <datei> (Modus 600), nie auf der Konsole. Ist HA schon eingerichtet und das Token in <datei> gilt
noch, ändert sich nichts. Aufruf: python tests/ha_onboarding.py <url> <datei>
"""
import json
import os
import secrets
import sys
import time

import httpx
from websockets.sync.client import connect


def token_gilt(url: str, token: str) -> bool:
    try:
        with connect(url.replace("http", "ws", 1) + "/api/websocket", open_timeout=10) as ws:
            ws.recv(timeout=10)
            ws.send(json.dumps({"type": "auth", "access_token": token}))
            return json.loads(ws.recv(timeout=10)).get("type") == "auth_ok"
    except Exception:  # noqa: BLE001
        return False


def main(url: str, datei: str) -> int:
    url = url.rstrip("/")
    ende = time.time() + 240
    schritte = None
    while time.time() < ende:
        try:
            r = httpx.get(url + "/api/onboarding", timeout=5)
            if r.status_code == 200:
                schritte = {s["step"]: s["done"] for s in r.json()}
                break
            # Onboarding abgeschlossen und HA neu gestartet: der Endpunkt wird nicht mehr geladen (404). Während des
            # Starts antwortet HA ebenfalls mit 404; darum nur mit gültigem Token als eingerichtet werten.
            if r.status_code == 404 and os.path.exists(datei) and token_gilt(url, open(datei).read().strip()):
                schritte = {"user": True}
                break
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(2)
    if schritte is None:
        print("Home Assistant antwortet nicht")
        return 1
    if schritte.get("user"):
        if os.path.exists(datei) and token_gilt(url, open(datei).read().strip()):
            print("schon eingerichtet, Token gilt")
            return 0
        print("Home Assistant ist eingerichtet, aber das Token fehlt: stack.sh ha-down, dann neu")
        return 1
    cid = url + "/"
    r = httpx.post(url + "/api/onboarding/users", json={"client_id": cid, "name": "METR Test", "username": "metrtest",
                                                         "password": secrets.token_urlsafe(18), "language": "de"}, timeout=30)
    r.raise_for_status()
    code = r.json()["auth_code"]
    r = httpx.post(url + "/auth/token", data={"grant_type": "authorization_code", "code": code, "client_id": cid}, timeout=30)
    r.raise_for_status()
    zugang = r.json()["access_token"]
    with connect(url.replace("http", "ws", 1) + "/api/websocket", open_timeout=10) as ws:
        ws.recv(timeout=10)
        ws.send(json.dumps({"type": "auth", "access_token": zugang}))
        if json.loads(ws.recv(timeout=10)).get("type") != "auth_ok":
            print("Anmeldung mit dem Zugangstoken abgelehnt")
            return 1
        ws.send(json.dumps({"id": 1, "type": "auth/long_lived_access_token", "client_name": "metr-test", "lifespan": 3650}))
        m = json.loads(ws.recv(timeout=10))
        if not m.get("success"):
            print("langlebiges Token nicht angelegt")
            return 1
        token = m["result"]
    fd = os.open(datei, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    # restliche Onboarding-Schritte abschließen (sonst zeigt HA im Browser wieder den Assistenten)
    h = {"Authorization": f"Bearer {zugang}"}
    for pfad, body in (("core_config", {}), ("analytics", {}), ("integration", {"client_id": cid, "redirect_uri": cid})):
        try:
            httpx.post(f"{url}/api/onboarding/{pfad}", json=body, headers=h, timeout=15)
        except httpx.HTTPError:
            pass
    print("eingerichtet, langlebiges Token angelegt")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
