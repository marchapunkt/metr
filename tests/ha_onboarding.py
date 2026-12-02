"""Set up a fresh Home Assistant in the test container and create a long-lived access token (no browser).

Flow: wait until HA answers (240 s at most) -> onboarding step "user" via API (returns an
authorization code) -> /auth/token (access token, 30 min) -> WebSocket auth/long_lived_access_token (10 years).
The token goes to <datei> (mode 600), never to the console. If HA is already set up and the token in <datei> is
still valid, nothing changes. Usage: python tests/ha_onboarding.py <url> <datei>
"""
import json
import os
import secrets
import sys
import time

import httpx
from websockets.sync.client import connect


def token_valid(url: str, token: str) -> bool:
    try:
        with connect(url.replace("http", "ws", 1) + "/api/websocket", open_timeout=10) as ws:
            ws.recv(timeout=10)
            ws.send(json.dumps({"type": "auth", "access_token": token}))
            return json.loads(ws.recv(timeout=10)).get("type") == "auth_ok"
    except Exception:  # noqa: BLE001
        return False


def main(url: str, file: str) -> int:
    url = url.rstrip("/")
    end_at = time.time() + 240
    steps = None
    while time.time() < end_at:
        try:
            r = httpx.get(url + "/api/onboarding", timeout=5)
            if r.status_code == 200:
                steps = {s["step"]: s["done"] for s in r.json()}
                break
            # Onboarding finished and HA restarted: the endpoint is no longer loaded (404). During
            # startup HA also answers 404; so count it as set up only with a valid token.
            if r.status_code == 404 and os.path.exists(file) and token_valid(url, open(file).read().strip()):
                steps = {"user": True}
                break
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(2)
    if steps is None:
        print("Home Assistant does not answer")
        return 1
    if steps.get("user"):
        if os.path.exists(file) and token_valid(url, open(file).read().strip()):
            print("already set up, token valid")
            return 0
        print("Home Assistant is set up, but the token is missing: stack.sh ha-down, then start again")
        return 1
    cid = url + "/"
    r = httpx.post(url + "/api/onboarding/users", json={"client_id": cid, "name": "METR Test", "username": "metrtest",
                                                         "password": secrets.token_urlsafe(18), "language": "de"}, timeout=30)
    r.raise_for_status()
    code = r.json()["auth_code"]
    r = httpx.post(url + "/auth/token", data={"grant_type": "authorization_code", "code": code, "client_id": cid}, timeout=30)
    r.raise_for_status()
    access = r.json()["access_token"]
    with connect(url.replace("http", "ws", 1) + "/api/websocket", open_timeout=10) as ws:
        ws.recv(timeout=10)
        ws.send(json.dumps({"type": "auth", "access_token": access}))
        if json.loads(ws.recv(timeout=10)).get("type") != "auth_ok":
            print("Login with the access token rejected")
            return 1
        ws.send(json.dumps({"id": 1, "type": "auth/long_lived_access_token", "client_name": "metr-test", "lifespan": 3650}))
        m = json.loads(ws.recv(timeout=10))
        if not m.get("success"):
            print("long-lived token not created")
            return 1
        token = m["result"]
    fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    # finish the remaining onboarding steps (otherwise HA shows the wizard again in the browser)
    h = {"Authorization": f"Bearer {access}"}
    for path, body in (("core_config", {}), ("analytics", {}), ("integration", {"client_id": cid, "redirect_uri": cid})):
        try:
            httpx.post(f"{url}/api/onboarding/{path}", json=body, headers=h, timeout=15)
        except httpx.HTTPError:
            pass
    print("set up, long-lived token created")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
