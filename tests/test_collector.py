import json
import pathlib
import re
import subprocess
import sys
import time

import psycopg
import pytest

from app.collector import wert as w
from conftest import (DB_URL, MQTT_HOST, MQTT_PORT, PROJEKT, baum_hat, bereit, broker_anlegen, db_bereit,
                      reihenwerte, sql, stack, verbunden, warte)

POLL_WARTE = 1.6   # zwei Abgleich-Takte (0,5 s) plus Reserve


# ---------- Werttypen und Muster (ohne Stack) ----------
def test_werttypen_text_verworfen():
    assert w.skalar("21.5") == ("zahl", 21.5)
    assert w.skalar("21,5") == ("zahl", 21.5)
    assert w.skalar("ON") == ("zustand", 1.0)
    assert w.skalar("off") == ("zustand", 0.0)
    assert w.skalar("hallo") is None          # reiner Text wird verworfen
    assert w.skalar("nan") is None
    assert w.skalar("5", "zustand") is None
    assert w.auswerten('{"a":{"b":3.5},"s":"text","z":true}', "a.b") == ("zahl", 3.5)
    assert w.auswerten('{"a":{"b":3.5},"s":"text","z":true}', "z") == ("zustand", 1.0)
    assert w.auswerten('{"s":"text"}', "s") is None
    assert w.auswerten('{"l":[1,2]}', "l.1") == ("zahl", 2.0)


def test_muster():
    assert w.passt("haus/+/temp", "haus/kueche/temp")
    assert not w.passt("haus/+/temp", "haus/kueche/x/temp")
    assert w.passt("haus/#", "haus/a/b/c")
    assert w.passt("haus/#", "haus")
    assert not w.passt("#", "$SYS/broker/uptime")
    assert not w.passt("haus/+", "haus")


# ---------- Entdecken ohne Speichern ----------
def test_entdecken_ohne_speichern(api, collector, pub):
    b = broker_anlegen(api)
    verbunden(api, b["id"])
    bereit(api, b["id"], pub)
    pub("entdeckt/a", "12.5")
    pub("entdeckt/json", '{"x":1,"y":{"z":true}}')
    baum_hat(api, b["id"], "entdeckt/a")
    baum_hat(api, b["id"], "entdeckt/json")
    t = {e["topic"]: e for e in api.get(f"/api/broker/{b['id']}/baum").json()["topics"]}
    assert t["entdeckt/a"]["wert"] == "12.5" and t["entdeckt/a"]["zeit"][-6] in "+-"   # Berliner Versatz
    assert t["entdeckt/json"]["felder"] == {"x": "1", "y.z": "True"}
    time.sleep(POLL_WARTE)
    assert sql("SELECT count(*) FROM messwert")[0][0] == 0
    assert sql("SELECT count(*) FROM reihe")[0][0] == 0


# ---------- Auswahl einzeln, Muster, JSON-Feld, Zustand, Text ----------
def test_auswahl_muster_json_zustand_text(api, collector, pub):
    b = broker_anlegen(api)
    bid = b["id"]
    verbunden(api, bid)
    einzel = api.post("/api/auswahl", json={"broker_id": bid, "muster": "ems/boiler", "feld": "dhw.temp"}).json()
    assert einzel["reihe_id"]                      # einzelnes Topic: Reihe sofort
    muster = api.post("/api/auswahl", json={"broker_id": bid, "muster": "haus/+/temp"}).json()
    assert muster["reihe_id"] is None
    zust = api.post("/api/auswahl", json={"broker_id": bid, "muster": "sw/1"}).json()
    api.post("/api/auswahl", json={"broker_id": bid, "muster": "txt/#"})
    assert api.post("/api/auswahl", json={"broker_id": bid, "muster": "a/#/b"}).status_code == 422
    time.sleep(POLL_WARTE)
    bereit(api, bid, pub)
    time.sleep(POLL_WARTE)
    pub("ems/boiler", '{"dhw":{"temp":52.5},"x":"text"}')
    pub("haus/k/temp", "20.5")
    pub("haus/b/temp", "21")
    pub("haus/k/hum", "55")                         # nicht gewählt
    pub("sw/1", "ON")
    pub("txt/eins", "hallo welt")                   # Text: verworfen
    warte(lambda: sql("SELECT count(*) FROM messwert")[0][0] >= 4, 15, text="vier Werte")
    time.sleep(1)
    reihen = {(r["topic"], r["feld"]): r for r in api.get("/api/reihen").json()}
    assert set(reihen) == {("ems/boiler", "dhw.temp"), ("haus/k/temp", ""), ("haus/b/temp", ""), ("sw/1", "")}
    assert reihenwerte(reihen[("ems/boiler", "dhw.temp")]["id"]) == [(52.5, None)]
    assert reihenwerte(reihen[("sw/1", "")]["id"]) == [(1.0, None)]
    assert reihen[("sw/1", "")]["typ"] == "zustand" and reihen[("haus/k/temp", "")]["typ"] == "zahl"
    assert sql("SELECT count(*) FROM messwert")[0][0] == 4     # haus/k/hum und Text nicht gespeichert
    # Auswahl löschen beendet die Aufzeichnung, Werte bleiben
    assert api.delete(f"/api/auswahl/{zust['id']}").status_code == 204
    time.sleep(POLL_WARTE)
    pub("sw/1", "OFF")
    time.sleep(1)
    assert len(reihenwerte(reihen[("sw/1", "")]["id"])) == 1


# ---------- Zähler-Delta mit Rücksprung ----------
def test_zaehler_delta(api, collector, pub):
    b = broker_anlegen(api)
    bid = b["id"]
    verbunden(api, bid)
    a = api.post("/api/auswahl", json={"broker_id": bid, "muster": "zaehler/strom", "art": "zaehler"}).json()
    time.sleep(POLL_WARTE)
    bereit(api, bid, pub)
    time.sleep(POLL_WARTE)
    # Rücksprung 22 -> 3 wird zurückgehalten, bis 8 ihn als Rücksetzung bestätigt (dann Delta = neuer Wert)
    for v, n in [(10, 1), (15, 2), (22, 3), (3, 3), (8, 5)]:
        pub("zaehler/strom", str(v))
        warte(lambda: len(reihenwerte(a["reihe_id"])) == n, 10, text=f"Wert {v}")
    assert reihenwerte(a["reihe_id"]) == [(10, None), (15, 5), (22, 7), (3, 3), (8, 5)]
    assert sql("SELECT sum(delta) FROM messwert WHERE reihe_id=%s", (a["reihe_id"],))[0][0] == 20


def test_zaehler_plausibilitaet_regeln():
    """Ausreißer, Tageszähler um Mitternacht, Pegelversatz, größter erlaubter Sprung (ohne Stack)."""
    def folge(werte, max_sprung=None):
        z, raus, verw = {"vor": None, "verdacht": None}, [], 0
        for i, v in enumerate(werte):
            r, n = w.zaehler_schritt(z, i, float(v), max_sprung)
            raus += r
            verw += n
        return [(t, x, d) for t, x, d in raus], verw
    # kurzer Einbruch mit Rückkehr: verworfen, kein Scheinverbrauch
    assert folge([1000, 0, 1000]) == ([(0, 1000, None), (2, 1000, 0)], 1)
    # Tageszähler (PV yieldday): Mitternacht 5.2 -> 0, bleibt klein: echte Rücksetzung
    raus, verw = folge([5.0, 5.2, 0, 0, 0.3])
    assert [d for _, _, d in raus] == [None, pytest.approx(0.2), 0, 0, pytest.approx(0.3)] and verw == 0
    # Pegelversatz nach unten (1000 -> 900, bleibt dort): kein Verbrauch von 900
    assert folge([1000, 900, 901])[0] == [(0, 1000, None), (1, 900, 0.0), (2, 901, 1.0)]
    # größter erlaubter Sprung: einzelne Spitze verworfen, dauerhafter Sprung angenommen
    assert folge([1000, 99999, 1001], max_sprung=100) == ([(0, 1000, None), (2, 1001, 1)], 1)
    assert folge([1000, 5000, 5001], max_sprung=100)[0] == [(0, 1000, None), (1, 5000, 4000), (2, 5001, 1)]


def test_zaehler_ausreisser_kein_scheinverbrauch(api, collector, pub):
    """Folge 1000 -> 0 -> 1000 erzeugte vorher Verbrauch 1000; jetzt Ausreißer verworfen und gezählt."""
    bid = broker_anlegen(api)["id"]
    verbunden(api, bid)
    a = api.post("/api/auswahl", json={"broker_id": bid, "muster": "zaehler/gas", "art": "zaehler"}).json()
    time.sleep(POLL_WARTE)
    bereit(api, bid, pub)
    vorher = api.get("/api/status").json()["verworfen"]
    for v in ("1000", "0", "1000", "1002"):
        pub("zaehler/gas", v)
    warte(lambda: len(reihenwerte(a["reihe_id"])) == 3, 10, text="drei gespeicherte Werte")
    assert reihenwerte(a["reihe_id"]) == [(1000, None), (1000, 0), (1002, 2)]
    assert sql("SELECT sum(delta) FROM messwert WHERE reihe_id=%s", (a["reihe_id"],))[0][0] == 2
    assert api.get("/api/status").json()["verworfen"] == vorher + 1
    # größter erlaubter Sprung je Reihe über die API
    assert api.patch(f"/api/reihen/{a['reihe_id']}", json={"max_sprung": 50}).json()["max_sprung"] == 50
    time.sleep(POLL_WARTE)
    for v in ("90000", "1003"):
        pub("zaehler/gas", v)
    warte(lambda: len(reihenwerte(a["reihe_id"])) == 4, 10, text="Spitze verworfen")
    assert reihenwerte(a["reihe_id"])[-1] == (1003, 1)


# ---------- Broker anlegen / ändern / löschen ----------
def test_broker_crud(api, collector, pub):
    b = broker_anlegen(api, name="eins")
    bid = b["id"]
    assert api.get("/api/broker").json()[0]["name"] == "eins"
    assert api.patch(f"/api/broker/{bid}", json={"name": "zwei"}).json()["name"] == "zwei"
    assert api.post("/api/broker", json={"name": "x", "host": "böse host;", "port": 1}).status_code == 422
    assert api.post("/api/broker", json={"name": "x", "host": "h", "port": 70000}).status_code == 422
    verbunden(api, bid)
    a = api.post("/api/auswahl", json={"broker_id": bid, "muster": "k/1"}).json()
    sql("INSERT INTO messwert VALUES (%s, now(), 1, NULL)", (a["reihe_id"],), fetch=False)
    assert api.delete(f"/api/broker/{bid}").status_code == 204
    assert api.get(f"/api/broker/{bid}").status_code == 404
    assert sql("SELECT count(*) FROM reihe")[0][0] == 0 and sql("SELECT count(*) FROM messwert")[0][0] == 0
    assert api.get("/api/status").json()["datenbank"] == "ok"


# ---------- Passwort nie in API-Antworten und Logs ----------
def test_passwort_nicht_sichtbar(api, collector, pub, tmp_path):
    pw = "Geh3im-PW-xyz-4711"
    b = broker_anlegen(api, benutzer="leser", passwort=pw)
    bid = b["id"]
    assert b["passwort_gesetzt"] is True
    verbunden(api, bid)
    api.post("/api/auswahl", json={"broker_id": bid, "muster": "p/1"})
    texte = [api.get(p).text for p in ("/api/broker", f"/api/broker/{bid}", f"/api/broker/{bid}/baum", "/api/status",
                                       "/api/ereignisse", "/api/reihen", "/api/auswahl")]
    texte.append(api.patch(f"/api/broker/{bid}", json={"name": "neu"}).text)
    assert pw not in "".join(texte)
    roh = bytes(sql("SELECT passwort_enc FROM broker")[0][0])
    assert pw.encode() not in roh
    # Collector hat sich mit dem entschlüsselten Passwort verbunden und es nirgends geloggt
    collector.stop()
    assert pw not in pathlib.Path(collector.log).read_text(errors="replace")
    assert api.patch(f"/api/broker/{bid}", json={"passwort": ""}).json()["passwort_gesetzt"] is False


# ---------- Ziel-Änderung ohne neues Passwort verwirft das gespeicherte ----------
def test_zielwechsel_verwirft_passwort(api):
    b = broker_anlegen(api, benutzer="leser", passwort="Geh3im-PW-xyz-4711")
    bid = b["id"]
    r = api.patch(f"/api/broker/{bid}", json={"host": b["host"], "port": b["port"], "name": "gleich"}).json()
    assert r["passwort_gesetzt"] is True  # gleiche Werte: unverändert
    assert r.get("passwort_verworfen") is False
    r2 = api.patch(f"/api/broker/{bid}", json={"host": "fremd.example"}).json()
    assert r2["passwort_gesetzt"] is False
    assert r2["passwort_verworfen"] is True  # nicht stillschweigend, UI muss warnen können
    assert sql("SELECT passwort_enc FROM broker WHERE id=%s" % bid)[0][0] is None
    api.patch(f"/api/broker/{bid}", json={"passwort": "neu-PW-1"})
    assert api.patch(f"/api/broker/{bid}", json={"port": 2883}).json()["passwort_gesetzt"] is False
    api.patch(f"/api/broker/{bid}", json={"passwort": "neu-PW-2"})
    assert api.patch(f"/api/broker/{bid}", json={"host": "andere.example", "passwort": "neu-PW-3"}).json()["passwort_gesetzt"] is True


def test_patch_nur_host_meldet_verworfenes_passwort_ohne_es_zu_verraten(api):
    b = broker_anlegen(api, benutzer="leser", passwort="Geh3im-PW-nur-test-91")
    r = api.patch(f"/api/broker/{b['id']}", json={"host": "anderer.example"})
    assert r.status_code == 200
    assert r.json()["passwort_verworfen"] is True and r.json()["passwort_gesetzt"] is False
    assert "Geh3im-PW-nur-test-91" not in r.text
    r = api.patch(f"/api/broker/{b['id']}", json={"host": "dritter.example"})   # kein Passwort mehr: nichts zu verwerfen
    assert r.json()["passwort_verworfen"] is False


def test_patch_sperrt_die_zeile_waehrend_er_entscheidet(api):
    """Race-Schutz: Lesen und UPDATE laufen unter SELECT ... FOR UPDATE. Hält jemand die Zeilensperre, wartet der PATCH."""
    import threading
    import psycopg
    from conftest import DB_URL
    b = broker_anlegen(api, benutzer="leser", passwort="Geh3im-PW-sperre-77")
    bid = b["id"]
    ergebnis = {}
    with psycopg.connect(DB_URL) as fremd:
        fremd.execute("SELECT 1 FROM broker WHERE id=%s FOR UPDATE", (bid,))
        t = threading.Thread(target=lambda: ergebnis.update(r=api.patch(f"/api/broker/{bid}", json={"host": "sperre.example"})))
        t.start()
        t.join(1.5)
        assert t.is_alive(), "PATCH hat die Zeilensperre ignoriert"
        fremd.execute("UPDATE broker SET host='zwischendurch.example', port=2000 WHERE id=%s", (bid,))
        fremd.commit()
    t.join(10)
    assert not t.is_alive() and ergebnis["r"].status_code == 200
    # Der PATCH sah den Stand nach dem fremden Commit: neues Ziel, Passwort verworfen, genau einmal
    assert ergebnis["r"].json()["passwort_verworfen"] is True
    assert sql("SELECT host, passwort_enc FROM broker WHERE id=%s" % bid)[0] == ("sperre.example", None)


def test_patch_unbekannter_broker_gibt_404(api):
    assert api.patch("/api/broker/999999", json={"host": "x.example"}).status_code == 404
    assert api.patch("/api/broker/999999", json={"passwort": "x"}).status_code == 404


# ---------- Neustart behält alles (E) ----------
def test_neustart_behaelt_alles(api, collector, pub):
    b = broker_anlegen(api)
    bid = b["id"]
    verbunden(api, bid)
    a = api.post("/api/auswahl", json={"broker_id": bid, "muster": "neu/start"}).json()
    rid = a["reihe_id"]
    api.patch(f"/api/reihen/{rid}", json={"name": "Meine Reihe", "einheit": "kWh", "beschreibung": "Test", "raum": "Keller",
                                          "tags": ["a", "b"], "art": "zaehler"})
    sql("INSERT INTO dashboard (name, layout) VALUES ('d1','{\"x\":1}'),('d2','{}')", fetch=False)
    time.sleep(POLL_WARTE)
    bereit(api, bid, pub)
    time.sleep(POLL_WARTE)
    pub("neu/start", "5")
    warte(lambda: len(reihenwerte(rid)) == 1, 10, text="erster Wert")
    # Collector neu starten, dann Datenbank neu starten
    collector.stop()
    collector.start()
    stack("restart", "db")
    db_bereit()
    verbunden(api, bid, timeout=40)
    assert [r["name"] for r in api.get("/api/reihen").json()] == ["Meine Reihe"]
    r = api.get(f"/api/reihen/{rid}").json()
    assert (r["einheit"], r["raum"], r["tags"], r["art"]) == ("kWh", "Keller", ["a", "b"], "zaehler")
    assert sql("SELECT count(*) FROM dashboard")[0][0] == 2 and len(reihenwerte(rid)) == 1
    assert len(api.get("/api/auswahl").json()) == 1
    bereit(api, bid, pub)
    time.sleep(POLL_WARTE)
    pub("neu/start", "9")
    warte(lambda: len(reihenwerte(rid)) == 2, 15, text="Aufzeichnung läuft weiter")
    assert reihenwerte(rid)[1] == (9, 4)    # Delta über den Neustart hinweg


# ---------- Broker weg und wieder da (F) ----------
def test_broker_weg_und_wieder_da(api, collector, pub):
    b = broker_anlegen(api)
    bid = b["id"]
    verbunden(api, bid)
    a = api.post("/api/auswahl", json={"broker_id": bid, "muster": "luecke/x"}).json()
    rid = a["reihe_id"]
    time.sleep(POLL_WARTE)
    bereit(api, bid, pub)
    time.sleep(POLL_WARTE)
    pub("luecke/x", "1")
    warte(lambda: len(reihenwerte(rid)) == 1, 10)
    t_aus = sql("SELECT now()")[0][0]
    stack("stop", "mosquitto")
    try:
        verbunden(api, bid, "getrennt", timeout=20)
        time.sleep(4)
    finally:
        t_an = sql("SELECT now()")[0][0]
        stack("start", "mosquitto")
    verbunden(api, bid, "verbunden", timeout=40)     # verbindet sich selbst neu
    time.sleep(POLL_WARTE)
    bereit(api, bid, pub)
    pub("luecke/x", "2")
    warte(lambda: len(reihenwerte(rid)) == 2, 10)
    zeiten = [z for (z,) in sql("SELECT zeit FROM messwert WHERE reihe_id=%s", (rid,))]
    assert not [z for z in zeiten if t_aus < z < t_an]       # Lücke nur im Ausfallzeitraum
    arten = [a for (a,) in sql("SELECT art FROM ereignis WHERE art IN ('verbunden','getrennt') ORDER BY id")]
    assert arten == ["verbunden", "getrennt", "verbunden"]
    # Wartezeit bis 60 s ist die Voreinstellung
    env = {k: v for k, v in __import__("os").environ.items() if k != "METR_MQTT_RETRY_MAX"}
    out = subprocess.run([sys.executable, "-c", "from app.collector import kern; print(kern.WARTE_MAX)"],
                         cwd=PROJEKT, env=env, capture_output=True, text=True).stdout.strip()
    assert out == "60"


# ---------- Stiller Ausfall: Verbindung offen, Broker antwortet nicht mehr (F) ----------
class StillerBroker:
    """Minimaler MQTT-Broker. Erste Verbindung: CONNACK und SUBACK, danach still (liest, antwortet nie).
    Weitere Verbindungen: normal, PINGREQ wird beantwortet."""

    def __init__(self):
        import socket
        import threading
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(5)
        self.port = self.srv.getsockname()[1]
        self.verbindungen = 0
        self.t_still = None
        self.socks = []
        threading.Thread(target=self._annehmen, daemon=True).start()

    def _annehmen(self):
        import threading
        while True:
            try:
                s, _ = self.srv.accept()
            except OSError:
                return
            self.verbindungen += 1
            self.socks.append(s)
            threading.Thread(target=self._bedienen, args=(s, self.verbindungen), daemon=True).start()

    def _bedienen(self, s, nr):
        try:
            while True:
                kopf = s.recv(1)
                if not kopf:
                    return
                laenge, mult = 0, 1
                while True:
                    b = s.recv(1)[0]
                    laenge += (b & 127) * mult
                    mult *= 128
                    if not b & 128:
                        break
                rest = b""
                while len(rest) < laenge:
                    rest += s.recv(laenge - len(rest))
                typ = kopf[0] >> 4
                if typ == 1:                                    # CONNECT -> CONNACK
                    s.sendall(bytes([0x20, 2, 0, 0]))           # MQTT 3.1.1: Flags 0, Rückgabecode 0
                elif typ == 8:                                  # SUBSCRIBE -> SUBACK
                    s.sendall(bytes([0x90, 3]) + rest[:2] + bytes([0]))
                    if nr == 1:
                        self.t_still = time.time()              # ab hier keine Antwort mehr
                elif typ == 12 and nr > 1:                      # PINGREQ -> PINGRESP
                    s.sendall(bytes([0xD0, 0]))
        except OSError:
            return

    def stop(self):
        self.srv.close()
        for s in self.socks:
            try:
                s.close()
            except OSError:
                pass


GRENZE_STILL = 60   # Sekunden ab letzter Antwort des Brokers bis Status und Ereignis "getrennt"


def test_stiller_ausfall_wird_binnen_grenze_erkannt(api, collector):
    b = StillerBroker()
    try:
        r = api.post("/api/broker", json={"name": "still", "host": "127.0.0.1", "port": b.port})
        assert r.status_code == 201, r.text
        bid = r.json()["id"]
        verbunden(api, bid)
        warte(lambda: b.t_still, 10, 0.1, "Broker still")
        t0 = b.t_still
        # Status wird "getrennt", obwohl die Verbindung offen bleibt (kein FIN, kein RST)
        verbunden(api, bid, "getrennt", timeout=GRENZE_STILL + 5)
        dauer = time.time() - t0
        assert dauer <= GRENZE_STILL, f"Erkennung nach {dauer:.0f} s"
        ev = warte(lambda: sql("SELECT zeit, extract(epoch FROM zeit) FROM ereignis WHERE art='getrennt' AND broker_id=%s",
                               (bid,)), 10, 0.3, "Ereignis getrennt")
        assert len(ev) == 1
        assert t0 - 1 <= float(ev[0][1]) <= t0 + GRENZE_STILL      # Zeit der Erkennung, nicht des Wiederanschlusses
        # Wiederverbindung ohne Neustart des Dienstes; kein doppeltes Ereignis
        verbunden(api, bid, "verbunden", timeout=30)
        assert b.verbindungen >= 2
        arten = [a for (a,) in sql("SELECT art FROM ereignis WHERE art IN ('verbunden','getrennt') ORDER BY id")]
        assert arten == ["verbunden", "getrennt", "verbunden"]
    finally:
        b.stop()


def test_ereignis_traegt_zeit_der_erkennung(frisch):
    from datetime import datetime, timedelta, timezone
    from app.collector.kern import Kern
    k = Kern()
    t = datetime.now(timezone.utc) - timedelta(minutes=5)
    k.ereignis("getrennt", "x", None, t)      # Schreiben erst später, etwa nach Datenbank-Ausfall
    k._ereignisse_schreiben()
    (z,) = sql("SELECT zeit FROM ereignis WHERE art='getrennt'")[0]
    assert abs((z - t).total_seconds()) < 1


# ---------- Kein Publish (G) ----------
def test_kein_publish_quelltext():
    treffer = []
    for p in (PROJEKT / "app").rglob("*.py"):
        for i, z in enumerate(p.read_text().splitlines(), 1):
            if re.search(r"\bpublish\b", z, re.I) and not z.lstrip().startswith("#"):
                treffer.append(f"{p.name}:{i}:{z.strip()}")
    assert treffer == [], treffer


def test_kein_publish_am_broker(api, collector, pub, spion):
    b = broker_anlegen(api, benutzer="u", passwort="p")
    verbunden(api, b["id"])
    api.post("/api/auswahl", json={"broker_id": b["id"], "muster": "g/#"})
    time.sleep(POLL_WARTE * 2)
    assert spion.nachrichten == []                     # Collector hat nichts veröffentlicht
    pub("g/probe", "1")                                # Positivkontrolle: Spion hört wirklich mit
    warte(lambda: len(spion.nachrichten) == 1, 5)
    time.sleep(1)
    assert [t for t, _ in spion.nachrichten] == ["g/probe"]


# ---------- Tagesgrenze, Sommer-/Winterzeit, Kennzahlen nach Löschen ----------
def _refresh(von, bis):
    with psycopg.connect(DB_URL, autocommit=True) as c:
        for v in ("kennzahl_stunde", "kennzahl_tag"):
            c.execute(f"CALL refresh_continuous_aggregate('{v}', %s::timestamptz, %s::timestamptz)", (von, bis))


def _reihe_anlegen(api):
    b = broker_anlegen(api)
    return api.post("/api/auswahl", json={"broker_id": b["id"], "muster": "k/zeit", "art": "zaehler"}).json()["reihe_id"]


def test_tagesgrenze_sommer_winterzeit(api):
    rid = _reihe_anlegen(api)
    punkte = [  # (UTC-Zeit, Wert)  Winterumstellung 25.10.2026 (25 h), Sommerumstellung 29.03.2026 (23 h)
        ("2026-10-24 22:00:00+00", 1), ("2026-10-25 22:59:00+00", 2), ("2026-10-25 23:00:00+00", 3),
        ("2026-03-28 23:00:00+00", 1), ("2026-03-29 21:59:00+00", 2), ("2026-03-29 22:00:00+00", 3)]
    for z, v in punkte:
        sql("INSERT INTO messwert VALUES (%s,%s,%s,%s)", (rid, z, v, 1), fetch=False)
    _refresh("2026-03-20", "2026-11-01")
    tage = {t["zeit"]: t for t in api.get(f"/api/reihen/{rid}/werte", params={"ebene": "tag", "von": "2026-03-01T00:00:00", "bis": "2026-11-01T00:00:00"}).json()}
    assert tage["2026-10-25T00:00:00+02:00"]["anzahl"] == 2      # 25-Stunden-Tag: beide Werte in einem Tag
    assert tage["2026-10-26T00:00:00+01:00"]["anzahl"] == 1
    assert tage["2026-03-29T00:00:00+01:00"]["anzahl"] == 2      # 23-Stunden-Tag
    assert tage["2026-03-30T00:00:00+02:00"]["anzahl"] == 1
    laenge = sql("SELECT (SELECT bucket FROM kennzahl_tag WHERE reihe_id=%s AND bucket>='2026-10-26 00:00+01'::timestamptz - interval '2 days' ORDER BY bucket LIMIT 1 OFFSET 1) "
                 "- (SELECT bucket FROM kennzahl_tag WHERE reihe_id=%s AND bucket>='2026-10-26 00:00+01'::timestamptz - interval '2 days' ORDER BY bucket LIMIT 1)", (rid, rid))[0][0]
    assert laenge.total_seconds() == 25 * 3600
    std = api.get(f"/api/reihen/{rid}/werte", params={"ebene": "stunde", "von": "2026-10-25T00:00:00", "bis": "2026-10-26T12:00:00"}).json()
    assert all(s["zeit"][-6:] in ("+02:00", "+01:00") for s in std) and sum(s["verbrauch"] for s in std) == 3


def test_kennzahlen_bleiben_nach_loeschen_der_rohwerte(api):
    rid = _reihe_anlegen(api)
    alt = "now() - interval '100 days'"
    sql(f"INSERT INTO messwert SELECT %s, {alt} + i * interval '10 minutes', i, 1 FROM generate_series(0, 17) i", (rid,), fetch=False)
    sql("INSERT INTO messwert VALUES (%s, now() - interval '1 day', 7, 1)", (rid,), fetch=False)
    with psycopg.connect(DB_URL, autocommit=True) as c:
        for v in ("kennzahl_stunde", "kennzahl_tag"):
            c.execute(f"CALL refresh_continuous_aggregate('{v}', now() - interval '110 days', now() - interval '2 hours')")
    vorher = sql("SELECT sum(anzahl), sum(verbrauch) FROM kennzahl_stunde WHERE reihe_id=%s AND bucket < now() - interval '90 days'", (rid,))[0]
    assert vorher == (18, 18)
    # Aufbewahrung und Auffrischung als Richtlinien (Jobs) wirklich laufen lassen
    ids = [j for (j,) in sql("SELECT job_id FROM timescaledb_information.jobs WHERE proc_name IN "
                             "('policy_retention','policy_refresh_continuous_aggregate') ORDER BY proc_name DESC, job_id")]
    assert len(ids) == 3
    with psycopg.connect(DB_URL, autocommit=True) as c:
        for j in ids:
            for versuch in range(10):   # der Hintergrundjob kann gleichzeitig auffrischen (LockNotAvailable)
                try:
                    c.execute("CALL run_job(%s)", (j,))
                    break
                except psycopg.errors.LockNotAvailable:
                    if versuch == 9:
                        raise
                    time.sleep(1)
    roh_alt = sql("SELECT count(*) FROM messwert WHERE reihe_id=%s AND zeit < now() - interval '90 days'", (rid,))[0][0]
    assert roh_alt == 0                                           # Rohwerte sind weg
    assert sql("SELECT count(*) FROM messwert WHERE reihe_id=%s", (rid,))[0][0] == 1
    nachher = sql("SELECT sum(anzahl), sum(verbrauch) FROM kennzahl_stunde WHERE reihe_id=%s AND bucket < now() - interval '90 days'", (rid,))[0]
    assert nachher == (18, 18)                                    # Kennzahlen bleiben
    assert sql("SELECT sum(anzahl) FROM kennzahl_tag WHERE reihe_id=%s AND bucket < now() - interval '90 days'", (rid,))[0][0] == 18


def test_entdecken_probe_cli():
    out = subprocess.run([sys.executable, "-m", "app.collector.entdecken", "--broker", f"{MQTT_HOST}:{MQTT_PORT}", "--sekunden", "2"],
                         cwd=PROJEKT, capture_output=True, text=True)
    assert out.returncode == 0 and re.search(r"\d+ Topics", out.stdout), out.stdout + out.stderr


# ---------- Metadaten automatisch vorbelegen ----------
from app import metadaten as md   # noqa: E402


def test_metadaten_ableitung_nur_eindeutige_faelle():
    assert md.einheit_ableiten("ems-esp/boiler_data", "curflowtemp") == "°C"
    assert md.einheit_ableiten("haus/kueche/Temperatur", "") == "°C"
    assert md.einheit_ableiten("z2m/sensor", "humidity") == "%"
    assert md.einheit_ableiten("quelle/gruppe/leistung", "") == "W"
    assert md.einheit_ableiten("zaehler/x", "energy") == "kWh"
    assert md.einheit_ableiten("quelle/gruppe/druck", "") == ""            # Druck: nicht raten
    assert md.einheit_ableiten("ems-esp/boiler_data", "heatingpump") == ""  # Pumpe: leer
    assert md.einheit_ableiten("ems-esp/boiler_data", "burnmaxpower") == ""  # kein eindeutiges Wortteil
    assert md.einheit_ableiten("a/b", "status") == ""
    assert md.beschreibung_ableiten("ems-esp/boiler_data", "hc2.flowtemphc") == "ems-esp / boiler data · Feld hc2 › flowtemphc"
    assert md.beschreibung_ableiten("haus/kueche/temperatur", "") == "haus / kueche / temperatur"


def test_metadaten_discovery_lesen():
    cfg = {"name": "Vorlauf HK2", "state_topic": "ems-esp/thermostat_data", "unit_of_measurement": "°C",
           "value_template": "{{ value_json.hc2.flowtemphc | round(1) }}", "device": {"name": "EMS-ESP"}}
    st, feld, meta = md.ha_lesen("homeassistant/sensor/ems/vl/config", json.dumps(cfg))
    assert (st, feld) == ("ems-esp/thermostat_data", "hc2.flowtemphc")
    assert meta == {"einheit": "°C", "name": "Vorlauf HK2", "beschreibung": "Vorlauf HK2 (EMS-ESP)"}
    cfg2 = {"name": "x", "state_topic": "t/x", "value_template": "{{ value_json['a-b'] }}"}
    assert md.ha_lesen("homeassistant/sensor/y/config", json.dumps(cfg2))[1] == "a-b"
    assert md.ha_lesen("homeassistant/sensor/y/config", json.dumps({"name": "x", "state_topic": "t/x"}))[1] == ""
    assert md.ha_lesen("homeassistant/sensor/y/config", "kein json") is None
    assert md.ha_lesen("anders/sensor/y/config", json.dumps(cfg)) is None
    assert md.ha_lesen("homeassistant/sensor/y/config", json.dumps({"name": "x"})) is None


def _meta(rid):
    return sql("SELECT name, einheit, beschreibung, meta_quelle, meta_auto, meta_manuell FROM reihe WHERE id=%s", (rid,))[0]


def test_metadaten_discovery_und_ableitung_im_collector(api, collector, pub):
    b = broker_anlegen(api)
    bid = b["id"]
    verbunden(api, bid)
    cfg = {"name": "Vorlauf HK2", "state_topic": "ems/thermo", "unit_of_measurement": "°C",
           "value_template": "{{ value_json.hc2.flowtemphc }}"}
    pub("homeassistant/sensor/ems/vl/config", json.dumps(cfg), retain=True)
    try:
        a1 = api.post("/api/auswahl", json={"broker_id": bid, "muster": "ems/thermo", "feld": "hc2.flowtemphc"}).json()
        a2 = api.post("/api/auswahl", json={"broker_id": bid, "muster": "haus/kueche/temperatur"}).json()
        a3 = api.post("/api/auswahl", json={"broker_id": bid, "muster": "haus/kueche/status"}).json()
        a4 = api.post("/api/auswahl", json={"broker_id": bid, "muster": "haus/bad/leistung"}).json()
        api.patch(f"/api/reihen/{a4['reihe_id']}", json={"einheit": "kW"})          # Handeingabe
        warte(lambda: _meta(a1["reihe_id"])[3] == "discovery", 15, text="Discovery vorbelegt")
        warte(lambda: _meta(a2["reihe_id"])[1] == "°C", 15, text="Ableitung vorbelegt")
        assert _meta(a1["reihe_id"]) == ("Vorlauf HK2", "°C", "Vorlauf HK2", "discovery", ["beschreibung", "einheit", "name"], [])
        n, e, bsch, q, auto, man = _meta(a2["reihe_id"])
        assert (n, e, q, auto) == ("haus/kueche/temperatur", "°C", "ableitung", ["beschreibung", "einheit"])
        assert bsch == "haus / kueche / temperatur"
        assert _meta(a3["reihe_id"])[1] == ""                                       # unsicher: leer
        assert _meta(a3["reihe_id"])[2] == "haus / kueche / status"
        assert _meta(a4["reihe_id"])[1] == "kW"                                     # Handeingabe bleibt
        assert _meta(a4["reihe_id"])[4] == ["beschreibung"]
        # API zeigt die Markierung; eine Nutzer-Änderung nimmt das Feld heraus und gewinnt dauerhaft
        r = api.get(f"/api/reihen/{a2['reihe_id']}").json()
        assert r["meta_quelle"] == "ableitung" and r["meta_auto"] == ["beschreibung", "einheit"]
        r = api.patch(f"/api/reihen/{a2['reihe_id']}", json={"einheit": "K", "name": "haus/kueche/temperatur"}).json()
        assert r["einheit"] == "K" and r["meta_auto"] == ["beschreibung"] and r["meta_quelle"] == "ableitung"
        api.patch(f"/api/reihen/{a2['reihe_id']}", json={"beschreibung": ""})        # Nutzer leert bewusst
        r = api.get(f"/api/reihen/{a2['reihe_id']}").json()
        assert r["meta_auto"] == [] and r["meta_quelle"] == ""
        time.sleep(7)                                                               # mehr als ein Nachfüll-Takt
        assert _meta(a2["reihe_id"])[1:3] == ("K", "")                              # nicht wieder überschrieben
    finally:
        pub("homeassistant/sensor/ems/vl/config", "", retain=True)


def test_metadaten_nachfuellung_ist_idempotent_und_schont_handeingaben(api):
    """Einmalige Nachfüllung bestehender Reihen (ohne Collector, direkt gegen die Datenbank)."""
    from app import db
    b = broker_anlegen(api)
    ids = [api.post("/api/auswahl", json={"broker_id": b["id"], "muster": m}).json()["reihe_id"]
           for m in ("a/temperatur", "a/feuchte", "a/pumpe", "a/handeingabe_temp")]
    api.patch(f"/api/reihen/{ids[3]}", json={"einheit": "Grad", "beschreibung": "meine Beschreibung"})
    with db.verbinden() as c:
        assert md.nachfuellen(c) == 3
        assert md.nachfuellen(c) == 0                                               # zweiter Lauf ändert nichts
    assert _meta(ids[0])[1] == "°C" and _meta(ids[1])[1] == "%" and _meta(ids[2])[1] == ""
    assert _meta(ids[3])[1:3] == ("Grad", "meine Beschreibung") and _meta(ids[3])[4] == []


# ---------- Migration auf zeitgewichtete Kennzahlen ----------
ALTE_KENNZAHL = """CREATE MATERIALIZED VIEW kennzahl_{n}
WITH (timescaledb.continuous) AS
SELECT reihe_id, {b} AS bucket,
       min(wert) AS minimum, max(wert) AS maximum, avg(wert) AS mittel,
       count(*) AS anzahl, sum(delta) AS verbrauch
FROM messwert GROUP BY reihe_id, {b} WITH NO DATA"""


def test_migration_auf_zeitgewichtete_kennzahlen(api):
    """Stand vor dem Update nachgestellt (alte Sichten mit avg, Messwerte ohne Vorgänger, alte Kennzahl ohne Rohwerte);
    db.anwenden migriert, rechnet neu, archiviert und ist beim zweiten Lauf ohne Wirkung."""
    from app import db
    rid = _reihe_anlegen(api)
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("DROP MATERIALIZED VIEW kennzahl_tag CASCADE")
        c.execute("DROP MATERIALIZED VIEW kennzahl_stunde CASCADE")
        c.execute("DROP TRIGGER messwert_vorher ON messwert")
        c.execute("DROP TRIGGER messwert_nachfolger ON messwert")
        c.execute("ALTER TABLE messwert DROP COLUMN vorher_wert, DROP COLUMN vorher_zeit")
        c.execute("DROP TABLE migration")
        c.execute(ALTE_KENNZAHL.format(n="stunde", b="time_bucket(INTERVAL '1 hour', zeit)"))
        c.execute(ALTE_KENNZAHL.format(n="tag", b="time_bucket(INTERVAL '1 day', zeit, 'Europe/Berlin')"))
        h = c.execute("SELECT date_trunc('hour', now()) - interval '3 hours'").fetchone()[0]
        c.execute("INSERT INTO messwert VALUES (%s, now() - interval '100 days', 7, 1)", (rid,))
        for m, wt in ((0, 0.0), (50, 100.0), (60, 0.0)):
            c.execute("INSERT INTO messwert VALUES (%s, %s::timestamptz + %s * interval '1 minute', %s, NULL)", (rid, h, m, wt))
        for v in ("kennzahl_stunde", "kennzahl_tag"):
            c.execute(f"CALL refresh_continuous_aggregate('{v}', NULL, now() - interval '1 hour')")
        c.execute("DELETE FROM messwert WHERE zeit < now() - interval '90 days'")   # wie die Aufbewahrung
    assert sql("SELECT mittel FROM kennzahl_stunde WHERE reihe_id=%s AND bucket=%s", (rid, h))[0][0] == pytest.approx(50.0)
    db.anwenden()
    st = sql("SELECT mittel, mittel_werte, abdeckung FROM kennzahl_stunde WHERE reihe_id=%s AND bucket=%s", (rid, h))
    assert st[0][0] == pytest.approx(100 / 6) and st[0][1] == pytest.approx(50.0) and st[0][2] == pytest.approx(3600)
    assert sql("SELECT count(*), sum(anzahl) FROM kennzahl_stunde_archiv WHERE reihe_id=%s", (rid,))[0] == (1, 1)
    assert sql("SELECT count(*) FROM kennzahl_tag_archiv WHERE reihe_id=%s", (rid,))[0][0] == 1
    assert sql("SELECT count(*) FROM messwert WHERE reihe_id=%s AND vorher_zeit IS NOT NULL", (rid,))[0][0] == 2
    erledigt = sql("SELECT erledigt FROM migration WHERE name='kennzahl_zeitmittel_auffrischen'")[0][0]
    assert erledigt is not None
    # Richtlinien (Auffrischen) wieder da
    assert sql("SELECT count(*) FROM timescaledb_information.jobs WHERE proc_name='policy_refresh_continuous_aggregate'")[0][0] == 2
    db.anwenden()   # zweiter Lauf: nichts mehr zu tun
    assert sql("SELECT count(*) FROM kennzahl_stunde_archiv")[0][0] == 1
    assert sql("SELECT erledigt FROM migration WHERE name='kennzahl_zeitmittel_auffrischen'")[0][0] == erledigt
    # neue Werte bekommen ihren Vorgänger vom Trigger, auch ein verspäteter älterer Wert
    sql("INSERT INTO messwert (reihe_id, zeit, wert) VALUES (%s, %s::timestamptz + interval '30 minutes', 40)", (rid, h), fetch=False)
    assert sql("SELECT vorher_wert FROM messwert WHERE reihe_id=%s AND zeit=%s::timestamptz + interval '50 minutes'", (rid, h))[0][0] == 40
