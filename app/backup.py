"""Database backup with pg_dump (custom format) into a directory (default /backup).

  python -m app.backup now [daily|pre-update|manual]   one backup, then delete older ones of the same kind
  python -m app.backup restore <file>                  restore a backup (README, section Backup)
  python -m app.backup loop                            daily at METR_BACKUP_TIME (default 03:30), can be disabled
                                                       with METR_BACKUP_DAILY=off
Retention: daily METR_BACKUP_KEEP (default 7), pre-update 3, manual 10. File name <kind>-<YYYYMMDD-HHMMSS>.dump.
Connection like the app (db.url(): METR_DB_URL or METR_DB_*), also to a separate database server; pg_dump 17
backs up servers up to PostgreSQL 17. Restore: README (section Backup).
"""
import datetime as dt
import os
import pathlib
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

from psycopg.conninfo import conninfo_to_dict

from . import db, config

KINDS = {"daily": None, "pre-update": 3, "manual": 10}


def _legacy_files(folder: pathlib.Path) -> None:
    """Installations from before the English rename: give old backup files the English kind prefix."""
    try:
        from . import legacy_rename
    except ImportError:
        return
    legacy_rename.rename_backup_files(folder)


def _legacy_name(path: pathlib.Path) -> pathlib.Path:
    """A backup asked for by its old file name (installations from before the English rename)."""
    try:
        from . import legacy_rename
    except ImportError:
        return path
    legacy_rename.rename_backup_files(path.parent)
    return path.with_name(legacy_rename.new_backup_name(path.name))


def _target() -> pathlib.Path:
    return pathlib.Path(os.environ.get("METR_BACKUP_DIR", "/backup"))


def _keep(kind: str) -> int:
    if kind == "daily":
        try:
            return max(1, int(os.environ.get("METR_BACKUP_KEEP", "7")))
        except ValueError:
            return 7
    return KINDS[kind]


def pg_env(d: dict | None = None) -> dict:
    """Environment for pg_dump/pg_restore: connection through libpq variables, so the password never shows up in the
    process list."""
    d = d if d is not None else conninfo_to_dict(db.url())
    pg = {"PGHOST": "host", "PGPORT": "port", "PGDATABASE": "dbname", "PGUSER": "user", "PGPASSWORD": "password",
          "PGSSLMODE": "sslmode"}
    return dict(os.environ, **{k: str(d[v]) for k, v in pg.items() if d.get(v)})


def restore(file: str) -> None:
    """Load a backup file (for example /backup/daily-20260101-033000.dump) into the configured database.
    The database must be empty and prepared (README, section Backup); works the same in every shell, also PowerShell."""
    path = pathlib.Path(file)
    if not path.is_absolute():
        path = _target() / path
    if not path.is_file():
        path = _legacy_name(path)
    if not path.is_file():
        raise SystemExit(f"backup file not found: {path}")
    r = subprocess.run(["pg_restore", "--no-owner", "-d", conninfo_to_dict(db.url()).get("dbname") or "mqtt", str(path)],
                       env=pg_env(), capture_output=True, text=True, timeout=7200)
    print(r.stderr.strip()[-2000:], file=sys.stderr, flush=True)
    print(f"pg_restore finished with code {r.returncode} ({path.name})", flush=True)


def now(kind: str = "manual") -> pathlib.Path:
    if kind not in KINDS:
        raise SystemExit(f"unknown kind: {kind}")
    d = conninfo_to_dict(db.url())
    dest = _target()
    dest.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(ZoneInfo(config.timezone())).strftime("%Y%m%d-%H%M%S")
    file = dest / f"{kind}-{stamp}.dump"
    part = file.with_suffix(".part")
    env = pg_env(d)
    command = ["pg_dump", "-Fc", "-f", str(part)]
    r = subprocess.run(command, env=env, capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        part.unlink(missing_ok=True)
        raise SystemExit(f"pg_dump failed: {r.stderr.strip()[-500:]}")
    part.rename(file)
    _legacy_files(dest)
    old = sorted(dest.glob(f"{kind}-*.dump"))
    for f in old[:-_keep(kind)]:
        f.unlink(missing_ok=True)
    print(f"Backup {file.name} ({file.stat().st_size} bytes)", flush=True)
    return file


def _next(clock: str, now_: dt.datetime) -> dt.datetime:
    h, m = (int(x) for x in clock.split(":"))
    z = now_.replace(hour=h, minute=m, second=0, microsecond=0)
    return z if z > now_ else z + dt.timedelta(days=1)


def loop() -> None:
    _legacy_files(_target())
    tz = ZoneInfo(config.timezone())
    clock = os.environ.get("METR_BACKUP_TIME", "03:30")
    while True:
        if os.environ.get("METR_BACKUP_DAILY", "on").strip().lower() in {"0", "false", "off", "no"}:
            time.sleep(3600)      # disabled; the service stays for backups before an update
            continue
        n = _next(clock, dt.datetime.now(tz))
        time.sleep(max(1.0, (n - dt.datetime.now(tz)).total_seconds()))
        try:
            now("daily")
        except (SystemExit, OSError, subprocess.SubprocessError) as e:
            print(f"Backup failed: {e}", file=sys.stderr, flush=True)
            time.sleep(60)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "now":
        now(sys.argv[2] if len(sys.argv) > 2 else "manual")
    elif len(sys.argv) == 3 and sys.argv[1] == "restore":
        restore(sys.argv[2])
    elif len(sys.argv) == 2 and sys.argv[1] == "loop":
        loop()
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
