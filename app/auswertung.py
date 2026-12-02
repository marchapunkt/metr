"""Auswertung: Werte abfragen, Korrelation mit Versatz, Zeitraumvergleich, Auffälligkeiten.

Nur lesend (Verbindung über die Rolle `leser`). Zeiten nach außen immer in Berliner Zeit.
"""
from __future__ import annotations

import bisect
import calendar
import math
import statistics
from datetime import date, datetime, timedelta, timezone

from .texte import t as T
from .zeit import BERLIN, ZONE, berlin

MAX_ROH = 5000          # höchstens so viele Zeilen je Reihe in einer Antwort
VERDICHTET = {"5min": timedelta(minutes=5), "15min": timedelta(minutes=15)}   # feste Takte für werte_abfragen
MIN_PUNKTE = 10         # darunter keine Korrelation
TAKT = {"5min": (timedelta(minutes=5), 72), "1h": (timedelta(hours=1), 6)}  # Takt, Versatz-Schritte (±6 h)
Z_SCHWELLE = 3.5
LUECKE_FAKTOR = 3       # Lücke erst ab diesem Vielfachen des üblichen längsten Abstands (95. Perzentil) der Reihe


class Eingabefehler(ValueError):
    pass


def zeit_lesen(text: str | datetime | None, standard: datetime | None = None) -> datetime:
    """ISO-Text lesen; ohne Zeitzone gilt Berliner Zeit."""
    if text is None or text == "":
        if standard is None:
            raise Eingabefehler(T("zeit_fehlt"))
        return standard
    if isinstance(text, datetime):
        dt = text
    else:
        try:
            dt = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
        except ValueError as e:
            raise Eingabefehler(T("zeit_unlesbar", text=repr(text))) from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BERLIN)
    return dt.astimezone(timezone.utc)


MAX_TAGE = 366


def zeitraum(von, bis, standard_stunden: int = 24) -> tuple[datetime, datetime]:
    jetzt = datetime.now(timezone.utc)
    b = zeit_lesen(bis, jetzt)
    v = zeit_lesen(von, b - timedelta(hours=standard_stunden))
    if v >= b:
        raise Eingabefehler(T("von_vor_bis"))
    if b - v > timedelta(days=MAX_TAGE):
        raise Eingabefehler(T("zeitraum_lang", n=MAX_TAGE))
    return v, b


# ---------- Metadaten ----------
META_SQL = """SELECT r.id, r.name, r.topic, r.feld, r.einheit, r.beschreibung, r.raum, r.tags, r.typ, r.art,
       r.broker_id, b.name AS broker, r.erstellt,
       (SELECT min(zeit) FROM messwert m WHERE m.reihe_id = r.id) AS erster,
       (SELECT max(zeit) FROM messwert m WHERE m.reihe_id = r.id) AS letzter,
       r.angelegt_von, r.zweck,
       b.typ AS quelle_typ
FROM reihe r LEFT JOIN broker b ON b.id = r.broker_id"""


def _meta(row) -> dict:
    return {"id": row[0], "name": row[1], "alias": row[1], "topic": row[2], "feld": row[3], "einheit": row[4],
            "beschreibung": row[5], "raum": row[6], "tags": list(row[7] or []), "typ": row[8], "art": row[9],
            "broker_id": row[10], "broker": row[11], "erstellt": berlin(row[12]),
            "erster_wert": berlin(row[13]), "letzter_wert": berlin(row[14]),
            "angelegt_von": row[15], "zweck": row[16],
            # Quelle: MQTT-Broker oder HTTP-Eingang (z. B. Loxone Miniserver); bei HTTP ist topic der gesendete Name.
            "quelle": row[11], "quelle_typ": row[17] or "mqtt"}


def reihe_meta(c, reihe_id: int) -> dict:
    row = c.execute(META_SQL + " WHERE r.id = %s", (reihe_id,)).fetchone()
    if not row:
        raise Eingabefehler(T("reihe_unbekannt", rid=reihe_id))
    return _meta(row)


def _like(t: str) -> str:
    """Suchtext für ILIKE; % und _ gelten als Zeichen, nicht als Platzhalter."""
    return "%" + t.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def reihen_suchen(c, text: str = "", raum: str = "", tag: str = "", limit: int = 50) -> dict:
    wo, p = [], []
    if text.strip():
        wo.append("(r.name ILIKE %s OR r.topic ILIKE %s OR r.beschreibung ILIKE %s OR r.feld ILIKE %s)")
        p += [_like(text)] * 4
    if raum.strip():
        wo.append("r.raum ILIKE %s")
        p.append(_like(raum))
    if tag.strip():
        wo.append("%s = ANY(r.tags)")
        p.append(tag.strip())
    sql = META_SQL + (" WHERE " + " AND ".join(wo) if wo else "") + " ORDER BY r.name, r.id LIMIT %s"
    rows = c.execute(sql, p + [max(1, min(int(limit), 200))]).fetchall()
    return {"zeitzone": ZONE, "anzahl": len(rows), "reihen": [_meta(r) for r in rows]}


# ---------- Werte ----------
def verdichten(c, reihe_id: int, v: datetime, b: datetime, breite: timedelta, zustand: bool = False) -> list[tuple]:
    """Werte je Zeitfenster der Breite `breite` im Zeitraum [v, b): (zeit, mittel, minimum, maximum, anzahl).
    mittel ist zeitgewichtet (der letzte Wert gilt bis zum nächsten, auch ein Wert vor dem Fenster bis zum ersten Wert
    darin; der letzte Wert gilt bis zum Fensterende, höchstens bis b und jetzt). Zustände (0/1): statt des Mittels der
    letzte Wert im Fenster, damit eine Treppe 0/1 bleibt."""
    start = "greatest(COALESCE(vorher_zeit, zeit), time_bucket(%(br)s::interval, zeit), %(v)s::timestamptz)"
    ende = "least(time_bucket(%(br)s::interval, zeit) + %(br)s::interval, %(b)s::timestamptz, greatest(now(), max(zeit)))"
    integral = (f"sum(COALESCE(vorher_wert, 0) * date_part('epoch', zeit - {start})) "
                f"+ last(wert, zeit) * date_part('epoch', {ende} - max(zeit))")
    abdeckung = f"sum(date_part('epoch', zeit - {start})) + date_part('epoch', {ende} - max(zeit))"
    mittel = "last(wert, zeit)" if zustand else f"COALESCE(({integral}) / NULLIF({abdeckung}, 0), last(wert, zeit))"
    return c.execute(f"SELECT time_bucket(%(br)s::interval, zeit) AS t, {mittel}, min(wert), max(wert), count(*) "
                     "FROM messwert WHERE reihe_id=%(r)s AND zeit>=%(v)s AND zeit<%(b)s GROUP BY t ORDER BY t",
                     {"br": breite, "r": reihe_id, "v": v, "b": b}).fetchall()


def _hinweis_neueste(gesamt: int, einheit: str) -> str:
    return T("hinweis_neueste", gesamt=gesamt, einheit=einheit, max=MAX_ROH)


# ---------- Vergleich in gleicher Kalenderlage (wie web/src/fenster.ts) ----------
VERGLEICH_EINHEIT = {"vortag": "tag", "vorwoche": "woche", "vormonat": "monat", "vorjahr": "jahr"}
ROH_TAGE = 90   # Rohwerte bleiben 90 Tage (schema.sql, add_retention_policy)


def kalender_verschieben(dt: datetime, einheit: str, n: int, klemmen: bool = True) -> datetime | None:
    """Dieselbe Wanduhrzeit n Tage, Wochen, Monate oder Jahre später (n < 0: früher) in der Zeitzone der Installation,
    sommerzeitfest. Monat und Jahr: ein Tag, den es im Zielmonat nicht gibt (31. gegen 30 Tage, 29.02.), wird mit
    klemmen der letzte Tag des Zielmonats, sonst None."""
    lok = dt.astimezone(BERLIN)
    if einheit in ("tag", "woche"):
        d = lok.date() + timedelta(days=n * (7 if einheit == "woche" else 1))
    else:
        j, m = lok.year + (n if einheit == "jahr" else 0), lok.month + (n if einheit == "monat" else 0)
        j, m = j + (m - 1) // 12, (m - 1) % 12 + 1
        letzter = calendar.monthrange(j, m)[1]
        if lok.day > letzter and not klemmen:
            return None
        d = date(j, m, min(lok.day, letzter))
    return datetime.combine(d, lok.time(), tzinfo=BERLIN).astimezone(timezone.utc)


def werte_abfragen(c, reihe_id: int, von=None, bis=None, aufloesung: str = "roh", punkte: int = 0, vergleich: str = "") -> dict:
    """Wie _werte; mit vergleich (vortag, vorwoche, vormonat, vorjahr) zusätzlich derselbe Zeitraum in gleicher
    Kalenderlage davor, gleiche Auflösung. Jeder Vergleichswert trägt seine echte Zeit und zeit_im_zeitraum (die
    Stelle im abgefragten Zeitraum; None, wenn der Tag dort fehlt, z. B. 31. gegen einen Monat mit 30 Tagen)."""
    erg = _werte(c, reihe_id, von, bis, aufloesung, punkte)
    if not vergleich:
        return erg
    if vergleich not in VERGLEICH_EINHEIT:
        raise Eingabefehler(T("vergleich_werte", werte=", ".join(VERGLEICH_EINHEIT)))
    e = VERGLEICH_EINHEIT[vergleich]
    gv = kalender_verschieben(datetime.fromisoformat(erg["von"]), e, -1)
    gb = kalender_verschieben(datetime.fromisoformat(erg["bis"]), e, -1)
    g = _werte(c, reihe_id, gv, gb, aufloesung, punkte)
    for w in g["werte"]:
        z = kalender_verschieben(datetime.fromisoformat(w["zeit"]), e, 1, klemmen=False)
        w["zeit_im_zeitraum"] = berlin(z)
    teil = {"art": vergleich, "von": g["von"], "bis": g["bis"], "anzahl": g["anzahl"], "abgeschnitten": g["abgeschnitten"],
            "regel": T("vergleich_regel"), "werte": g["werte"]}
    if aufloesung not in ("stunde", "tag") and gv < datetime.now(timezone.utc) - timedelta(days=ROH_TAGE - 1):
        teil["hinweis"] = T("vergleich_roh_alt", tage=ROH_TAGE)
    erg["vergleich"] = teil
    return erg


def _werte(c, reihe_id: int, von=None, bis=None, aufloesung: str = "roh", punkte: int = 0) -> dict:
    """aufloesung roh, 5min, 15min, stunde oder tag; punkte (10 bis MAX_ROH) verdichtet den ganzen Zeitraum auf so
    viele Fenster. Mehr als MAX_ROH Zeilen: die neuesten MAX_ROH mit Hinweis (nie stillschweigend die ältesten)."""
    v, b = zeitraum(von, bis)
    meta = reihe_meta(c, reihe_id)
    hinweis, gesamt = "", None
    if punkte:
        if not (10 <= int(punkte) <= MAX_ROH):
            raise Eingabefehler(T("punkte_bereich", max=MAX_ROH))
        breite = max((b - v) / int(punkte), timedelta(seconds=1))
        rows = verdichten(c, reihe_id, v, b, breite, zustand=meta["typ"] == "zustand")
        werte = [{"zeit": berlin(r[0]), "wert": r[1], "minimum": r[2], "maximum": r[3], "anzahl": r[4]} for r in rows]
        return {"zeitzone": ZONE, "von": berlin(v), "bis": berlin(b), "aufloesung": "punkte",
                "fenster_sekunden": breite.total_seconds(), "reihe": meta, "anzahl": len(werte), "abgeschnitten": False,
                "hinweis": T("punkte_hinweis"), "werte": werte}
    if aufloesung == "roh":
        gesamt = c.execute("SELECT count(*) FROM messwert WHERE reihe_id=%s AND zeit>=%s AND zeit<%s",
                           (reihe_id, v, b)).fetchone()[0]
        rows = c.execute("SELECT zeit, wert FROM messwert WHERE reihe_id=%s AND zeit>=%s AND zeit<%s "
                         "ORDER BY zeit DESC LIMIT %s", (reihe_id, v, b, MAX_ROH)).fetchall()[::-1]
        werte = [{"zeit": berlin(z), "wert": w} for z, w in rows]
        if gesamt > MAX_ROH:
            hinweis = _hinweis_neueste(gesamt, "Rohwerte")
    elif aufloesung in VERDICHTET:
        schritt = VERDICHTET[aufloesung]
        v_eff = v
        if (b - v) / schritt > MAX_ROH:   # nur das neueste Stück rechnen, statt alles zu rechnen und wegzuwerfen
            v_eff = b - schritt * MAX_ROH
            hinweis = _hinweis_neueste(math.ceil((b - v) / schritt), f"{aufloesung}-Fenster")
        rows = verdichten(c, reihe_id, v_eff, b, schritt)
        werte = [{"zeit": berlin(r[0]), "mittel": r[1], "minimum": r[2], "maximum": r[3], "anzahl": r[4]} for r in rows]
    elif aufloesung in ("stunde", "tag"):
        tab = "kennzahl_stunde" if aufloesung == "stunde" else "kennzahl_tag"
        gesamt = c.execute(f"SELECT count(*) FROM {tab} WHERE reihe_id=%s AND bucket>=%s AND bucket<%s",
                           (reihe_id, v, b)).fetchone()[0]
        rows = c.execute(f"SELECT bucket, minimum, maximum, mittel, anzahl, verbrauch, mittel_werte FROM {tab} "
                         "WHERE reihe_id=%s AND bucket>=%s AND bucket<%s ORDER BY bucket DESC LIMIT %s",
                         (reihe_id, v, b, MAX_ROH)).fetchall()[::-1]
        werte = [{"zeit": berlin(r[0]), "minimum": r[1], "maximum": r[2], "mittel": r[3], "anzahl": r[4],
                  "verbrauch": r[5], "mittel_werte": r[6]} for r in rows]
        if gesamt > MAX_ROH:
            hinweis = _hinweis_neueste(gesamt, "Kennzahl-Zeilen")
    else:
        raise Eingabefehler(T("aufloesung_werte"))
    erg = {"zeitzone": ZONE, "von": berlin(v), "bis": berlin(b), "aufloesung": aufloesung,
           "reihe": meta, "anzahl": len(werte), "abgeschnitten": bool(hinweis), "werte": werte}
    if gesamt is not None:
        erg["anzahl_gesamt"] = gesamt
    if aufloesung != "roh":
        erg["mittel_regel"] = T("mittel_regel")
    if hinweis:
        erg["hinweis"] = hinweis
    return erg


# ---------- Korrelation ----------
def _gitter(c, reihe_id: int, v: datetime, b: datetime, takt: str) -> dict[int, float]:
    """Werte auf festem Gitter: Schlüssel = Gitterindex (Epoche / Takt)."""
    schritt = TAKT[takt][0]
    if takt == "5min":
        rows = [(r[0], r[1]) for r in verdichten(c, reihe_id, v, b, schritt)]
    else:
        rows = c.execute("SELECT bucket, mittel FROM kennzahl_stunde WHERE reihe_id=%s AND bucket>=%s "
                         "AND bucket<%s ORDER BY bucket", (reihe_id, v, b)).fetchall()
    s = int(schritt.total_seconds())
    return {int(t.timestamp()) // s: float(w) for t, w in rows if w is not None}


def pearson(paare: list[tuple[float, float]]) -> float | None:
    n = len(paare)
    if n < MIN_PUNKTE:
        return None
    ma = sum(a for a, _ in paare) / n
    mb = sum(b for _, b in paare) / n
    sab = sum((a - ma) * (b - mb) for a, b in paare)
    saa = sum((a - ma) ** 2 for a, _ in paare)
    sbb = sum((b - mb) ** 2 for _, b in paare)
    if saa <= 0 or sbb <= 0:
        return None
    return max(-1.0, min(1.0, sab / math.sqrt(saa * sbb)))


def korrelation_gitter(a: dict[int, float], b: dict[int, float], schritte: int, schritt_min: int) -> dict:
    """Versatz v>0: b(t+v) wird mit a(t) gepaart (b folgt a um v)."""
    erg = []
    for k in range(-schritte, schritte + 1):
        paare = [(w, b[t + k]) for t, w in a.items() if (t + k) in b]
        r = pearson(paare)
        erg.append({"versatz_minuten": k * schritt_min, "korrelation": None if r is None else round(r, 4),
                    "punkte": len(paare)})
    gueltig = [e for e in erg if e["korrelation"] is not None]
    null = next(e for e in erg if e["versatz_minuten"] == 0)
    bester = max(gueltig, key=lambda e: (abs(e["korrelation"]), -abs(e["versatz_minuten"]))) if gueltig else None
    return {"versatz_0": null, "bester_versatz": bester, "versaetze": erg}


def korrelieren(c, reihe_a: int, reihe_b: int, von=None, bis=None, takt: str = "5min") -> dict:
    if takt not in TAKT:
        raise Eingabefehler(T("takt_werte"))
    v, b = zeitraum(von, bis, standard_stunden=72 if takt == "5min" else 24 * 14)
    if takt == "5min" and b - v > timedelta(days=30):
        raise Eingabefehler(T("takt_5min_max"))
    ma, mb = reihe_meta(c, reihe_a), reihe_meta(c, reihe_b)
    schritt, schritte = TAKT[takt]
    smin = int(schritt.total_seconds() // 60)
    res = korrelation_gitter(_gitter(c, reihe_a, v, b, takt), _gitter(c, reihe_b, v, b, takt), schritte, smin)
    return {"zeitzone": ZONE, "von": berlin(v), "bis": berlin(b), "takt": takt,
            "max_versatz_minuten": schritte * smin,
            "versatz_regel": T("versatz_regel"),
            "reihe_a": ma, "reihe_b": mb, "korrelation_versatz_0": res["versatz_0"]["korrelation"],
            "punkte_versatz_0": res["versatz_0"]["punkte"], "bester_versatz": res["bester_versatz"],
            "versaetze": res["versaetze"],
            "hinweis": T("korrelation_hinweis")}


# ---------- Zeitraumvergleich ----------
def _kennzahlen(c, reihe_id: int, v: datetime, b: datetime) -> dict:
    # Mittel zeitgewichtet über alle Stunden: Summe der Integrale durch Summe der abgedeckten Sekunden
    r = c.execute("SELECT min(minimum), max(maximum), sum(integral)/NULLIF(sum(abdeckung),0), sum(anzahl), "
                  "sum(verbrauch) FROM kennzahl_stunde WHERE reihe_id=%s AND bucket>=%s AND bucket<%s",
                  (reihe_id, v, b)).fetchone()
    return {"von": berlin(v), "bis": berlin(b), "minimum": r[0], "maximum": r[1], "mittel": r[2],
            "anzahl": int(r[3] or 0), "verbrauch": r[4]}


def _kalender_dauer(v: datetime, b: datetime) -> timedelta:
    """Dauer nach Berliner Wanduhr (Zeitumstellung zählt nicht)."""
    return b.astimezone(BERLIN).replace(tzinfo=None) - v.astimezone(BERLIN).replace(tzinfo=None)


def zeitraeume_vergleichen(c, reihe_id: int, von1, bis1, von2, bis2) -> dict:
    v1, b1 = zeitraum(von1, bis1)
    v2, b2 = zeitraum(von2, bis2)
    if _kalender_dauer(v1, b1) != _kalender_dauer(v2, b2):
        raise Eingabefehler(T("gleich_lang"))
    meta = reihe_meta(c, reihe_id)
    k1, k2 = _kennzahlen(c, reihe_id, v1, b1), _kennzahlen(c, reihe_id, v2, b2)
    diff = {}
    for f in ("minimum", "maximum", "mittel", "anzahl", "verbrauch"):
        x, y = k1[f], k2[f]
        if x is None or y is None:
            diff[f] = {"differenz": None, "prozent": None}
        else:
            diff[f] = {"differenz": y - x, "prozent": None if x == 0 else round((y - x) / abs(x) * 100, 2)}
    return {"zeitzone": ZONE, "reihe": meta, "zeitraum_1": k1, "zeitraum_2": k2,
            "differenz_2_minus_1": diff}


# ---------- Auffälligkeiten ----------
def robuster_z(x: float, basis: list[float]) -> float | None:
    med = statistics.median(basis)
    mad = statistics.median(abs(y - med) for y in basis)
    if mad > 0:
        return 0.6745 * (x - med) / mad
    mad_mittel = sum(abs(y - med) for y in basis) / len(basis)
    if mad_mittel > 0:
        return (x - med) / (1.253314 * mad_mittel)
    return None if x == med else math.copysign(math.inf, x - med)


def auffaelligkeiten_finden(c, reihe_id: int, von=None, bis=None, z_schwelle: float = Z_SCHWELLE,
                            luecke_stunden: int = 2) -> dict:
    v, b = zeitraum(von, bis, standard_stunden=24 * 7)
    meta = reihe_meta(c, reihe_id)
    start = v - timedelta(weeks=4)
    rows = c.execute("SELECT bucket, mittel FROM kennzahl_stunde WHERE reihe_id=%s AND bucket>=%s AND bucket<%s "
                     "ORDER BY bucket", (reihe_id, start, b)).fetchall()
    stunden = {t: float(m) for t, m in rows if m is not None}
    # Abweichungen: gleiche Tagesstunde (Berliner Uhrzeit) der letzten vier Wochen
    nach_stunde: dict[int, list[tuple[datetime, float]]] = {}
    for t, m in stunden.items():
        nach_stunde.setdefault(t.astimezone(BERLIN).hour, []).append((t, m))
    abweichungen = []
    for t, m in sorted(stunden.items()):
        if not (v <= t < b):
            continue
        liste = nach_stunde[t.astimezone(BERLIN).hour]
        i1 = bisect.bisect_left(liste, t, key=lambda e: e[0])
        i0 = bisect.bisect_left(liste, t - timedelta(weeks=4), key=lambda e: e[0])
        basis = [y for _, y in liste[i0:i1]]
        if len(basis) < 7:
            continue
        z = robuster_z(m, basis)
        if z is not None and abs(z) >= z_schwelle:
            abweichungen.append({"zeit": berlin(t), "mittel": m, "vergleich_median": statistics.median(basis),
                                 "robuster_z": None if math.isinf(z) else round(z, 2), "basis_anzahl": len(basis)})
    # Lücken: innen (fehlende Stundenkennzahlen zwischen zwei Werten), am Ende (vom letzten Wert bis jetzt bzw. bis zum
    # Zeitraumende: eine verstummte Reihe) und am Anfang (nur wenn die Reihe vorher schon Werte hatte).
    im = sorted(t for t in stunden if v <= t < b)
    abstand = _ueblicher_abstand(c, reihe_id, b, sorted(stunden))
    schwelle = timedelta(hours=luecke_stunden)
    if abstand is not None:
        schwelle = max(schwelle, timedelta(seconds=LUECKE_FAKTOR * abstand))
    luecken = []
    for t0, t1 in zip(im, im[1:]):
        fehlt = int((t1 - t0).total_seconds() // 3600) - 1
        if fehlt >= luecke_stunden and timedelta(hours=fehlt) >= schwelle:
            luecken.append({"von": berlin(t0 + timedelta(hours=1)), "bis": berlin(t1), "fehlende_stunden": fehlt,
                            "art": "innen"})
    jetzt = datetime.now(timezone.utc)
    ende = min(b, jetzt)
    letzter = _rand(c, reihe_id, "max", "<", ende)
    if letzter is not None and ende > v:
        erster_im = _rand(c, reihe_id, "min", ">=", v, ende)
        vorher = _rand(c, reihe_id, "max", "<", v)
        if erster_im is not None and vorher is not None and erster_im > v and erster_im - vorher >= schwelle:
            luecken.insert(0, {"von": berlin(v), "bis": berlin(erster_im), "art": "anfang",
                               "fehlende_stunden": int((erster_im - v).total_seconds() // 3600)})
        if ende - letzter >= schwelle:
            ab = max(letzter, v)
            luecken.append({"von": berlin(ab), "bis": berlin(ende), "art": "ende",
                            "offen": jetzt - ende < timedelta(minutes=1),   # reicht bis jetzt (Reihe ist verstummt)
                            "fehlende_stunden": int((ende - ab).total_seconds() // 3600)})
    # Sprünge: Änderung zwischen aufeinanderfolgenden Stunden, robust gegen die übliche Änderung
    spruenge = []
    diffs = [(t1, stunden[t1] - stunden[t0]) for t0, t1 in zip(im, im[1:]) if t1 - t0 == timedelta(hours=1)]
    if len(diffs) >= 12:
        werte = [d for _, d in diffs]
        med = statistics.median(werte)
        mad = statistics.median(abs(d - med) for d in werte)
        if mad > 0:
            for t1, d in diffs:
                z = 0.6745 * (d - med) / mad
                if abs(z) >= max(z_schwelle, 6.0):
                    spruenge.append({"zeit": berlin(t1), "aenderung": d, "robuster_z": round(z, 2)})
    return {"zeitzone": ZONE, "von": berlin(v), "bis": berlin(b), "reihe": meta,
            "z_schwelle": z_schwelle, "abweichungen": abweichungen, "luecken": luecken, "spruenge": spruenge,
            "ueblicher_abstand_sekunden": None if abstand is None else round(abstand, 1),
            "luecke_ab_stunden": round(schwelle.total_seconds() / 3600, 2),
            "regel": T("auff_regel", h=luecke_stunden, faktor=LUECKE_FAKTOR)}


def _ueblicher_abstand(c, reihe_id: int, b: datetime, stunden: list[datetime]) -> float | None:
    """Üblicher längster Abstand zwischen zwei Werten in Sekunden (95. Perzentil der letzten 2000 Abstände vor b).
    Reihen, die nur bei Änderung senden, haben lange übliche Abstände und melden so keine Scheinlücken. Sind die
    Rohwerte schon gelöscht, zählen die Abstände der Stundenkennzahlen."""
    p95, n = c.execute("SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY d), count(*) FROM (SELECT "
                       "date_part('epoch', zeit - vorher_zeit) AS d FROM messwert WHERE reihe_id=%s AND zeit<%s "
                       "AND vorher_zeit IS NOT NULL ORDER BY zeit DESC LIMIT 2000) x", (reihe_id, b)).fetchone()
    if n and n >= 20:
        return float(p95)
    abst = sorted((t1 - t0).total_seconds() for t0, t1 in zip(stunden, stunden[1:]))
    if len(abst) < 5:
        return None
    return abst[min(len(abst) - 1, int(0.95 * len(abst)))]


def _rand(c, reihe_id: int, fn: str, op: str, t: datetime, bis: datetime | None = None) -> datetime | None:
    """Erster/letzter Wert vor oder ab t: aus den Rohwerten, sonst (Aufbewahrung) aus den Stundenkennzahlen."""
    extra, p = ("AND zeit<%s", [bis]) if bis else ("", [])
    r = c.execute(f"SELECT {fn}(zeit) FROM messwert WHERE reihe_id=%s AND zeit {op} %s {extra}",
                  [reihe_id, t, *p]).fetchone()[0]
    if r is not None:
        return r
    extra = "AND bucket<%s" if bis else ""
    r = c.execute(f"SELECT {fn}(bucket) FROM kennzahl_stunde WHERE reihe_id=%s AND bucket {op} %s {extra}",
                  [reihe_id, t, *p]).fetchone()[0]
    if r is None:
        return None
    return r + timedelta(hours=1) if fn == "max" else max(r, t)
