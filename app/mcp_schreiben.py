"""Schreibende MCP-Werkzeuge für Agenten (Ziel: Agenten-Analysen).

Ein Agent wählt selbst die Werte für seine Analyse zur Aufzeichnung, setzt Metadaten und legt Diagramme an, die
der Nutzer lesen kann. Grenzen:
- Verbindung nur über die Rolle agent_schreiber (app/rollen.py): genau die nötigen Rechte, kein Löschen von Werten,
  Reihen, Dashboards oder Brokern. Es gibt kein Lösch-Werkzeug; Werte löscht nur der Nutzer.
- Jeder Eintrag trägt angelegt_von = agent/<name> und einen Zweck.
- Ein Agent beendet nur Aufzeichnungen, die er selbst angelegt hat.
- Metadaten, die der Nutzer gesetzt hat (meta_manuell), überschreibt ein Agent nie (Werkzeug-Logik und Datenbank-Auslöser).
- Quellen: MQTT-Broker (Topic-Baum vom Collector) und HTTP-Eingänge (typ 'http', Namen aus eingang_name);
  bei HTTP-Quellen sind die Topics die gesendeten Namen. Schlüssel einer HTTP-Quelle sieht die Rolle nie.
  Home Assistant (typ 'ha'): Topics sind Entitäten als domain/objekt (sensor.x geht auch), Felder sind Attribute;
  das Token sieht die Rolle nie (Spaltenrechte am Broker: id, name, aktiv, typ).
- Der Agentenname ist eine Selbstauskunft ohne Anmeldung (Schutz ist die Netzgrenze, wie beim ganzen Dienst).
"""
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone

import anyio
import anyio.to_thread
import httpx
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from . import db, farben
from .auswertung import Eingabefehler, zeit_lesen
from .metadaten import standardname
from .texte import t_installation
from .zeit import BERLIN, ZONE, berlin, berlin_ms

AGENT = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
FELD = re.compile(r"^[A-Za-z0-9_.\-]{0,200}$")
HTTP_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,64}(/[A-Za-z0-9_.\-]{1,64}){0,7}$")   # wie app/api/eingang.NAME
# Wie web/src/zeitraum.ts: gleitend bis jetzt (1h bis 365d), Kalender (tag, woche ab Montag, monat, jahr; mit von = Datum in der
# gezeigten Periode, sonst die laufende) und frei (von bis bis, beide Tage einschließlich). Grenzen in der Zeitzone der Installation.
ZEITRAEUME = ("1h", "6h", "24h", "tag", "7d", "woche", "30d", "monat", "365d", "jahr", "frei")
KALENDER = ("tag", "woche", "monat", "jahr")
VERGLEICHE = ("vortag", "vorwoche", "vormonat", "vorjahr")
META_FELDER = ("name", "einheit", "beschreibung", "raum", "tags", "farbe", "art")
META_GRENZE = {"name": 200, "einheit": 40, "beschreibung": 2000, "raum": 200}
LAYOUT_MAX = 50_000          # wie /api/dashboards
KACHELN_MAX = 40
KENNZAHLEN_MAX = 8   # Kennzahlen je Dashboard (Kacheln oben)
REIHEN_JE_DIAGRAMM = 8
WARTEN_MAX = 300             # Sekunden
_wartende = {"n": 0}
WARTENDE_MAX = 8

# Englische Fassung für Aufrufer ohne Sprachwahl; die Antworten der Werkzeuge nutzen die Schlüssel mw_namensregel(_http).
NAMENSREGEL = ("Naming rule for values that an agent provides itself (e.g. a virtual output on the Miniserver via the "
               "MQTT gateway): loxone/agent/<purpose>/<quantity>, lowercase, numbers with a decimal point, unit as "
               "metadata (metadaten_setzen).")
NAMENSREGEL_HTTP = ("HTTP source (e.g. Loxone Miniserver, virtual output): the topics are the names that were sent; "
                    "send your own values as agent/<purpose>/<quantity>. Numbers and states only, no JSON fields.")


class Fehler(Exception):
    """Eingabe- oder Regelverstoß; wird zu {"fehler": text}."""


# ---------- Verbindung ----------
def agent_url() -> str:
    """DB-URL der Rolle agent_schreiber: METR_AGENT_DB_URL, sonst DB_URL mit Benutzer agent_schreiber und METR_AGENT_PASSWORD."""
    u = os.environ.get("METR_AGENT_DB_URL")
    if u:
        return u
    pw = os.environ.get("METR_AGENT_PASSWORD")
    if not pw:
        raise RuntimeError(t_installation("mw_db_fehlt"))
    return make_conninfo(db.url(), user="agent_schreiber", password=pw)


def _verbinden() -> psycopg.Connection:
    return psycopg.connect(agent_url(), autocommit=True, connect_timeout=5, options="-c statement_timeout=20000")


def _lauf(fn, *args, **kw) -> dict:
    try:
        with _verbinden() as c:
            return fn(c, *args, **kw)
    except (Fehler, Eingabefehler) as e:
        return {"fehler": str(e)}
    except psycopg.errors.InsufficientPrivilege as e:
        # Grund aus dem Datenbank-Auslöser (Feld des Nutzers) ist ohne Verbindungsdaten
        grund = (e.diag.message_primary or "").strip()
        return {"fehler": t_installation("mw_nicht_erlaubt", grund=grund) if "Nutzer" in grund else t_installation("mw_nicht_erlaubt_recht")}
    except psycopg.Error as e:
        return {"fehler": t_installation("mw_db_fehler", typ=type(e).__name__)}
    except RuntimeError as e:
        return {"fehler": str(e)}


# ---------- Hilfen ----------
def _agent(name: str) -> str:
    n = (name or "").strip().lower()
    if not AGENT.match(n):
        raise Fehler(t_installation("mw_agent_name"))
    return "agent/" + n


def _zweck(z: str) -> str:
    z = (z or "").strip()
    if not 3 <= len(z) <= 200:
        raise Fehler(t_installation("mw_zweck"))
    return z


def _topic(t: str) -> str:
    t = (t or "").strip()
    if not t or len(t) > 500 or "\x00" in t or t.startswith("$"):
        raise Fehler(t_installation("mw_topic_genau"))
    if "+" in t or "#" in t:
        raise Fehler(t_installation("mw_topic_muster"))
    return t


def _broker(c, broker_id: int, quelle: str = ""):
    """(id, name, aktiv, typ) der Quelle: per broker_id, sonst per Name (quelle), sonst der erste aktive MQTT-Broker."""
    if broker_id:
        r = c.execute("SELECT id, name, aktiv, typ FROM broker WHERE id=%s", (broker_id,)).fetchone()
        if not r:
            raise Fehler(t_installation("mw_broker_nicht_gefunden", broker_id=broker_id))
        return r
    if (quelle or "").strip():
        rows = c.execute("SELECT id, name, aktiv, typ FROM broker WHERE lower(name)=lower(%s) ORDER BY id",
                         (quelle.strip(),)).fetchall()
        if not rows:
            namen = [f"{n} ({t}, id {i})" for i, n, t in c.execute("SELECT id, name, typ FROM broker ORDER BY id")]
            raise Fehler(t_installation("mw_quelle_nicht_gefunden", quelle=repr(quelle.strip()),
                                        vorhanden=", ".join(namen) or t_installation("mw_keine")))
        if len(rows) > 1:
            raise Fehler(t_installation("mw_name_mehrdeutig", quelle=repr(quelle.strip()), ids=", ".join(str(r[0]) for r in rows)))
        return rows[0]
    r = c.execute("SELECT id, name, aktiv, typ FROM broker WHERE aktiv ORDER BY (typ <> 'mqtt'), id LIMIT 1").fetchone()
    if not r:
        raise Fehler(t_installation("mw_kein_broker"))
    return r


def _quelle_info(b) -> dict:
    return {"id": b[0], "name": b[1], "typ": b[3]}


def _baum(c, b, praefix: str = "") -> tuple[list[dict], str]:
    """Topic-Baum der Quelle b (Zeile aus _broker). MQTT: live vom Collector, sonst der gesicherte Stand aus der
    Datenbank (höchstens 30 s alt). HTTP-Eingang: die gesendeten Namen aus eingang_name (der Collector kennt sie nicht)."""
    broker_id = b[0]
    if b[3] == "http":
        rows = c.execute("SELECT name, letzter, zeit, erstmals, typ, anzahl FROM eingang_name "
                         "WHERE broker_id=%s AND starts_with(name, %s) ORDER BY name", (broker_id, praefix)).fetchall()
        return [{"topic": n, "wert": w, "zeit": berlin(z), "erstmals": berlin_ms(e), "typ": ty, "felder": None, "anzahl": a}
                for n, w, z, e, ty, a in rows], "http-eingang"
    url = os.environ.get("METR_COLLECTOR_URL", "http://mqtt-statistik-collector:8096")
    try:
        r = httpx.get(f"{url}/baum/{broker_id}", params={"praefix": praefix}, timeout=5)
        if r.status_code == 200:
            return r.json()["topics"], "collector"
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    rows = c.execute("SELECT topic, wert, zeit, erstmals, typ, felder, anzahl, info FROM topic_baum "
                     "WHERE broker_id=%s AND starts_with(topic, %s) ORDER BY topic", (broker_id, praefix)).fetchall()
    return [{"topic": t, "wert": w, "zeit": berlin(z), "erstmals": berlin_ms(e), "typ": ty, "felder": f, "anzahl": n,
             **({"info": i} if i else {})} for t, w, z, e, ty, f, n, i in rows], "datenbank"


def _eintrag(t: dict, aufz: dict | None = None) -> dict:
    e = {"topic": t["topic"], "letzter_wert": t["wert"], "zeit": t["zeit"], "erstmals": t.get("erstmals"),
         "typ": t["typ"], "json_felder": t.get("felder"), "anzahl_nachrichten": t["anzahl"],
         "aufzeichnung": (aufz or {}).get(t["topic"], [])}
    if t.get("info"):   # Home Assistant: entity_id, Anzeigename, Bereich, Einheit, Klassen
        e["home_assistant"] = t["info"]
    return e


def _ha_topic(b, topic: str) -> str:
    """Home Assistant: entity_id (sensor.x) in die Topic-Form sensor/x umsetzen; sonst unverändert."""
    t = (topic or "").strip()
    if b[3] == "ha" and "/" not in t and "." in t:
        return t.replace(".", "/", 1)
    return t


def _aufzeichnungen(c, broker_id: int) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for rid, topic, feld, name, von, aid in c.execute(
            "SELECT id, topic, feld, name, angelegt_von, auswahl_id FROM reihe WHERE broker_id=%s", (broker_id,)):
        out.setdefault(topic, []).append({"reihe_id": rid, "feld": feld, "name": name, "angelegt_von": von,
                                          "laeuft": aid is not None})
    return out


def _ereignis(c, art: str, text: str, broker_id: int | None = None) -> None:
    c.execute("INSERT INTO ereignis (art, text, broker_id) VALUES (%s,%s,%s)", (art, text[:500], broker_id))


def _link(dashboard_id: int, zeitraum: str = "", von: str = "", bis: str = "", vergleich: str = "") -> str:
    """Direktlink #/dashboard/<id>?zeitraum=…&von=…&bis=…&vergleich=… (leere Teile entfallen; Vortag ist der Standard und entfällt)."""
    from urllib.parse import urlencode
    from .konfig import basis_url
    q = urlencode([(k, v) for k, v in (("zeitraum", zeitraum), ("von", von), ("bis", bis), ("vergleich", "" if vergleich == "vortag" else vergleich)) if v])
    return f"{basis_url()}/#/dashboard/{dashboard_id}" + (f"?{q}" if q else "")


def _ansicht(zeitraum: str, von: str, bis: str, vergleich) -> tuple[str, str, str, bool | str]:
    """Zeitraum, von/bis (JJJJ-MM-TT) und Vergleich prüfen. Gibt (von, bis, kachel_vergleich) zurück; kachel_vergleich ist
    False, True (wie im Dashboard gewählt) oder der feste Vergleich."""
    from datetime import date, datetime as dt
    if zeitraum not in ZEITRAEUME:
        raise Fehler(t_installation("mw_zeitraum_werte", werte=", ".join(ZEITRAEUME)))
    heute = dt.now(BERLIN).date()

    def tag(name: str, text: str) -> date:
        try:
            d = date.fromisoformat(text)
        except (TypeError, ValueError):
            raise Fehler(t_installation("mw_datum_format", name=name))
        if d > heute:
            raise Fehler(t_installation("mw_zukunft", name=name))
        return d
    von, bis = (von or "").strip(), (bis or "").strip()
    if zeitraum == "frei":
        if not von or not bis:
            raise Fehler(t_installation("mw_frei_braucht"))
        a, b = tag("von", von), tag("bis", bis)
        if a > b:
            raise Fehler(t_installation("mw_von_nach_bis"))
    elif zeitraum in KALENDER:
        if bis:
            raise Fehler(t_installation("mw_bis_nur_frei"))
        if von:
            tag("von", von)
    elif von or bis:
        raise Fehler(t_installation("mw_von_bis_nur_frei"))
    if isinstance(vergleich, bool) or vergleich is None:
        kv = bool(vergleich)
    elif isinstance(vergleich, str) and vergleich in VERGLEICHE:
        kv = vergleich
    else:
        raise Fehler(t_installation("mw_vergleich_werte", werte=", ".join(VERGLEICHE)))
    return von, bis, kv


# ---------- Metadaten-Regel ----------
def _meta_pruefen(werte: dict) -> dict:
    out = {}
    for f, v in werte.items():
        if v is None:
            continue
        if f == "farbe":
            try:
                out[f] = farben.farbe_lesen(v)
            except ValueError as e:
                raise Fehler(str(e))
            if out[f] is None:
                del out[f]   # "auto" ist für Agenten kein Wert: eine Farbe zurücknehmen kann nur der Nutzer
            continue
        if f == "art":
            if v not in ("momentwert", "zaehler"):
                raise Fehler(t_installation("mw_art_meta"))
            out[f] = v
            continue
        if f == "tags":
            if not isinstance(v, list) or len(v) > 30 or any(not isinstance(x, str) or not 0 < len(x.strip()) <= 60 for x in v):
                raise Fehler(t_installation("mw_tags"))
            out[f] = [x.strip() for x in v]
        else:
            v = str(v).strip()
            if len(v) > META_GRENZE[f] or (f == "name" and not v):
                raise Fehler(t_installation("mw_name_laenge" if f == "name" else "mw_feld_laenge", feld=f, max=META_GRENZE[f]))
            out[f] = v
    return out


def _meta_setzen(c, reihe_id: int, werte: dict) -> dict:
    """Setzt nur Felder, die der Nutzer nie gesetzt hat und die leer, automatisch vorbelegt oder schon von einem Agenten
    gesetzt sind. Muss in einer Transaktion laufen (FOR UPDATE)."""
    row = c.execute("SELECT name, einheit, beschreibung, raum, tags, farbe, art, topic, feld, meta_auto, meta_manuell, meta_agent "
                    "FROM reihe WHERE id=%s FOR UPDATE", (reihe_id,)).fetchone()
    if not row:
        raise Fehler(t_installation("mw_reihe_nicht_gefunden", reihe_id=reihe_id))
    aktuell = dict(zip(META_FELDER, row[:7]))
    topic, feld, auto, manuell, agent = row[7], row[8], set(row[9]), set(row[10]), set(row[11])
    gesetzt, abgelehnt, gleich = {}, {}, []
    for f, v in werte.items():
        if f in manuell:
            abgelehnt[f] = t_installation("mw_abgelehnt_manuell")
            continue
        # Art: hat sie der Nutzer nie gewählt, darf ein Agent sie setzen (Standard momentwert gilt als nicht gewählt)
        leer = aktuell[f] == standardname(topic, feld) if f == "name" else True if f == "art" else not aktuell[f]
        if not (leer or f in auto or f in agent):
            abgelehnt[f] = t_installation("mw_abgelehnt_belegt")
            continue
        if aktuell[f] == v:
            gleich.append(f)
            continue
        gesetzt[f] = v
    if gesetzt:
        auto2 = sorted(auto - set(gesetzt))
        c.execute(f"UPDATE reihe SET {', '.join(f + '=%s' for f in gesetzt)}, meta_auto=%s, meta_agent=%s, "
                  "meta_quelle = CASE WHEN cardinality(%s::text[]) = 0 THEN '' ELSE meta_quelle END WHERE id=%s",
                  (*gesetzt.values(), auto2, sorted(agent | set(gesetzt)), auto2, reihe_id))
    return {"gesetzt": gesetzt, "unveraendert": gleich, "abgelehnt": abgelehnt}


# ---------- Werkzeuge (Logik) ----------
def _topics_durchsuchen(c, text, praefix, broker_id, nur_neu_seit, limit, quelle_name=""):
    b = _broker(c, broker_id, quelle_name)
    topics, quelle = _baum(c, b, _ha_topic(b, praefix or ""))
    worte = [w for w in (text or "").lower().split() if w]
    if worte:
        def text_von(t):
            info = t.get("info") or {}
            return " ".join([t["topic"], *(t.get("felder") or {}).keys(), *(str(v) for v in info.values())]).lower()
        topics = [t for t in topics if all(w in text_von(t) for w in worte)]
    if nur_neu_seit:
        seit = zeit_lesen(nur_neu_seit)
        topics = [t for t in topics if t.get("erstmals") and datetime.fromisoformat(t["erstmals"]) >= seit]
        topics.sort(key=lambda t: t["erstmals"], reverse=True)
    limit = max(1, min(int(limit), 500))
    aufz = _aufzeichnungen(c, b[0])
    return {"zeitzone": ZONE, "broker": _quelle_info(b), "quelle": quelle,
            "anzahl_treffer": len(topics), "anzahl": min(len(topics), limit),
            "topics": [_eintrag(t, aufz) for t in topics[:limit]],
            "hinweis": t_installation("mw_hinweis_aufzeichnen",
                                      regel=t_installation("mw_namensregel_http" if b[3] == "http" else
                                                           "mw_namensregel_ha" if b[3] == "ha" else "mw_namensregel")
                                      + (t_installation("mw_stand_db") if quelle == "datenbank" else ""))}


def _aufzeichnung_starten(c, agent, topic, zweck, feld, art, typ, broker_id, meta, quelle_name=""):
    von, zweck, topic = _agent(agent), _zweck(zweck), _topic(topic)
    feld = (feld or "").strip()
    if not FELD.match(feld):
        raise Fehler(t_installation("mw_feld_pfad"))
    if art not in ("momentwert", "zaehler"):
        raise Fehler(t_installation("mw_art_kurz"))
    if typ not in ("auto", "zahl", "zustand"):
        raise Fehler(t_installation("mw_typ_werte"))
    meta = _meta_pruefen(meta)
    b = _broker(c, broker_id, quelle_name)
    topic = _ha_topic(b, topic)
    if b[3] == "http":
        if feld:
            raise Fehler(t_installation("mw_http_feld"))
        if not HTTP_NAME.match(topic):
            raise Fehler(t_installation("mw_http_name"))
    hinweise = []
    baum, _ = _baum(c, b, topic)
    t = next((x for x in baum if x["topic"] == topic), None)
    if t is None:
        hinweise.append(t_installation("mw_topic_unbekannt" if b[3] != "http" else "mw_name_unbekannt"))
    elif t["typ"] == "json" and not feld:
        raise Fehler(t_installation("mw_json_feld", felder=", ".join(sorted((t.get("felder") or {}).keys()))))
    elif t["typ"] == "text" and not feld:
        attr = sorted((t.get("felder") or {}).keys())
        raise Fehler(t_installation("mw_text_nicht", wert=repr(t["wert"][:60]))
                     + (t_installation("mw_attribute_als_feld", felder=", ".join(attr[:40])) if attr and b[3] == "ha" else ""))
    elif feld and t.get("felder") is not None and feld not in t["felder"]:
        hinweise.append(t_installation("mw_feld_fehlt"))
    with c.transaction():
        alt = c.execute("SELECT id, angelegt_von, zweck, aktiv FROM auswahl WHERE broker_id=%s AND muster=%s AND feld=%s",
                        (b[0], topic, feld)).fetchone()
        if alt:
            aid, neu = alt[0], False
            if alt[1] != von:
                hinweise.append(t_installation("mw_schon_aufgezeichnet", von=alt[1]))
            if not alt[3]:
                hinweise.append(t_installation("mw_pausiert"))
        else:
            aid = c.execute("INSERT INTO auswahl (broker_id, muster, feld, typ, art, angelegt_von, zweck) "
                            "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id", (b[0], topic, feld, typ, art, von, zweck)).fetchone()[0]
            neu = True
        r = c.execute("INSERT INTO reihe (broker_id, auswahl_id, topic, feld, typ, art, name, angelegt_von, zweck) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (broker_id, topic, feld) "
                      "DO UPDATE SET auswahl_id = COALESCE(reihe.auswahl_id, EXCLUDED.auswahl_id) "
                      "RETURNING id, angelegt_von, art",
                      (b[0], aid, topic, feld, typ, art, standardname(topic, feld), von, zweck)).fetchone()
        if r[2] != art:   # Reihe gibt es schon mit anderer Art: setzen wie metadaten_setzen (nie gegen die Wahl des Nutzers)
            meta = {**(meta or {}), "art": art}
        m = _meta_setzen(c, r[0], meta) if meta else None
        if m and "art" in m["abgelehnt"]:
            hinweise.append(t_installation("mw_art_bleibt", art=r[2]))
        if neu:
            _ereignis(c, "agent_aufzeichnung", t_installation("mw_ev_start", von=von, name=standardname(topic, feld), zweck=zweck), b[0])
    if m and "art" in m["gesetzt"]:
        _art_nachziehen(r[0])
    return {"auswahl_id": aid, "reihe_id": r[0], "neu": neu, "angelegt_von": von if neu else alt[1],
            "aktiv": True if neu else alt[3], "broker": _quelle_info(b), "metadaten": m, "hinweise": hinweise,
            "naechste_schritte": t_installation("mw_naechste_schritte")}


def _aufzeichnung_beenden(c, agent, auswahl_id, topic, feld, broker_id, quelle_name=""):
    von = _agent(agent)
    if auswahl_id:
        a = c.execute("SELECT id, broker_id, muster, feld, angelegt_von FROM auswahl WHERE id=%s", (auswahl_id,)).fetchone()
    else:
        b = _broker(c, broker_id, quelle_name)
        a = c.execute("SELECT id, broker_id, muster, feld, angelegt_von FROM auswahl WHERE broker_id=%s AND muster=%s AND feld=%s",
                      (b[0], _topic(_ha_topic(b, topic)), (feld or "").strip())).fetchone()
    if not a:
        raise Fehler(t_installation("mw_keine_aufzeichnung"))
    if a[4] != von:
        raise Fehler(t_installation("mw_fremde_aufzeichnung", von=a[4]))
    with c.transaction():
        if c.execute("DELETE FROM auswahl WHERE id=%s AND angelegt_von=%s RETURNING id", (a[0], von)).fetchone() is None:
            raise Fehler(t_installation("mw_nicht_beendet"))
        _ereignis(c, "agent_aufzeichnung_beendet", t_installation("mw_ev_ende", von=von, name=standardname(a[2], a[3])), a[1])
    reihen = [r[0] for r in c.execute("SELECT id FROM reihe WHERE broker_id=%s AND topic=%s AND feld=%s", (a[1], a[2], a[3]))]
    return {"beendet": True, "auswahl_id": a[0], "reihe_ids": reihen,
            "hinweis": t_installation("mw_beendet_hinweis")}


def _kennzahlen_lesen(c, kennzahlen) -> list[int]:
    ids = list(dict.fromkeys(int(x) for x in (kennzahlen or [])))
    if len(ids) > KENNZAHLEN_MAX:
        raise Fehler(t_installation("mw_kennzahlen_max", max=KENNZAHLEN_MAX))
    if ids:
        da = {r[0] for r in c.execute("SELECT id FROM reihe WHERE id = ANY(%s)", (ids,))}
        if [i for i in ids if i not in da]:
            raise Fehler(t_installation("mw_kennzahlen_fehlen", ids=[i for i in ids if i not in da]))
    return ids


def _layout_mit_kennzahlen(layout: dict, ids: list[int]) -> dict:
    """Ergänzt die Kennzahlen des Dashboards um ids (Reihenfolge bleibt, nichts Vorhandenes entfällt). Ohne bisherige Wahl
    zeigt das Dashboard sonst die ersten vier Reihen; mit der ersten Ergänzung gilt nur noch die Auswahl."""
    bisher = [str(x) for x in layout.get("kennzahlen", []) if isinstance(x, (str, int))] if isinstance(layout.get("kennzahlen"), list) else []
    neu = bisher + [str(i) for i in ids if str(i) not in bisher]
    if len(neu) > KENNZAHLEN_MAX:
        raise Fehler(t_installation("mw_dashboard_kennzahlen_max", max=KENNZAHLEN_MAX))
    return {**layout, "kennzahlen": neu}


def _art_nachziehen(reihe_id: int) -> None:
    """Art geändert: Zuwächse der vorhandenen Werte und Kennzahlen nachziehen. Das ist abgeleitete Rechnung ohne
    Eingabe des Agenten und läuft daher über die Verbindung der App (die Agenten-Rolle schreibt nie Messwerte)."""
    from . import kosten
    kosten.art_geaendert(reihe_id, db.verbinden, warten=True)


def _metadaten_setzen(c, agent, reihe_id, werte, kennzahlen=None):
    von = _agent(agent)
    werte = _meta_pruefen(werte) if any(v is not None for v in werte.values()) or kennzahlen is None else {}
    if not werte and kennzahlen is None:
        raise Fehler(t_installation("mw_mindestens_feld"))
    with c.transaction():
        ids = _kennzahlen_lesen(c, kennzahlen) if kennzahlen is not None else []
        erg = _meta_setzen(c, reihe_id, werte) if werte else {"gesetzt": [], "unveraendert": [], "abgelehnt": {}}
        if erg["gesetzt"]:
            _ereignis(c, "agent_metadaten", t_installation("mw_ev_meta", von=von, felder=", ".join(erg["gesetzt"]), reihe_id=reihe_id))
        if ids:
            # Kennzahlen kommen in das eigene Dashboard des Agenten (Standardname wie bei diagramm_anlegen)
            name = f"Agent {von[6:]}"
            d = c.execute("SELECT id, layout FROM dashboard WHERE name=%s AND angelegt_von=%s ORDER BY id LIMIT 1 FOR UPDATE", (name, von)).fetchone()
            if not d:
                d = c.execute("INSERT INTO dashboard (name, layout, angelegt_von, zweck) VALUES (%s,%s,%s,%s) RETURNING id, layout",
                              (name, Jsonb({"kacheln": []}), von, t_installation("mw_zweck_kennzahlen"))).fetchone()
            layout = _layout_mit_kennzahlen(d[1] if isinstance(d[1], dict) else {}, ids)
            c.execute("UPDATE dashboard SET layout=%s, geaendert=now() WHERE id=%s", (Jsonb(layout), d[0]))
            _ereignis(c, "agent_kennzahlen", t_installation("mw_ev_kennzahlen", von=von, ids=ids, name=name))
            erg = {**erg, "kennzahlen": {"dashboard_id": d[0], "reihen": layout["kennzahlen"]}}
    if "art" in erg["gesetzt"]:
        _art_nachziehen(reihe_id)
    return {"reihe_id": reihe_id, **erg}


def _kachel_pruefen(k: dict, reihen_ok: set[str]) -> None:
    """Strenges Format einer Kachel (wie web/src/types.ts), damit ein Agent kein Dashboard kaputtschreibt."""
    erlaubt = {"id", "titel", "reihen", "vergleich", "breit", "angelegtVon", "zweck"}   # vergleich: bool oder fest vortag … vorjahr
    if set(k) - erlaubt or not isinstance(k.get("id"), str) or not isinstance(k.get("titel"), str):
        raise Fehler(t_installation("mw_kachel_format"))
    if not isinstance(k["reihen"], list) or not 1 <= len(k["reihen"]) <= REIHEN_JE_DIAGRAMM:
        raise Fehler(t_installation("mw_reihen_je_diagramm", max=REIHEN_JE_DIAGRAMM))
    for r in k["reihen"]:
        if set(r) != {"reiheId", "farbe", "achse", "glatt"} or r["reiheId"] not in reihen_ok \
                or not (re.fullmatch(r"var\(--diagramm-[1-8]\)", r["farbe"]) or r["farbe"] in farben.PALETTE.values()) or r["achse"] not in ("auto", "links", "rechts") \
                or not isinstance(r["glatt"], bool):
            raise Fehler(t_installation("mw_reihen_eintrag"))
    if not (isinstance(k["vergleich"], bool) or k["vergleich"] in VERGLEICHE) or not isinstance(k["breit"], bool):
        raise Fehler(t_installation("mw_kachel_format"))


def _diagramm_anlegen(c, agent, zweck, titel, reihen, dashboard_id, dashboard_name, zeitraum, vergleich, farben_wahl=None, kennzahlen=None, ab="", bis=""):
    von, zweck = _agent(agent), _zweck(zweck)
    titel = (titel or "").strip()
    if not 1 <= len(titel) <= 80:
        raise Fehler(t_installation("mw_titel"))
    ab, bis, kachel_vergleich = _ansicht(zeitraum, ab, bis, vergleich)   # ab/bis: Datum (von heißt hier der Agent)
    ansicht = (zeitraum, ab, bis, kachel_vergleich if isinstance(kachel_vergleich, str) else "")   # für den Link
    ids = list(dict.fromkeys(int(x) for x in (reihen or [])))
    if not 1 <= len(ids) <= REIHEN_JE_DIAGRAMM:
        raise Fehler(t_installation("mw_reihen_ids", max=REIHEN_JE_DIAGRAMM))
    info = {r[0]: r[1:] for r in c.execute("SELECT id, name, einheit FROM reihe WHERE id = ANY(%s)", (ids,))}
    fehlt = [i for i in ids if i not in info]
    if fehlt:
        raise Fehler(t_installation("mw_reihen_fehlen", ids=fehlt))
    # Achsen nach Einheit: erste Einheit links, zweite rechts; mehr als zwei Einheiten passen nicht in ein Diagramm
    einheiten = list(dict.fromkeys(info[i][1] for i in ids))
    if len(einheiten) > 2:
        raise Fehler(t_installation("mw_einheiten", einheiten=", ".join(e or t_installation("mw_ohne") for e in einheiten)))
    achse = {e: ("links", "rechts")[n] for n, e in enumerate(einheiten)}
    wahl = list(farben_wahl or [])
    if len(wahl) > len(ids):
        raise Fehler(t_installation("mw_farben_max"))
    try:
        farb_je_reihe = {i: farben.farbe_lesen(f) for i, f in zip(ids, wahl)}
    except ValueError as e:
        raise Fehler(str(e))
    kachel = {"id": "a" + secrets.token_hex(4), "titel": titel, "vergleich": kachel_vergleich, "breit": len(ids) > 2,
              "reihen": [{"reiheId": str(i), "farbe": f"var(--diagramm-{n % 8 + 1})", "achse": achse[info[i][1]], "glatt": False}
                         for n, i in enumerate(ids)],
              "angelegtVon": von, "zweck": zweck}
    _kachel_pruefen(kachel, {str(i) for i in ids})
    with c.transaction():
        if dashboard_id:
            d = c.execute("SELECT id, name, layout, angelegt_von FROM dashboard WHERE id=%s FOR UPDATE", (dashboard_id,)).fetchone()
            if not d:
                raise Fehler(t_installation("mw_dashboard_nicht_gefunden", dashboard_id=dashboard_id))
        else:
            name = (dashboard_name or "").strip() or f"Agent {von[6:]}"
            if len(name) > 80:
                raise Fehler(t_installation("mw_dashboard_name_max"))
            d = c.execute("SELECT id, name, layout, angelegt_von FROM dashboard WHERE name=%s AND angelegt_von=%s "
                          "ORDER BY id LIMIT 1 FOR UPDATE", (name, von)).fetchone()
            if not d:
                d = c.execute("INSERT INTO dashboard (name, layout, angelegt_von, zweck) VALUES (%s,%s,%s,%s) "
                              "RETURNING id, name, layout, angelegt_von", (name, Jsonb({"kacheln": []}), von, zweck)).fetchone()
                _ereignis(c, "agent_dashboard", t_installation("mw_ev_dashboard", von=von, name=name, zweck=zweck))
        layout = d[2] if isinstance(d[2], dict) else {}
        kacheln = layout.get("kacheln", [])
        if not isinstance(kacheln, list):
            raise Fehler(t_installation("mw_layout_format"))
        gleich = next((k for k in kacheln if isinstance(k, dict) and k.get("angelegtVon") == von and k.get("titel") == titel
                       and sorted(x.get("reiheId") for x in k.get("reihen", []) if isinstance(x, dict)) == sorted(str(i) for i in ids)), None)
        if gleich:
            return {"neu": False, "dashboard_id": d[0], "dashboard": d[1], "kachel_id": gleich["id"],
                    "link": _link(d[0], *ansicht), "hinweis": t_installation("mw_diagramm_gibt_es")}
        if len(kacheln) >= KACHELN_MAX:
            raise Fehler(t_installation("mw_dashboard_voll", max=KACHELN_MAX))
        neu = {**layout, "kacheln": [*kacheln, kachel]}
        if kennzahlen:
            neu = _layout_mit_kennzahlen(neu, _kennzahlen_lesen(c, kennzahlen))
        if len(json.dumps(neu)) > LAYOUT_MAX:
            raise Fehler(t_installation("mw_layout_gross"))
        c.execute("UPDATE dashboard SET layout=%s, geaendert=now() WHERE id=%s", (Jsonb(neu), d[0]))
        _ereignis(c, "agent_diagramm", t_installation("mw_ev_diagramm", von=von, titel=titel, dashboard=d[1]))
        farb_erg = {}
        for i, f in farb_je_reihe.items():
            if f:
                e = _meta_setzen(c, i, {"farbe": f})
                farb_erg[str(i)] = "gesetzt" if e["gesetzt"] or e["unveraendert"] else e["abgelehnt"].get("farbe", "abgelehnt")
    return {"neu": True, **({"farben": farb_erg} if farb_erg else {}), "dashboard_id": d[0], "dashboard": d[1], "kachel_id": kachel["id"], "link": _link(d[0], *ansicht),
            "achsen": {(t_installation("mw_ohne_einheit") if e == "" else e): achse[e] for e in einheiten},
            "reihen": [{"reihe_id": i, "alias": info[i][0]} for i in ids],   # Alias = Anzeigename in der Legende
            "hinweis": t_installation("mw_diagramm_hinweis")}


# ---------- Werkzeuge (MCP-Beschreibungen) ----------
def topics_durchsuchen(text: str = "", praefix: str = "", broker_id: int = 0, nur_neu_seit: str = "",
                       limit: int = 100, quelle: str = "") -> dict:
    """Searches the topic tree of a source (everything that arrives, including topics that are not recorded). Sources are
    MQTT brokers, HTTP inputs (e.g. Loxone Miniserver; topics are the names that were sent) and Home Assistant (topics
    are entities as domain/object, fields are attributes, plus home_assistant with display name, area and unit).
    Per topic: last value, time, first seen, type (zahl, zustand, json, text), JSON fields with value, number of
    messages, and whether a series already records it (reihe_id). Filters: text (all words in the topic or field
    names), praefix (e.g. loxone/agent/), nur_neu_seit (ISO time, Berlin time without zone; only topics that first
    arrived since then). Choose the source with broker_id or quelle (name, e.g. Miniserver); with neither, the first
    active MQTT broker is used. Next: aufzeichnung_starten."""
    return _lauf(_topics_durchsuchen, text, praefix, broker_id, nur_neu_seit, limit, quelle)


def aufzeichnung_starten(agent: str, topic: str, zweck: str, feld: str = "", art: str = "momentwert",
                         typ: str = "auto", broker_id: int = 0, name: str | None = None, einheit: str | None = None,
                         beschreibung: str | None = None, raum: str | None = None,
                         tags: list[str] | None = None, quelle: str = "") -> dict:
    """Starts recording a single topic (for JSON, with feld, e.g. "temp"). Idempotent: if it is already recording,
    nothing changes and the existing reihe_id is returned. agent = your fixed short name (e.g. heating-analysis),
    zweck = what you need the values for (the user sees both). art: momentwert or zaehler (instant value or meter; a
    meter is a rising total value, consumption is derived from the increments; a daily meter with reset is detected;
    if the series already exists, art is set as in metadaten_setzen, never against the user's choice). Optional
    metadata as in metadaten_setzen. Values appear only with new messages (old retained values do not count). Naming
    rule for your own values: loxone/agent/<purpose>/<quantity>. Response: auswahl_id, reihe_id; continue with
    metadaten_setzen, diagramm_anlegen, later werte_abfragen and korrelieren. Source: broker_id or quelle (name); for
    an HTTP source, topic is the name that was sent (without feld); for Home Assistant, the entity (sensor.x or
    sensor/x), feld = attribute (e.g. current_temperature); unit and room come from Home Assistant."""
    meta = {"name": name, "einheit": einheit, "beschreibung": beschreibung, "raum": raum, "tags": tags}
    return _lauf(_aufzeichnung_starten, agent, topic, zweck, feld, art, typ, broker_id, meta, quelle)


def aufzeichnung_beenden(agent: str, auswahl_id: int = 0, topic: str = "", feld: str = "", broker_id: int = 0,
                         quelle: str = "") -> dict:
    """Ends a recording that you started yourself (same agent name): no new values any more. Stored values, series
    and charts stay; only the user can delete them. The tool rejects recordings of the user or of other agents.
    Identify the recording by auswahl_id (from aufzeichnung_starten) or by topic plus feld (source by broker_id or
    quelle)."""
    return _lauf(_aufzeichnung_beenden, agent, auswahl_id, topic, feld, broker_id, quelle)


def metadaten_setzen(agent: str, reihe_id: int, name: str | None = None, einheit: str | None = None,
                     beschreibung: str | None = None, raum: str | None = None, tags: list[str] | None = None,
                     farbe: str | None = None, kennzahlen: list[int] | None = None, art: str | None = None) -> dict:
    """Sets metadata of a series: name, einheit (unit, e.g. °C, %, W, kWh), beschreibung (description), raum (room or
    trade), tags, art (momentwert or zaehler: instant value or meter; a meter is a rising total value, consumption is
    derived from the increments; a daily meter that resets at midnight is detected; existing values are re-evaluated),
    farbe (line color in all charts, only from the palette: blau, orange, gruen, rosa, violett, gelb, tuerkis, oliv,
    dunkelblau, dunkelrot, dunkelgruen, dunkelviolett).
    Only the fields you give are set. A field that the user has set always stays unchanged; so does a field that is
    already filled but neither pre-filled automatically nor set by an agent. The response lists gesetzt, unveraendert
    and abgelehnt (with reason); give rejected suggestions to the user as text.
    kennzahlen (optional): series IDs to show as metric tiles at the top of your own dashboard (Agent <agent>) (at most
    8; existing ones stay, the user can change everything)."""
    return _lauf(_metadaten_setzen, agent, reihe_id,
                 {"name": name, "einheit": einheit, "beschreibung": beschreibung, "raum": raum, "tags": tags, "farbe": farbe,
                  "art": art}, kennzahlen)


def diagramm_anlegen(agent: str, zweck: str, titel: str, reihen: list[int], dashboard_id: int = 0,
                     dashboard_name: str = "", zeitraum: str = "24h", vergleich: bool | str = False,
                     farben: list[str] | None = None, kennzahlen: list[int] | None = None, von: str = "", bis: str = "") -> dict:
    """Creates a chart (tile) with 1 to 8 series so that the user can see the values. Without dashboard_id it goes
    into your own dashboard (dashboard_name, default "Agent <agent>"; created if needed and reused).
    Axes by unit: the first unit goes left, the second right; more than two units per chart are rejected.
    zeitraum (what the link opens): rolling up to now 1h, 6h, 24h, 7d, 30d, 365d; calendar tag, woche (from Monday),
    monat, jahr (current period; with von = YYYY-MM-DD, the period that contains this date); frei with von and bis
    (YYYY-MM-DD, both days inclusive). Boundaries use the installation's time zone. Resolution is automatic: up to
    2 days raw values, up to 62 days hourly metrics, beyond that daily metrics with a minimum-to-maximum band.
    vergleich (comparison): false (none), true (against the comparison chosen in the dashboard, default previous day)
    or fixed vortag, vorwoche, vormonat, vorjahr (previous day, week, month, year; same calendar position, dashed on
    the same axis; the link also sets the metrics to it). Idempotent for the same title and the same series. Existing
    charts stay untouched. The response contains link: give this link to the user.
    farben (optional): line color per series, in the same order as reihen, only from the palette (name, empty =
    automatic). The color applies to the series in all charts; a color that the user chose stays (response: farben).
    kennzahlen (optional): series IDs to show additionally as metric tiles at the top of the same dashboard (at most 8
    per dashboard)."""
    return _lauf(_diagramm_anlegen, agent, zweck, titel, reihen, dashboard_id, dashboard_name, zeitraum, vergleich, farben, kennzahlen, von, bis)


async def auf_topic_warten(topic: str = "", praefix: str = "", sekunden: int = 60, broker_id: int = 0,
                           seit: str = "", quelle: str = "") -> dict:
    """Waits for a limited time (default 60 s, at most 300 s) until a topic appears at the broker or a name appears at
    the HTTP input (source by broker_id or quelle), e.g. after a virtual output was created.
    topic: exactly this topic (returns immediately if it is already there).
    praefix: a topic below it that first arrived since `seit` (default: time of the call). Response: gefunden, topics
    (as in topics_durchsuchen), gewartet_sekunden. Not found means: no message yet; check the send interval."""
    from .mcp_server import _limiter
    if bool(topic.strip()) == bool(praefix.strip()):
        return {"fehler": t_installation("mw_warten_genau")}
    if _wartende["n"] >= WARTENDE_MAX:
        return {"fehler": t_installation("mw_warten_viele", max=WARTENDE_MAX)}
    try:
        grenze = max(1, min(int(sekunden), WARTEN_MAX))
        ab = zeit_lesen(seit) if seit else datetime.now(timezone.utc)
    except (Eingabefehler, ValueError) as e:
        return {"fehler": str(e)}
    _wartende["n"] += 1
    start = time.monotonic()
    quelle_name = quelle

    def suchen():
        with _verbinden() as c:
            b = _broker(c, broker_id, quelle_name)
            gesucht = _ha_topic(b, topic)
            baum, herkunft = _baum(c, b, gesucht or _ha_topic(b, praefix.strip()))
            if gesucht:
                treffer = [t for t in baum if t["topic"] == gesucht]
            else:
                treffer = [t for t in baum if t.get("erstmals") and datetime.fromisoformat(t["erstmals"]) >= ab]
            return b, treffer, herkunft, (_aufzeichnungen(c, b[0]) if treffer else {})

    try:
        while True:
            try:
                b, treffer, herkunft, aufz = await anyio.to_thread.run_sync(suchen, limiter=_limiter())
            except Fehler as e:
                return {"fehler": str(e)}
            except psycopg.Error as e:
                return {"fehler": t_installation("mw_db_fehler", typ=type(e).__name__)}
            except RuntimeError as e:
                return {"fehler": str(e)}
            gewartet = round(time.monotonic() - start, 1)
            if treffer or gewartet >= grenze:
                return {"zeitzone": ZONE, "gefunden": bool(treffer), "broker": _quelle_info(b),
                        "quelle": herkunft, "gewartet_sekunden": gewartet, "seit": None if topic.strip() else berlin(ab),
                        "topics": [_eintrag(t, aufz) for t in treffer[:50]]}
            await anyio.sleep(1.0)
    finally:
        _wartende["n"] -= 1


WERKZEUGE = (topics_durchsuchen, aufzeichnung_starten, aufzeichnung_beenden, metadaten_setzen, diagramm_anlegen)
WERKZEUGE_ASYNC = (auf_topic_warten,)
