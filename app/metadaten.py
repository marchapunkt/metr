"""Metadaten automatisch vorbelegen: Einheit, Beschreibung und (nur bei Discovery) Name.
Quelle A: Home-Assistant-Discovery (homeassistant/<komponente>/<objekt>/config) oder eine Home-Assistant-Quelle
(typ 'ha', app/collector/ha.py: Name, Einheit, Beschreibung und Raum aus HA; meta_quelle 'homeassistant').
Quelle B: Ableitung aus Topic- und Feldname, nur eindeutige Fälle.
Es werden nur leere Felder gefüllt. Was der Nutzer je geändert hat (meta_manuell), bleibt tabu.
Gefüllte Felder stehen in reihe.meta_auto, die Quelle in reihe.meta_quelle ('discovery' oder 'ableitung')."""
import json
import re

FELDER = ("name", "einheit", "beschreibung", "raum")

_JF = re.compile(r"value_json\s*((?:\.\s*[A-Za-z_]\w*|\[\s*['\"][^'\"]+['\"]\s*\]|\[\s*\d+\s*\])+)")
_TEIL = re.compile(r"\.\s*([A-Za-z_]\w*)|\[\s*['\"]([^'\"]+)['\"]\s*\]|\[\s*(\d+)\s*\]")


def ha_feld(template) -> str | None:
    """Feldpfad aus value_template ('' = ganze Nachricht, None = nicht auswertbar)."""
    if not template or "value_json" not in template:
        return ""
    m = _JF.search(template)
    if not m:
        return None
    return ".".join(a or b or c for a, b, c in _TEIL.findall(m.group(1)))


def ha_lesen(topic: str, payload: str):
    """Discovery-Nachricht -> (state_topic, feld, {"einheit","name","beschreibung"}) oder None."""
    p = topic.split("/")
    if p[0] != "homeassistant" or p[-1] != "config" or not 4 <= len(p) <= 5:
        return None
    try:
        d = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(d, dict) or not isinstance(d.get("state_topic"), str):
        return None
    feld = ha_feld(d.get("value_template"))
    if feld is None:
        return None
    name = d.get("name") if isinstance(d.get("name"), str) else ""
    geraet = d.get("device") if isinstance(d.get("device"), dict) else {}
    gname = geraet.get("name") if isinstance(geraet.get("name"), str) else ""
    einheit = d.get("unit_of_measurement") if isinstance(d.get("unit_of_measurement"), str) else ""
    beschr = f"{name} ({gname})" if name and gname else name
    return d["state_topic"], feld, {"einheit": einheit.strip(), "name": name.strip(), "beschreibung": beschr.strip()}


# --- Quelle B ---
# Je Wortteil eine Einheit (Temperatur auch als Endung, z. B. curflowtemp; die übrigen nur als ganzes Wort). Nur eindeutige Fälle; Druck, Status und Pumpe bleiben leer.
_EINHEIT = (
    (re.compile(r"(temp|temperatur|temperature)$"), "°C"),
    (re.compile(r"^(feuchte|feuchtigkeit|humidity)$"), "%"),
    (re.compile(r"^(leistung|power|watt)$"), "W"),
    (re.compile(r"^(energie|energy)$"), "kWh"),
)


def _teile(s: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", s.lower()) if t]


def einheit_ableiten(topic: str, feld: str) -> str:
    schluessel = feld.split(".")[-1] if feld else topic.split("/")[-1]
    treffer = set()
    for t in _teile(schluessel):
        for muster, einheit in _EINHEIT:
            if muster.search(t):
                treffer.add(einheit)
    return treffer.pop() if len(treffer) == 1 else ""


def beschreibung_ableiten(topic: str, feld: str) -> str:
    pfad = " / ".join(s.replace("_", " ") for s in topic.split("/") if s)
    return f"{pfad} · Feld {feld.replace('.', ' › ')}" if feld else pfad


def vorschlag(topic: str, feld: str, ha: dict | None) -> tuple[dict, str]:
    """-> ({feld: wert}, quelle). Nur nicht-leere Werte."""
    ha = ha or {}
    erg = {k: v for k, v in ha.items() if k in FELDER and v}
    quelle = (ha.get("quelle") or "discovery") if erg else "ableitung"
    if "einheit" not in erg:
        e = einheit_ableiten(topic, feld)
        if e:
            erg["einheit"] = e
    if "beschreibung" not in erg:
        erg["beschreibung"] = beschreibung_ableiten(topic, feld)
    return erg, quelle


def standardname(topic: str, feld: str) -> str:
    return f"{topic} · {feld}" if feld else topic


def nachfuellen(c, ha: dict | None = None) -> int:
    """Füllt leere Felder aller Reihen; idempotent. ha: {(broker_id, state_topic, feld): meta}.
    Gibt die Zahl geänderter Reihen zurück."""
    ha = ha or {}
    rows = c.execute(
        "SELECT id, broker_id, topic, feld, name, einheit, beschreibung, meta_auto, meta_manuell, meta_quelle, raum FROM reihe "
        "WHERE einheit='' OR beschreibung='' OR name = topic OR name = topic || ' · ' || feld "
        "OR (raum='' AND broker_id IN (SELECT id FROM broker WHERE typ='ha'))").fetchall()
    n = 0
    for rid, bid, topic, feld, name, einheit, beschr, auto, manuell, quelle, raum in rows:
        aktuell = {"name": name, "einheit": einheit, "beschreibung": beschr, "raum": raum}
        v, q = vorschlag(topic, feld, ha.get((bid, topic, feld)))
        neu = {}
        for k, wert in v.items():
            if k in manuell:
                continue
            leer = (aktuell[k] == standardname(topic, feld)) if k == "name" else not aktuell[k]
            if leer and wert != aktuell[k]:
                neu[k] = wert
        if not neu:
            continue
        auto2 = sorted(set(auto) | set(neu))
        quelle2 = q if q != "ableitung" and any(ha.get((bid, topic, feld), {}).get(k) == w for k, w in neu.items()) else (quelle or "ableitung")
        c.execute(f"UPDATE reihe SET {', '.join(k + '=%s' for k in neu)}, meta_auto=%s, meta_quelle=%s WHERE id=%s",
                  (*neu.values(), auto2, quelle2, rid))
        n += 1
    return n
