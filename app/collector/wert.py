"""Werttypen: Zahl, Schaltzustand, JSON-Felder. Reiner Text wird verworfen."""
import json
import math
import re

ZUSTAND = {"on": 1.0, "off": 0.0, "true": 1.0, "false": 0.0, "ein": 1.0, "aus": 0.0, "an": 1.0}
_ZAHL = re.compile(r"^[+-]?(\d+([.,]\d+)?|[.,]\d+)([eE][+-]?\d+)?$")


def skalar(text: str, typ: str = "auto"):
    """-> (typ, wert) oder None (verworfen). typ: auto|zahl|zustand."""
    t = text.strip()
    if not t:
        return None
    low = t.lower()
    if low in ZUSTAND:
        return None if typ == "zahl" else ("zustand", ZUSTAND[low])
    if _ZAHL.match(t):
        w = float(t.replace(",", "."))
        if not math.isfinite(w):
            return None
        if typ == "zustand":
            return ("zustand", w) if w in (0.0, 1.0) else None
        return ("zahl", w) if typ != "zustand" else None
    return None


def blatt(v, typ: str = "auto"):
    """Ein JSON-Blatt (bool, Zahl, Text) auswerten."""
    if isinstance(v, bool):
        return None if typ == "zahl" else ("zustand", 1.0 if v else 0.0)
    if isinstance(v, (int, float)):
        return skalar(repr(v), typ)
    if isinstance(v, str):
        return skalar(v, typ)
    return None


def json_felder(payload: str, grenze: int = 80) -> dict | None:
    """Alle Blätter einer JSON-Nachricht als {pfad: wert} (verschachtelt mit Punkt-Pfad, z. B. a.b.0), höchstens
    grenze Blätter; None, wenn kein JSON-Objekt/-Array."""
    p = payload.lstrip()
    if not p or p[0] not in "{[":
        return None
    try:
        daten = json.loads(p)
    except ValueError:
        return None
    ergebnis: dict = {}

    def gehe(x, pfad):
        if len(ergebnis) >= grenze:
            return
        if isinstance(x, dict):
            for k, v in x.items():
                gehe(v, f"{pfad}.{k}" if pfad else str(k))
        elif isinstance(x, list):
            for i, v in enumerate(x):
                gehe(v, f"{pfad}.{i}" if pfad else str(i))
        else:
            ergebnis[pfad] = x

    gehe(daten, "")
    return ergebnis


def zaehler_schritt(zustand: dict, zeit, wert: float, max_sprung: float | None = None) -> tuple[list[tuple], int]:
    """Plausibilitätsprüfung eines Zählers. zustand: {"vor": letzter angenommener Wert, "verdacht": (zeit, wert) | None},
    wird hier fortgeschrieben. Liefert ([(zeit, wert, delta), ...] zum Speichern, Anzahl verworfener Werte).

    Ein Rücksprung (Wert kleiner als vorher) oder ein Sprung größer als max_sprung wird nicht sofort übernommen, sondern
    bis zum nächsten Wert zurückgehalten. Liegt der nächste Wert näher am Verdachtswert als am alten Stand, war es eine
    echte Rücksetzung (Tageszähler um Mitternacht, Zählertausch) oder ein echter Sprung: der Verdachtswert wird mit
    seiner Zeit gespeichert. Kehrt der Zähler auf den alten Stand zurück, war es ein Ausreißer: verworfen.
    Delta einer Rücksetzung: Neustart bei etwa null (Verdachtswert höchstens halb so groß wie vorher) zählt den Wert
    selbst als Verbrauch, ein Pegelversatz nach unten zählt nichts (nie Scheinverbrauch)."""
    raus, verworfen = [], 0
    vor = zustand.get("vor")
    verdacht = zustand.get("verdacht")
    if verdacht is not None and vor is not None:
        zustand["verdacht"] = None
        vz, vw = verdacht
        if abs(wert - vw) < abs(wert - vor):          # bleibt beim Verdachtswert: übernehmen
            if vw < vor:
                d = vw if vw <= abs(vor) / 2 else 0.0
            else:
                d = vw - vor
            raus.append((vz, vw, d))
            vor = zustand["vor"] = vw
        else:                                          # zurück auf den alten Stand: Ausreißer
            verworfen += 1
    if vor is None:
        zustand["vor"] = wert
        raus.append((zeit, wert, None))
        return raus, verworfen
    if wert < vor or (max_sprung is not None and max_sprung > 0 and wert - vor > max_sprung):
        zustand["verdacht"] = (zeit, wert)
        return raus, verworfen
    raus.append((zeit, wert, wert - vor))
    zustand["vor"] = wert
    return raus, verworfen


def auswerten(payload: str, feld: str, typ: str = "auto"):
    """-> (typ, wert) oder None. feld leer = ganze Nachricht ist der Wert."""
    if not feld:
        return skalar(payload, typ)
    felder = json_felder(payload, grenze=10_000)
    if felder is None or feld not in felder:
        return None
    return blatt(felder[feld], typ)


def passt(muster: str, topic: str) -> bool:
    """MQTT-Muster mit + (eine Ebene) und # (Rest, nur am Ende)."""
    m, t = muster.split("/"), topic.split("/")
    if t[0].startswith("$") and m[0] in ("#", "+"):
        return False
    for i, teil in enumerate(m):
        if teil == "#":
            return i == len(m) - 1
        if i >= len(t):
            return False
        if teil != "+" and teil != t[i]:
            return False
    return len(m) == len(t)


def ist_muster(muster: str) -> bool:
    return "+" in muster or "#" in muster
