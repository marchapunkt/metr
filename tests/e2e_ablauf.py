"""Ablauf des Ende-zu-Ende-Tests gegen eine frisch installierte Instanz (nur Standardbibliothek).
Aufruf aus tests/e2e_frischinstallation.sh. Teil 1: Login, Wechselzwang, Broker, Aufzeichnung, HTTP-Eingang, MCP,
Sicherung. Teil 2: Update per Knopf auf die neue Version, Daten bleiben."""
import argparse
import http.cookiejar
import json
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

PW = "e2e-passwort-lang-1"
a = argparse.ArgumentParser()
for n in ("url", "eingang", "version", "broker", "mqtt-container", "docker", "ziel", "projekt"):
    a.add_argument("--" + n, required=True)
a.add_argument("--teil", type=int, required=True)
A = a.parse_args()
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
fehler = 0


def ok(name, bed, info=""):
    global fehler
    print(("  bestanden: " if bed else "  FEHLGESCHLAGEN: ") + name + ("" if bed else f" {info}"), flush=True)
    fehler += 0 if bed else 1


def anfrage(methode, pfad, body=None, basis=None, kopf=None):
    daten = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request((basis or A.url) + pfad, data=daten, method=methode,
                                 headers={"Content-Type": "application/json", **(kopf or {})})
    try:
        with op.open(req, timeout=15) as r:
            roh = r.read()
            return r.status, (json.loads(roh) if roh and r.headers.get_content_type() == "application/json" else roh.decode())
    except urllib.error.HTTPError as e:
        roh = e.read()
        try:
            return e.code, json.loads(roh)
        except ValueError:
            return e.code, roh.decode()


def warte(fn, sek, text):
    ende = time.time() + sek
    while time.time() < ende:
        try:
            v = fn()
            if v:
                return v
        except (OSError, KeyError, ValueError, TypeError):
            pass
        time.sleep(1)
    ok(text, False, "Zeitüberschreitung")
    sys.exit(1)


def senden(topic, wert):
    subprocess.run(A.docker.split() + ["exec", A.mqtt_container, "mosquitto_pub", "-t", topic, "-m", str(wert)], check=True, timeout=30)


def compose(*args):
    return subprocess.run(A.docker.split() + ["compose", "-p", A.projekt, *args], cwd=A.ziel, capture_output=True, text=True, timeout=300)


if A.teil == 1:
    ok("ohne Anmeldung: /api gesperrt", anfrage("GET", "/api/reihen")[0] == 401)
    ok("falsches Passwort abgewiesen", anfrage("POST", "/api/anmeldung", {"name": "admin", "passwort": "nein"})[0] == 401)
    c, d = anfrage("POST", "/api/anmeldung", {"name": "admin", "passwort": "admin"})
    ok("admin/admin meldet an, Wechsel verlangt", c == 200 and d["muss_wechseln"] is True, d)
    ok("vor dem Wechsel: 403", anfrage("GET", "/api/reihen")[0] == 403)
    c, d = anfrage("POST", "/api/anmeldung/passwort", {"alt": "admin", "neu": PW})
    ok("Passwort gewechselt", c == 200 and d["muss_wechseln"] is False, d)
    c, info = anfrage("GET", "/api/info")
    ok(f"Version {A.version}, Zeitzone, Login an", c == 200 and info["version"] == A.version and info["login"] and info["zeitzone"] == "Europe/Berlin", info)
    ok("Updater eingerichtet (Knopf)", info["update_knopf"] is True, info)
    c, b = anfrage("POST", "/api/broker", {"name": "Test-Broker", "host": A.broker, "port": 1883})
    ok("Broker eingetragen", c == 201, b)
    warte(lambda: anfrage("GET", f"/api/broker/{b['id']}")[1]["status"] == "verbunden", 60, "Broker verbunden")
    ok("Broker verbunden", True)

    def im_baum():
        senden("e2e/heizung/vorlauf", 40)
        return any(t["topic"] == "e2e/heizung/vorlauf" for t in anfrage("GET", f"/api/broker/{b['id']}/baum")[1]["topics"])
    warte(im_baum, 60, "Topic im Baum")
    ok("Topic erscheint im Baum", True)
    c, aw = anfrage("POST", "/api/auswahl", {"broker_id": b["id"], "muster": "e2e/heizung/vorlauf"})
    ok("Topic zur Aufzeichnung gewählt", c == 201 and aw["reihe_id"], aw)
    rid = aw["reihe_id"]

    def werte():
        senden("e2e/heizung/vorlauf", 41.5)
        return len(anfrage("GET", f"/api/reihen/{rid}/werte")[1]) >= 1
    warte(werte, 60, "Werte aufgezeichnet")
    ok("Werte aufgezeichnet", True)
    # HTTP-Eingang am eigenen Port (Absender über den Docker-Proxy: Netz der Docker-Gateways erlauben)
    c, q = anfrage("POST", "/api/eingang/quellen", {"name": "Gerät", "erlaubte_ips": ["172.16.0.0/12", "127.0.0.1"], "direkt": True})
    ok("HTTP-Quelle angelegt, Beispiel nutzt den Eingangs-Port", c == 201 and f":{A.eingang.rsplit(':', 1)[1]}/eingang/" in q["beispiel"]["url"], q.get("beispiel"))
    c, t = anfrage("GET", f"/eingang/{q['schluessel']}/e2e/aussen?wert=3,5", basis=A.eingang)
    ok("Wert über den Eingangs-Port angenommen", c == 200 and "aufgezeichnet" in t, (c, t))
    ok("Oberfläche/API am Eingangs-Port gesperrt", anfrage("GET", "/api/info", basis=A.eingang)[0] == 404)
    # MCP: aus, dann mit Schlüssel
    mcp = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    acc = {"Accept": "application/json, text/event-stream"}
    ok("MCP ohne Schlüssel gesperrt", anfrage("POST", "/mcp", mcp, kopf=acc)[0] == 401)
    c, m = anfrage("PUT", "/api/mcp", {"an": True})
    c2, tl = anfrage("POST", "/mcp", mcp, kopf={**acc, "Authorization": f"Bearer {m.get('token', '')}"})
    ok("MCP mit Schlüssel: Werkzeugliste", c == 200 and c2 == 200 and len(tl["result"]["tools"]) >= 11, (c, c2))
    # Sicherung von Hand; Datei liegt im Ordner sicherung/
    r = compose("exec", "-T", "sicherung", "python", "-m", "app.sicherung", "jetzt", "hand")
    dateien = list(pathlib.Path(A.ziel, "sicherung").glob("hand-*.dump"))
    ok("Sicherung angelegt (pg_dump im Container)", r.returncode == 0 and dateien and dateien[0].stat().st_size > 1000, r.stderr[-300:])
    c, u = anfrage("GET", "/api/update")
    ok("Update-Stand abrufbar", c == 200 and u["aktuell"] == A.version and u["knopf"] is True, u)
else:
    c, d = anfrage("POST", "/api/anmeldung", {"name": "admin", "passwort": PW})
    ok("Anmeldung mit eigenem Passwort", c == 200 and d["muss_wechseln"] is False, d)
    reihen_vorher = anfrage("GET", "/api/reihen")[1]
    c, d = anfrage("POST", "/api/update")
    ok("Update per Knopf gestartet", c == 202, d)
    ok("zweiter Klick abgewiesen (läuft schon)", anfrage("POST", "/api/update")[0] in (409, 503, 502))

    def fertig():
        c, l = anfrage("GET", "/api/update/lauf")
        if c == 200 and not l["laeuft"] and l["ergebnis"]:
            return l
    lauf = warte(fertig, 900, "Update abgeschlossen")
    ok("Updater meldet ok", lauf["ergebnis"] == "ok", lauf)
    print("   " + "\n   ".join(lauf["zeilen"][-12:]))
    info = warte(lambda: (lambda r: r[1] if r[0] == 200 and r[1]["version"] == A.version else None)(anfrage("GET", "/api/info")), 180,
                 "neue Version läuft")
    ok(f"App meldet nach dem Update {A.version}", info["version"] == A.version, info)
    ok("Sitzung gilt weiter, Reihen unverändert", [r["id"] for r in anfrage("GET", "/api/reihen")[1]] == [r["id"] for r in reihen_vorher])
    ok("Sicherung vor dem Update angelegt", len(list(pathlib.Path(A.ziel, "sicherung").glob("vor-update-*.dump"))) == 1)
    rid = reihen_vorher[0]["id"]
    vorher = len(anfrage("GET", f"/api/reihen/{rid}/werte")[1])
    def neu():
        senden("e2e/heizung/vorlauf", 42)
        return len(anfrage("GET", f"/api/reihen/{rid}/werte")[1]) > vorher
    warte(neu, 90, "Aufzeichnung nach dem Update")
    ok("Aufzeichnung läuft nach dem Update weiter", True)
    ps = compose("ps", "--format", "{{.Service}} {{.State}}").stdout
    ok("alle Dienste laufen (db, collector, app, sicherung, updater)", all(f"{s} running" in ps for s in ("db", "collector", "app", "sicherung", "updater")), ps)

print(f"\n{'BESTANDEN' if not fehler else 'FEHLGESCHLAGEN'}: Teil {A.teil}, {fehler} Fehler")
sys.exit(1 if fehler else 0)
