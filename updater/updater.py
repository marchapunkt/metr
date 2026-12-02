"""Updater: aktualisiert genau dieses Compose-Projekt auf Knopfdruck aus der Oberfläche.

Sicherheitsmodell (Kurzfassung, ausführlich in README.md, Abschnitt „Update“):
- Der Dienst hat den Docker-Socket und ist damit so mächtig wie root auf dem Rechner. Darum kann er nur eines:
  die drei festen Schritte unten ausführen. Es gibt keinen freien Befehl, keine Parameter aus der Anfrage, kein Image,
  keinen Dienstnamen und keine Version von außen.
- Er hat keinen Port am Rechner; erreichbar ist er nur im internen Compose-Netz, und nur mit dem gemeinsamen
  Schlüssel METR_UPDATER_TOKEN (aus .env, 256 Bit, Vergleich in konstanter Zeit). Die App kennt den Schlüssel, der Browser nie.
- Das Installationsverzeichnis (docker-compose.yml, .env) ist nur lesend unter /install eingebunden: der Updater ändert
  keine Konfiguration. Relative Pfade in docker-compose.yml (z. B. METR_BACKUP_VOLUME=./backups) löst Compose gegen den
  Pfad am Rechner auf: METR_INSTALL_DIR, wenn es ein absoluter Unix-Pfad ist (Linux, macOS); sonst /install (Windows:
  dort gibt es im Standard keine relativen Pfade, die Sicherung liegt in einem benannten Volume). Welche Version kommt, bestimmt allein das Image-Tag in .env (Standard: latest).
- Ablauf: 1) Sicherung der Datenbank (pg_dump im Dienst sicherung, die letzten 3 bleiben), 2) docker compose pull
  für app, collector, sicherung, 3) docker compose up -d für dieselben Dienste. Der Updater erneuert sich nicht selbst.

Aufrufe: GET /stand (Zustand und letzte Zeilen), POST /aktualisieren (startet im Hintergrund; 409, wenn schon läuft).
"""
import hmac
import json
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIENSTE = ("app", "collector", "sicherung")          # fest; nie aus der Anfrage
_p = os.environ.get("METR_COMPOSE_PROJECT", "")
PROJEKT = _p if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", _p) else ""
MOUNT = os.environ.get("METR_INSTALL_MOUNT", "/install")   # where docker-compose.yml and .env are mounted (read-only)
_host = os.environ.get("METR_INSTALL_DIR", "").strip()
VERZEICHNIS = _host if re.fullmatch(r"/[^\0\n]*", _host) else MOUNT   # project directory as the Docker host sees it
TOKEN = os.environ.get("METR_UPDATER_TOKEN", "")
ZEITLIMIT = {"sicherung": 1800, "pull": 1800, "up": 600}

_lock = threading.Lock()
_stand = {"laeuft": False, "schritt": "", "ergebnis": "", "beginn": None, "ende": None, "zeilen": []}


def _compose(*args: str) -> list[str]:
    return ["docker", "compose", "-p", PROJEKT, "--project-directory", VERZEICHNIS,
            "-f", os.path.join(MOUNT, "docker-compose.yml"), "--env-file", os.path.join(MOUNT, ".env"), *args]


SCHRITTE = (
    ("sicherung", _compose("exec", "-T", "sicherung", "python", "-m", "app.sicherung", "jetzt", "vor-update")),
    ("pull", _compose("pull", *DIENSTE)),
    ("up", _compose("up", "-d", "--no-deps", *DIENSTE)),
) if PROJEKT else ()


def _zeile(text: str) -> None:
    text = re.sub(r"(?i)(password|passwort|token)=\S+", r"\1=***", text)[:300]
    _stand["zeilen"] = (_stand["zeilen"] + [time.strftime("%H:%M:%S ") + text])[-40:]


def _lauf() -> None:
    try:
        for name, befehl in SCHRITTE:
            _stand["schritt"] = name
            _zeile(f"Schritt {name}")
            try:
                r = subprocess.run(befehl, capture_output=True, text=True, timeout=ZEITLIMIT[name])
            except subprocess.TimeoutExpired:
                _stand["ergebnis"] = f"Zeitüberschreitung in Schritt {name}"
                return
            for z in (r.stdout + r.stderr).splitlines()[-8:]:
                _zeile(z)
            if r.returncode != 0:
                _stand["ergebnis"] = f"Fehler in Schritt {name} (Code {r.returncode})"
                return
        _stand["ergebnis"] = "ok"
    finally:
        _stand["laeuft"] = False
        _stand["ende"] = time.time()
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

    def _berechtigt(self) -> bool:
        kopf = self.headers.get("Authorization", "")
        return bool(TOKEN) and len(TOKEN) >= 32 and hmac.compare_digest(kopf.encode(), f"Bearer {TOKEN}".encode())

    def do_GET(self):
        if not self._berechtigt():
            return self._json(401, {"fehler": "nicht berechtigt"})
        if self.path != "/stand":
            return self._json(404, {"fehler": "unbekannt"})
        return self._json(200, {**_stand, "eingerichtet": bool(SCHRITTE)})

    def do_POST(self):
        if not self._berechtigt():
            return self._json(401, {"fehler": "nicht berechtigt"})
        if self.path != "/aktualisieren":
            return self._json(404, {"fehler": "unbekannt"})
        if not SCHRITTE:
            return self._json(409, {"fehler": "PROJEKT oder METR_INSTALL_DIR fehlt"})
        if not _lock.acquire(blocking=False):
            return self._json(409, {"fehler": "Update läuft schon"})
        _stand.update(laeuft=True, schritt="", ergebnis="", beginn=time.time(), ende=None, zeilen=[])
        threading.Thread(target=_lauf, daemon=True).start()
        return self._json(202, {"gestartet": True})

    def log_message(self, fmt, *args):   # keine Kopfzeilen (Token) im Log
        print(f"{self.address_string()} {self.command} {self.path.split('?')[0]}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("METR_UPDATER_PORT", "8097"))), Handler).serve_forever()
