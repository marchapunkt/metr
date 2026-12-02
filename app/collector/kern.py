"""Collector: hört lesend an den Brokern mit (sendet nie), hält den Topic-Baum im RAM,
speichert nur gewählte Werte."""
import json
import logging
import os
import queue
import random
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import paho.mqtt.client as mqtt
import psycopg

from .. import db, geheim, metadaten
from ..texte import t as T
from ..zeit import berlin, berlin_ms
from . import wert as w

log = logging.getLogger("collector")
BAUM_MAX = 50_000      # Topics je Broker im RAM
WARTE_MAX = int(os.environ.get("METR_MQTT_RETRY_MAX", "60"))  # Neuverbinden: Wartezeit bis 60 s
# Keepalive: paho sendet nach KEEPALIVE s ohne Verkehr ein PINGREQ und schliesst die Verbindung, wenn
# weitere KEEPALIVE s lang nichts vom Broker kommt (auch kein PINGRESP). Stiller Ausfall wird so nach
# hoechstens 2 x KEEPALIVE (+ 1 s Takt) erkannt: 20 s -> etwa 40 s, unter der Grenze von 60 s.
KEEPALIVE = int(os.environ.get("METR_MQTT_KEEPALIVE", "20"))
# Topic-Baum in der Datenbank (Tabelle topic_baum): geänderte Einträge alle METR_TREE_SAVE_SECONDS s, beim Start geladen.
BAUM_SICHERN = float(os.environ.get("METR_TREE_SAVE_SECONDS", "30"))
BAUM_ALTER_TAGE = 30   # Topics, die so lange nicht mehr kamen, lädt der Collector nicht mehr (und löscht sie)
# JSON-Felder je Topic im Baum (verschachtelt mit Punkt-Pfad). ems-esp sendet in boiler_data, solar_data und
# thermostat_data deutlich mehr als 40 Felder. Speichergrenze je Topic: höchstens FELDER_MAX Felder, je Wert
# FELD_WERT_MAX Zeichen und zusammen höchstens FELDER_ZEICHEN Zeichen (Schlüssel plus Wert, etwa 32 KB);
# darüber wird abgeschnitten und felder_gekuerzt gesetzt. Aufzeichnen geht unabhängig davon für jedes Feld.
FELDER_MAX = int(os.environ.get("METR_TREE_FIELDS_MAX", "500"))
FELD_WERT_MAX = 100
FELDER_ZEICHEN = 32_000


class Speicher(threading.Thread):
    """Schreibt Werte gebündelt; übersteht Datenbank-Ausfälle (Puffer im RAM)."""

    def __init__(self):
        super().__init__(daemon=True, name="speicher")
        self.q: queue.Queue = queue.Queue(maxsize=200_000)
        self.verworfen_puffer = 0

    def put(self, reihe_id, zeit, wert, delta):
        try:
            self.q.put_nowait((reihe_id, zeit, wert, delta))
        except queue.Full:
            self.verworfen_puffer += 1

    def run(self):
        conn, stapel = None, []
        while True:
            try:
                stapel.append(self.q.get(timeout=1))
                while len(stapel) < 1000:
                    stapel.append(self.q.get_nowait())
            except queue.Empty:
                pass
            if not stapel:
                continue
            try:
                if conn is None or conn.closed:
                    conn = db.verbinden()
                with conn.cursor() as c:
                    c.executemany(
                        "INSERT INTO messwert (reihe_id, zeit, wert, delta) VALUES (%s,%s,%s,%s) "
                        "ON CONFLICT DO NOTHING", stapel)
                stapel = []
            except psycopg.Error as e:
                log.warning("Speichern fehlgeschlagen, neuer Versuch: %s", type(e).__name__)
                try:
                    if conn:
                        conn.close()
                except psycopg.Error:
                    pass
                conn = None
                time.sleep(2)


class Quelle:
    """Gemeinsamer Teil einer Quelle im Collector: Status, Topic-Baum im RAM und seine Sicherung in topic_baum.
    Unterklassen: Verbindung (MQTT-Broker) und ha.HaVerbindung (Home Assistant)."""

    def __init__(self, kern, row: dict, quelle: str):
        self.kern, self.id = kern, row["id"]
        self.signatur = row["signatur"]
        self.status, self.seit, self.fehler = "getrennt", datetime.now(timezone.utc), ""
        self.zuletzt = None
        self.baum: dict[str, dict] = {}
        self.geaendert: set[str] = set()     # seit der letzten Sicherung geänderte Topics
        self.quelle = quelle
        self.lock = threading.Lock()
        self.baum_laden()

    def _setze(self, status, text=""):
        if status != self.status:
            self.status, self.seit = status, datetime.now(timezone.utc)
            if status in ("verbunden", "getrennt"):
                # Zeit der Erkennung mitgeben: bei Datenbank-Ausfall wird das Ereignis spaeter geschrieben
                self.kern.ereignis(status, text, self.id, self.seit)
        self.fehler = text if status != "verbunden" else ""

    def stop(self):
        pass

    def baum_laden(self):
        """Gesicherten Baum laden (nur Einträge desselben Ziels host:port), damit er nach einem Neustart nicht leer ist
        und `erstmals` erhalten bleibt. Fehlt die Tabelle oder die Datenbank, bleibt der Baum leer."""
        try:
            c = self.kern._c()
            c.execute("DELETE FROM topic_baum WHERE broker_id=%s AND zeit < now() - make_interval(days => %s)",
                      (self.id, BAUM_ALTER_TAGE))
            rows = c.execute("SELECT topic, erstmals, zeit, wert, typ, felder, anzahl, info FROM topic_baum "
                             "WHERE broker_id=%s AND quelle=%s ORDER BY zeit DESC LIMIT %s",
                             (self.id, self.quelle, BAUM_MAX)).fetchall()
        except psycopg.Error as e:
            log.warning("Topic-Baum nicht geladen: %s", type(e).__name__)
            self.kern.dbconn = None
            return
        with self.lock:
            for topic, erstmals, zeit, wert, typ, felder, anzahl, info in rows:
                self.baum[topic] = {"erstmals": erstmals, "zeit": zeit, "wert": wert, "typ": typ, "felder": felder,
                                    "anzahl": anzahl, "info": info}
        if rows:
            log.info("Quelle %s: %d Topics aus der Datenbank geladen", self.id, len(rows))

    def baum_sichern(self, c) -> int:
        """Schreibt die seit der letzten Sicherung geänderten Einträge; bei Fehlern bleiben sie vorgemerkt."""
        with self.lock:
            if not self.geaendert:
                return 0
            zeilen = [(self.id, t, self.quelle, e["erstmals"], e["zeit"], e["wert"], e["typ"],
                       json.dumps(e["felder"]) if e["felder"] is not None else None, e["anzahl"],
                       json.dumps(e["info"]) if e.get("info") is not None else None)
                      for t in self.geaendert if (e := self.baum.get(t))]
            self.geaendert = set()
        try:
            with c.cursor() as cur:
                cur.executemany(
                    "INSERT INTO topic_baum (broker_id, topic, quelle, erstmals, zeit, wert, typ, felder, anzahl, info) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb) ON CONFLICT (broker_id, topic) DO UPDATE SET "
                    "quelle=EXCLUDED.quelle, zeit=EXCLUDED.zeit, wert=EXCLUDED.wert, typ=EXCLUDED.typ, "
                    "felder=EXCLUDED.felder, anzahl=EXCLUDED.anzahl, info=EXCLUDED.info, "
                    "erstmals=CASE WHEN topic_baum.quelle=EXCLUDED.quelle THEN topic_baum.erstmals ELSE EXCLUDED.erstmals END",
                    zeilen)
        except psycopg.Error:
            with self.lock:
                self.geaendert |= {z[1] for z in zeilen}
            raise
        return len(zeilen)

    def _eintrag_holen(self, topic, jetzt):
        """Eintrag im Baum (neu angelegt, wenn Platz ist); None, wenn der Baum voll ist. Aufruf unter self.lock."""
        e = self.baum.get(topic)
        if e is None:
            if len(self.baum) >= BAUM_MAX:
                return None
            e = self.baum[topic] = {"anzahl": 0, "erstmals": jetzt}
        self.geaendert.add(topic)
        e["anzahl"] += 1
        e["zeit"] = jetzt
        return e

    def baum_eintrag(self, topic, text, jetzt):
        with self.lock:
            e = self._eintrag_holen(topic, jetzt)
            if e is None:
                return
            e["wert"] = text[:300]
            felder = w.json_felder(text, FELDER_MAX + 1)
            e["felder"], e["felder_gekuerzt"] = self._felder_kuerzen(felder)
            e["typ"] = self._typ(text, felder)

    @staticmethod
    def _felder_kuerzen(felder):
        if felder is None:
            return None, False
        aus, zeichen = {}, 0
        for k, v in felder.items():
            s = str(v)[:FELD_WERT_MAX]
            zeichen += len(k) + len(s)
            if len(aus) >= FELDER_MAX or zeichen > FELDER_ZEICHEN:
                return aus, True
            aus[k] = s
        return aus, False

    @staticmethod
    def _typ(text, felder):
        if felder is not None:
            return "json"
        a = w.skalar(text)
        return a[0] if a else "text"


class Verbindung(Quelle):
    """Ein Broker: eine paho-Verbindung mit Neuverbinden (1 s bis WARTE_MAX)."""

    def __init__(self, kern, row: dict):
        super().__init__(kern, row, f"{row['host']}:{row['port']}")
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                        client_id=f"mqtt-statistik-{self.id}-{random.randrange(1 << 24):06x}")
        if row["benutzer"]:
            pw = geheim.entschluesseln(row["passwort_enc"]) if row["passwort_enc"] else None
            c.username_pw_set(row["benutzer"], pw)
        c.reconnect_delay_set(min_delay=1, max_delay=WARTE_MAX)
        c.on_connect, c.on_disconnect, c.on_message = self._connect, self._disconnect, self._message
        self.client = c
        c.connect_async(row["host"], row["port"], keepalive=KEEPALIVE)
        c.loop_start()

    def _connect(self, client, userdata, flags, rc, props=None):
        if rc == 0:
            self._setze("verbunden")
            client.subscribe("#", qos=0)   # Entdecken; gespeichert wird nur die Auswahl
        elif rc.value in (134, 135):
            self._setze("getrennt", T("anmeldung_noetig"))
        else:
            self._setze("getrennt", T("broker_abgelehnt", rc=rc))

    def _disconnect(self, client, userdata, flags, rc, props=None):
        self._setze("getrennt", self.fehler or T("broker_getrennt"))

    def _message(self, client, userdata, msg):
        try:
            self.kern.nachricht(self, msg.topic, msg.payload, bool(msg.retain))
        except Exception:  # eine kaputte Nachricht darf den Collector nie stoppen
            log.exception("Nachricht nicht verarbeitet: %s", msg.topic)

    def stop(self):
        self.client.loop_stop()
        try:
            self.client.disconnect()
        except Exception:
            pass


class Kern:
    def __init__(self):
        self.verb: dict[int, Verbindung] = {}
        self.auswahl: dict[int, list[dict]] = {}
        self.reihen: dict[tuple, dict] = {}
        self.letzter: dict[int, float] = {}
        self.verdacht: dict[int, tuple] = {}   # Zähler: zurückgehaltener Wert (zeit, wert) bis zum nächsten Wert
        self.verworfen = 0
        self.lock = threading.RLock()
        self.speicher = Speicher()
        self.dbconn = None
        self.ereignisse: queue.Queue = queue.Queue()
        self.dbfehler = ""
        self.ha: dict[tuple, dict] = {}     # Discovery: (broker_id, state_topic, feld) -> Metadaten
        self.meta_neu = True                # Nachfüllen nötig (Start, neue Discovery-Daten)
        self.meta_zeit = 0.0
        self.baum_zeit = time.monotonic()

    # --- Datenbank ---
    def _c(self):
        if self.dbconn is None or self.dbconn.closed:
            self.dbconn = db.verbinden()
        return self.dbconn

    def ereignis(self, art, text, broker_id, zeit=None):
        self.ereignisse.put((art, text, broker_id, zeit or datetime.now(timezone.utc)))

    def _ereignisse_schreiben(self):
        while not self.ereignisse.empty():
            art, text, bid, zeit = self.ereignisse.get()
            try:
                db.ereignis(self._c(), art, text, bid, zeit)
            except psycopg.Error:
                self.ereignisse.put((art, text, bid, zeit))
                self.dbconn = None
                return

    def reihe_holen(self, a: dict, topic: str, feld: str, typ: str):
        schl = (a["broker_id"], topic, feld)
        r = self.reihen.get(schl)
        if r:
            return r
        c = self._c()
        name = f"{topic} · {feld}" if feld else topic
        row = c.execute(
            "INSERT INTO reihe (broker_id, auswahl_id, topic, feld, typ, art, name) VALUES (%s,%s,%s,%s,'auto',%s,%s) "
            "ON CONFLICT (broker_id, topic, feld) DO UPDATE SET auswahl_id = COALESCE(reihe.auswahl_id, EXCLUDED.auswahl_id) "
            "RETURNING id, typ, art, max_sprung", (a["broker_id"], a["id"], topic, feld, a["art"], name)).fetchone()
        letzt = c.execute("SELECT wert FROM messwert WHERE reihe_id=%s ORDER BY zeit DESC LIMIT 1", (row[0],)).fetchone()
        r = {"id": row[0], "typ": row[1], "art": row[2], "max_sprung": row[3]}
        if r["art"] != "zaehler" and (self.ha.get(schl) or {}).get("art") == "zaehler" and not letzt:
            # Home Assistant meldet state_class total/total_increasing: Zähler, bevor der erste Wert gespeichert wird.
            # Nie gegen eine Wahl des Nutzers (meta_manuell) und nur einmal (meta_auto enthält danach 'art').
            if c.execute("UPDATE reihe SET art='zaehler', meta_auto = array_append(meta_auto, 'art') WHERE id=%s "
                         "AND art <> 'zaehler' AND NOT ('art' = ANY(meta_manuell)) AND NOT ('art' = ANY(meta_auto)) "
                         "RETURNING id", (r["id"],)).fetchone():
                r["art"] = "zaehler"
        if letzt:
            self.letzter[row[0]] = letzt[0]
        self.reihen[schl] = r
        return r

    # --- Nachrichten ---
    def nachricht(self, v: "Verbindung", topic: str, payload: bytes, retain: bool):
        jetzt = datetime.now(timezone.utc)
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            v.baum_eintrag(topic, "<binär>", jetzt)
            self.verworfen += 1
            return
        v.zuletzt = jetzt
        v.baum_eintrag(topic, text, jetzt)
        ha = metadaten.ha_lesen(topic, text) if topic.startswith("homeassistant/") else None
        if ha:
            st, feld, meta = ha
            if self.ha.get((v.id, st, feld)) != meta:
                self.ha[(v.id, st, feld)] = meta
                self.meta_neu = True
        if retain:   # alter Wert beim Abonnieren: nur im Baum, nie als neuer Messpunkt
            return
        self.aufzeichnen(v.id, topic, lambda feld, typ: w.auswerten(text, feld, typ), jetzt)

    def aufzeichnen(self, quelle_id: int, topic: str, auswerten, jetzt):
        """Speichert den Wert für jede passende Auswahl der Quelle. auswerten(feld, typ) -> (typ, wert) oder None."""
        gesehen = set()
        for a in self.auswahl.get(quelle_id, ()):
            if not w.passt(a["muster"], topic):
                continue
            schl = (topic, a["feld"])
            if schl in gesehen:
                continue
            erg = auswerten(a["feld"], a["typ"])
            if erg is None:
                self.verworfen += 1
                continue
            gesehen.add(schl)
            try:
                with self.lock:
                    r = self.reihe_holen(a, topic, a["feld"], a["typ"])
                    typ, wert = erg
                    if r["typ"] == "auto":
                        r["typ"] = typ
                        self._c().execute("UPDATE reihe SET typ=%s WHERE id=%s AND typ='auto'", (typ, r["id"]))
                    if r["art"] == "zaehler":
                        # Plausibilität (Rücksetzung oder Ausreißer, größter erlaubter Sprung): wert.zaehler_schritt
                        z = {"vor": self.letzter.get(r["id"]), "verdacht": self.verdacht.pop(r["id"], None)}
                        schreiben, verworfen = w.zaehler_schritt(z, jetzt, wert, r.get("max_sprung"))
                        self.verworfen += verworfen
                        if z["verdacht"] is not None:
                            self.verdacht[r["id"]] = z["verdacht"]
                        if z["vor"] is not None:
                            self.letzter[r["id"]] = z["vor"]
                    else:
                        schreiben = [(jetzt, wert, None)]
                        self.letzter[r["id"]] = wert
                for zeit, wt, delta in schreiben:
                    self.speicher.put(r["id"], zeit, wt, delta)
            except psycopg.Error as e:
                self.dbconn = None
                self.dbfehler = type(e).__name__
                self.verworfen += 1

    # --- Abgleich mit der Datenbank ---
    def abgleich(self):
        c = self._c()
        rows = c.execute("SELECT id, host, port, benutzer, passwort_enc, aktiv, geaendert, typ, ha_zustaende FROM broker "
                         "WHERE typ IN ('mqtt', 'ha')").fetchall()
        aktuell = {}
        for id_, host, port, ben, pw, aktiv, geaendert, typ, zustaende in rows:
            if aktiv:
                aktuell[id_] = {"id": id_, "host": host, "port": port, "benutzer": ben, "passwort_enc": pw, "typ": typ,
                                "zustaende": zustaende,
                                "signatur": (typ, host, port, ben, bytes(pw) if pw else None, geaendert)}
        for id_ in list(self.verb):
            if id_ not in aktuell or self.verb[id_].signatur != aktuell[id_]["signatur"]:
                alt = self.verb.pop(id_)
                alt.stop()
                if id_ in aktuell:   # gleicher Broker, neues Ziel oder Zugang: bisherigen Stand vorher sichern
                    try:
                        alt.baum_sichern(c)
                    except psycopg.Error:
                        pass
        for id_, row in aktuell.items():
            if id_ not in self.verb:
                try:
                    if row["typ"] == "ha":
                        from .ha import HaVerbindung   # hier importiert: ha.py baut auf Quelle aus diesem Modul auf
                        self.verb[id_] = HaVerbindung(self, row)
                    else:
                        self.verb[id_] = Verbindung(self, row)
                except geheim.SchluesselFehlt as e:
                    log.error("Broker %s: %s", id_, e)
        neu: dict[int, list[dict]] = {}
        for r in c.execute("SELECT id, broker_id, muster, feld, typ, art FROM auswahl WHERE aktiv").fetchall():
            neu.setdefault(r[1], []).append(dict(zip(("id", "broker_id", "muster", "feld", "typ", "art"), r)))
        # Reihen-Cache leeren, damit geänderte Metadaten/Löschungen greifen (Art/Typ stehen in der DB)
        with self.lock:
            db_reihen = {r[0]: r for r in c.execute("SELECT id, typ, art, max_sprung FROM reihe").fetchall()}
            self.reihen = {k: v for k, v in self.reihen.items() if v["id"] in db_reihen}
            for v in self.reihen.values():
                v["typ"], v["art"], v["max_sprung"] = db_reihen[v["id"]][1:4]
        self.auswahl = neu

    def _metadaten(self):
        """Leere Metadaten vorbelegen (Start, neue Discovery-Daten, danach alle 5 s für neue Reihen)."""
        if not self.meta_neu and time.monotonic() - self.meta_zeit < 5:
            return
        self.meta_neu = False
        self.meta_zeit = time.monotonic()
        n = metadaten.nachfuellen(self._c(), dict(self.ha))
        if n:
            log.info("Metadaten vorbelegt: %d Reihen", n)

    def _baum_sichern(self, sofort=False):
        if not sofort and time.monotonic() - self.baum_zeit < BAUM_SICHERN:
            return
        self.baum_zeit = time.monotonic()
        for v in list(self.verb.values()):
            v.baum_sichern(self._c())

    def schleife(self, takt=2.0):
        self.speicher.start()
        try:
            while True:
                try:
                    self.abgleich()
                    self._ereignisse_schreiben()
                    self._metadaten()
                    self._baum_sichern()
                    self.dbfehler = ""
                except (psycopg.Error, OSError) as e:
                    self.dbconn = None
                    self.dbfehler = type(e).__name__
                    log.warning("Datenbank nicht erreichbar: %s", self.dbfehler)
                time.sleep(takt)
        finally:   # Beenden (SIGTERM): letzten Stand des Baums sichern
            try:
                self.dbconn = None
                self._baum_sichern(sofort=True)
            except (psycopg.Error, OSError) as e:
                log.warning("Topic-Baum beim Beenden nicht gesichert: %s", type(e).__name__)

    # --- Auskunft ---
    def status(self):
        return {
            "brokers": {str(i): {"status": v.status, "seit": berlin(v.seit), "hinweis": v.fehler,
                                 "letzte_nachricht": berlin(v.zuletzt), "topics": len(v.baum)}
                        for i, v in self.verb.items()},
            "verworfen": self.verworfen, "datenbank": "fehler" if self.dbfehler else "ok",
            "puffer": self.speicher.q.qsize(),
        }

    def baum(self, broker_id: int, praefix: str = ""):
        v = self.verb.get(broker_id)
        if v is None:
            return None
        with v.lock:
            items = [(t, dict(e)) for t, e in v.baum.items() if t.startswith(praefix)]
        return [{"topic": t, "wert": e["wert"], "zeit": berlin(e["zeit"]), "erstmals": berlin_ms(e["erstmals"]),
                 "typ": e["typ"], "felder": e["felder"], "felder_gekuerzt": e.get("felder_gekuerzt", False),
                 "anzahl": e["anzahl"], **({"info": e["info"]} if e.get("info") else {})} for t, e in sorted(items)]


def http_starten(kern: Kern, port: int):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            b = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            from urllib.parse import urlparse, parse_qs
            u = urlparse(self.path)
            if u.path == "/status":
                return self._json(200, kern.status())
            if u.path.startswith("/baum/"):
                try:
                    bid = int(u.path.split("/")[2])
                except ValueError:
                    return self._json(400, {"fehler": T("broker_id_ungueltig")})
                erg = kern.baum(bid, parse_qs(u.query).get("praefix", [""])[0])
                return self._json(404 if erg is None else 200, {"fehler": T("broker_nicht_verbunden")} if erg is None else {"topics": erg})
            self._json(404, {"fehler": T("fehler_unbekannt")})

    # METR_COLLECTOR_BIND: im Add-on 127.0.0.1 (App im selben Container); sonst alle Adressen (Compose-Netz)
    srv = ThreadingHTTPServer((os.environ.get("METR_COLLECTOR_BIND", "0.0.0.0"), port), H)
    threading.Thread(target=srv.serve_forever, daemon=True, name="http").start()
    return srv
