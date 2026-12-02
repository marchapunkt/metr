"""Datenbanksicherung mit pg_dump (Format custom) in ein Verzeichnis (Standard /sicherung).

  python -m app.sicherung jetzt [taeglich|vor-update|hand]   eine Sicherung, danach alte gleicher Art löschen
  python -m app.sicherung restore <datei>                     Sicherung zurückspielen (README, Abschnitt Backup)
  python -m app.sicherung schleife                           täglich um METR_BACKUP_TIME (Standard 03:30), abschaltbar
                                                             mit METR_BACKUP_DAILY=off
Aufbewahrung: täglich METR_BACKUP_KEEP (Standard 7), vor-update 3, hand 10. Dateiname <art>-<JJJJMMTT-HHMMSS>.dump.
Verbindung wie die App (db.url(): METR_DB_URL oder METR_DB_*), auch zu einem eigenen Datenbankserver; pg_dump 17
sichert Server bis PostgreSQL 17. Wiederherstellen: README (Abschnitt Sicherung).
"""
import datetime as dt
import os
import pathlib
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

from psycopg.conninfo import conninfo_to_dict

from . import db, konfig

ARTEN = {"taeglich": None, "vor-update": 3, "hand": 10}


def _ziel() -> pathlib.Path:
    return pathlib.Path(os.environ.get("METR_BACKUP_DIR", "/sicherung"))


def _behalten(art: str) -> int:
    if art == "taeglich":
        try:
            return max(1, int(os.environ.get("METR_BACKUP_KEEP", "7")))
        except ValueError:
            return 7
    return ARTEN[art]


def pg_env(d: dict | None = None) -> dict:
    """Environment for pg_dump/pg_restore: connection through libpq variables, so the password never shows up in the
    process list."""
    d = d if d is not None else conninfo_to_dict(db.url())
    pg = {"PGHOST": "host", "PGPORT": "port", "PGDATABASE": "dbname", "PGUSER": "user", "PGPASSWORD": "password",
          "PGSSLMODE": "sslmode"}
    return dict(os.environ, **{k: str(d[v]) for k, v in pg.items() if d.get(v)})


def restore(datei: str) -> None:
    """Load a backup file (for example /sicherung/taeglich-20260101-033000.dump) into the configured database.
    The database must be empty and prepared (README, section Backup); works the same in every shell, also PowerShell."""
    pfad = pathlib.Path(datei)
    if not pfad.is_absolute():
        pfad = _ziel() / pfad
    if not pfad.is_file():
        raise SystemExit(f"backup file not found: {pfad}")
    r = subprocess.run(["pg_restore", "--no-owner", "-d", conninfo_to_dict(db.url()).get("dbname") or "mqtt", str(pfad)],
                       env=pg_env(), capture_output=True, text=True, timeout=7200)
    print(r.stderr.strip()[-2000:], file=sys.stderr, flush=True)
    print(f"pg_restore finished with code {r.returncode} ({pfad.name})", flush=True)


def jetzt(art: str = "hand") -> pathlib.Path:
    if art not in ARTEN:
        raise SystemExit(f"unbekannte Art: {art}")
    d = conninfo_to_dict(db.url())
    ziel = _ziel()
    ziel.mkdir(parents=True, exist_ok=True)
    stempel = dt.datetime.now(ZoneInfo(konfig.zeitzone())).strftime("%Y%m%d-%H%M%S")
    datei = ziel / f"{art}-{stempel}.dump"
    teil = datei.with_suffix(".teil")
    env = pg_env(d)
    befehl = ["pg_dump", "-Fc", "-f", str(teil)]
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
    uhr = os.environ.get("METR_BACKUP_TIME", "03:30")
    while True:
        if os.environ.get("METR_BACKUP_DAILY", "on").strip().lower() in {"aus", "0", "nein", "false", "off", "no"}:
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
    elif len(sys.argv) == 3 and sys.argv[1] == "restore":
        restore(sys.argv[2])
    elif len(sys.argv) == 2 and sys.argv[1] == "schleife":
        schleife()
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
