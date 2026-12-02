"""Datenbanksicherung mit pg_dump (Format custom) in ein Verzeichnis (Standard /sicherung).

  python -m app.sicherung jetzt [taeglich|vor-update|hand]   eine Sicherung, danach alte gleicher Art löschen
  python -m app.sicherung schleife                           täglich um SICHERUNG_UHRZEIT (Standard 03:30), abschaltbar
                                                             mit SICHERUNG_TAEGLICH=aus
Aufbewahrung: täglich SICHERUNG_BEHALTEN (Standard 7), vor-update 3, hand 10. Dateiname <art>-<JJJJMMTT-HHMMSS>.dump.
Verbindung aus DB_URL (Rolle mqtt, Besitzerin der Tabellen). Wiederherstellen: README (Abschnitt Sicherung).
"""
import datetime as dt
import os
import pathlib
import subprocess
import sys
import time
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from . import konfig

ARTEN = {"taeglich": None, "vor-update": 3, "hand": 10}


def _ziel() -> pathlib.Path:
    return pathlib.Path(os.environ.get("SICHERUNG_ORDNER", "/sicherung"))


def _behalten(art: str) -> int:
    if art == "taeglich":
        try:
            return max(1, int(os.environ.get("SICHERUNG_BEHALTEN", "7")))
        except ValueError:
            return 7
    return ARTEN[art]


def jetzt(art: str = "hand") -> pathlib.Path:
    if art not in ARTEN:
        raise SystemExit(f"unbekannte Art: {art}")
    u = urlparse(os.environ["DB_URL"])
    ziel = _ziel()
    ziel.mkdir(parents=True, exist_ok=True)
    stempel = dt.datetime.now(ZoneInfo(konfig.zeitzone())).strftime("%Y%m%d-%H%M%S")
    datei = ziel / f"{art}-{stempel}.dump"
    teil = datei.with_suffix(".teil")
    env = dict(os.environ, PGPASSWORD=u.password or "")
    befehl = ["pg_dump", "-h", u.hostname or "db", "-p", str(u.port or 5432), "-U", u.username or "mqtt",
              "-d", (u.path or "/mqtt").lstrip("/"), "-Fc", "-f", str(teil)]
    r = subprocess.run(befehl, env=env, capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        teil.unlink(missing_ok=True)
        raise SystemExit(f"pg_dump fehlgeschlagen: {r.stderr.strip()[-500:]}")
    teil.rename(datei)
    alte = sorted(ziel.glob(f"{art}-*.dump"))
    for f in alte[:-_behalten(art)]:
        f.unlink(missing_ok=True)
    print(f"Sicherung {datei.name} ({datei.stat().st_size} Bytes)", flush=True)
    return datei


def _naechster(uhr: str, jetzt_: dt.datetime) -> dt.datetime:
    h, m = (int(x) for x in uhr.split(":"))
    z = jetzt_.replace(hour=h, minute=m, second=0, microsecond=0)
    return z if z > jetzt_ else z + dt.timedelta(days=1)


def schleife() -> None:
    tz = ZoneInfo(konfig.zeitzone())
    uhr = os.environ.get("SICHERUNG_UHRZEIT", "03:30")
    while True:
        if os.environ.get("SICHERUNG_TAEGLICH", "an").strip().lower() in {"aus", "0", "nein", "false", "off"}:
            time.sleep(3600)      # abgeschaltet; der Dienst bleibt für Sicherungen vor einem Update da
            continue
        n = _naechster(uhr, dt.datetime.now(tz))
        time.sleep(max(1.0, (n - dt.datetime.now(tz)).total_seconds()))
        try:
            jetzt("taeglich")
        except (SystemExit, OSError, subprocess.SubprocessError) as e:
            print(f"Sicherung fehlgeschlagen: {e}", file=sys.stderr, flush=True)
            time.sleep(60)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "jetzt":
        jetzt(sys.argv[2] if len(sys.argv) > 2 else "hand")
    elif len(sys.argv) == 2 and sys.argv[1] == "schleife":
        schleife()
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
