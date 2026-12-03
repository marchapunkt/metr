"""Updater: updates exactly this Compose project at the press of a button in the UI.

Security model (short version; details in README.md, section "Update"):
- The service has the Docker socket and is therefore as powerful as root on the host. So it can do only one thing:
  run the three fixed steps below. There is no free command, no parameter from the request, no image,
  no service name and no version from outside.
- It has no port on the host; it is reachable only in the internal Compose network, and only with the shared
  key METR_UPDATER_TOKEN (from .env, 256 bit, constant-time comparison). The app knows the key, the browser never does.
- The install directory (docker-compose.yml, .env) is mounted read-only at /install: the updater changes
  no configuration. Relative paths in docker-compose.yml (e.g. METR_BACKUP_VOLUME=./backups) are resolved by Compose against the
  path on the host: METR_INSTALL_DIR if it is an absolute Unix path (Linux, macOS); otherwise /install (Windows:
  there are no relative paths by default; the backup lives in a named volume). Which version is installed is decided solely by the image tag in .env (default: latest).
- Flow: 1) database backup (pg_dump in the service backup, the last 3 are kept), 2) docker compose pull
  for app, collector, backup, 3) docker compose up -d for the same services. The updater does not update itself.

Calls: GET /state (state and last lines), POST /update (starts in the background; 409 if already running).
"""
import hmac
import json
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SERVICES = ("app", "collector", "backup")          # fixed; never from the request
_p = os.environ.get("METR_COMPOSE_PROJECT", "")
PROJECT = _p if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", _p) else ""
MOUNT = os.environ.get("METR_INSTALL_MOUNT", "/install")   # where docker-compose.yml and .env are mounted (read-only)
_host = os.environ.get("METR_INSTALL_DIR", "").strip()
DIRECTORY = _host if re.fullmatch(r"/[^\0\n]*", _host) else MOUNT   # project directory as the Docker host sees it
TOKEN = os.environ.get("METR_UPDATER_TOKEN", "")
TIME_LIMIT = {"backup": 1800, "pull": 1800, "up": 600}

_lock = threading.Lock()
_state = {"running": False, "step": "", "result": "", "start": None, "end": None, "table_rows": []}


def _compose(*args: str) -> list[str]:
    return ["docker", "compose", "-p", PROJECT, "--project-directory", DIRECTORY,
            "-f", os.path.join(MOUNT, "docker-compose.yml"), "--env-file", os.path.join(MOUNT, ".env"), *args]


STEPS = (
    ("backup", _compose("exec", "-T", "backup", "python", "-m", "app.backup", "now", "pre-update")),
    ("pull", _compose("pull", *SERVICES)),
    ("up", _compose("up", "-d", "--no-deps", *SERVICES)),
) if PROJECT else ()


def _row(text: str) -> None:
    text = re.sub(r"(?i)(password|password|token)=\S+", r"\1=***", text)[:300]
    _state["table_rows"] = (_state["table_rows"] + [time.strftime("%H:%M:%S ") + text])[-40:]


def _run() -> None:
    try:
        for name, command in STEPS:
            _state["step"] = name
            _row(f"Step {name}")
            try:
                r = subprocess.run(command, capture_output=True, text=True, timeout=TIME_LIMIT[name])
            except subprocess.TimeoutExpired:
                _state["result"] = f"Timeout in step {name}"
                return
            for z in (r.stdout + r.stderr).splitlines()[-8:]:
                if "Skipped - Image is already being pulled" in z:
                    continue   # Compose pulls the one image of app, collector and backup once; the line only reads like a skipped backup
                _row(z)
            if r.returncode != 0:
                _state["result"] = f"Error in step {name} (code {r.returncode})"
                return
        _state["result"] = "ok"
    finally:
        _state["running"] = False
        _state["end"] = time.time()
        _lock.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "updater"
    sys_version = ""

    def _json(self, code: int, d: dict) -> None:
        b = json.dumps(d).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        return bool(TOKEN) and len(TOKEN) >= 32 and hmac.compare_digest(header.encode(), f"Bearer {TOKEN}".encode())

    def do_GET(self):
        if not self._authorized():
            return self._json(401, {"error": "not authorized"})
        if self.path != "/state":
            return self._json(404, {"error": "unknown"})
        return self._json(200, {**_state, "configured": bool(STEPS)})

    def do_POST(self):
        if not self._authorized():
            return self._json(401, {"error": "not authorized"})
        if self.path != "/update":
            return self._json(404, {"error": "unknown"})
        if not STEPS:
            return self._json(409, {"error": "PROJECT or METR_INSTALL_DIR missing"})
        if not _lock.acquire(blocking=False):
            return self._json(409, {"error": "Update already running"})
        _state.update(running=True, step="", result="", start=time.time(), end=None, table_rows=[])
        threading.Thread(target=_run, daemon=True).start()
        return self._json(202, {"started": True})

    def log_message(self, fmt, *args):   # no header lines (token) in the log
        print(f"{self.address_string()} {self.command} {self.path.split('?')[0]}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("METR_UPDATER_PORT", "8097"))), Handler).serve_forever()
