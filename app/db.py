"""Database access (psycopg 3) and schema."""
import logging
import os
import pathlib
import re
import time
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

SCHEMA = pathlib.Path(__file__).with_name("schema.sql")


BUNDLED_HOST = "db"            # service name of the bundled database in docker-compose.yml
MIN_POSTGRES = 150000          # TimescaleDB 2.20 exists only for PostgreSQL 15 and newer
# The continuous aggregates (schema.sql) use stable expressions (timestamptz + interval, AT TIME ZONE). Measured with the
# official images (12/2026): 2.8.0 to 2.19.3 refuse them ("only immutable functions"), 2.20.0 accepts them.
MIN_TIMESCALEDB = (2, 20, 0)
ROLE_COMMENT = "METR"          # marks database roles that METR created (external servers: never touch foreign roles)


def url() -> str:
    """Connection string. METR_DB_URL wins (tests, Home Assistant add-on); otherwise built from METR_DB_HOST,
    METR_DB_PORT, METR_DB_NAME, METR_DB_USER, METR_DB_PASSWORD and METR_DB_SSLMODE (any characters in the password)."""
    u = os.environ.get("METR_DB_URL", "").strip()
    if u:
        return u
    pw = os.environ.get("METR_DB_PASSWORD", "")
    if not pw:
        raise RuntimeError("METR_DB_URL or METR_DB_PASSWORD is missing")
    e = lambda n, d: os.environ.get(n, "").strip() or d   # noqa: E731
    return make_conninfo("", host=e("METR_DB_HOST", BUNDLED_HOST), port=e("METR_DB_PORT", "5432"),
                         dbname=e("METR_DB_NAME", "mqtt"), user=e("METR_DB_USER", "mqtt"), password=pw,
                         sslmode=e("METR_DB_SSLMODE", "prefer"))


def external() -> bool:
    """True when METR uses a database server of its own operator instead of the bundled one."""
    return not os.environ.get("METR_DB_URL", "").strip() and \
        (os.environ.get("METR_DB_HOST", "").strip() or BUNDLED_HOST) != BUNDLED_HOST


def target() -> str:
    """host:port/dbname for messages (never the password)."""
    try:
        d = conninfo_to_dict(url())
    except (RuntimeError, psycopg.ProgrammingError):
        return "?"
    return f"{d.get('host') or 'localhost'}:{d.get('port') or 5432}/{d.get('dbname') or ''}"


def clean_error(e: BaseException) -> str:
    """One short line of an error message without the password."""
    text = " ".join(str(e).split())
    pw = os.environ.get("METR_DB_PASSWORD", "")
    if pw:
        text = text.replace(pw, "***")
    try:
        pw2 = conninfo_to_dict(url()).get("password") or ""
        if pw2:
            text = text.replace(pw2, "***")
    except (RuntimeError, psycopg.ProgrammingError):
        pass
    return text[:300]


def connect(autocommit: bool = True) -> psycopg.Connection:
    return psycopg.connect(url(), autocommit=autocommit, connect_timeout=5)


def wait(seconds: float | None = 60) -> None:
    """Wait until the database answers. sekunden=None: wait forever and log the reason once per change."""
    log = logging.getLogger("db")
    end_at = None if seconds is None else time.time() + seconds
    last = ""
    while True:
        try:
            connect().close()
            return
        except psycopg.OperationalError as e:
            if end_at is not None and (time.time() > end_at or _connect_problem(e)[0] in ("db_auth", "db_missing")):
                raise   # waiting does not help against a wrong password or a missing database
            base = clean_error(e)
            if seconds is None and base != last:
                log.warning("Waiting for the database %s: %s", target(), base)
                last = base
            time.sleep(1 if end_at is not None else 5)


def _connect_problem(e: psycopg.Error) -> tuple[str, dict]:
    text = clean_error(e)
    dest = target()
    if "password authentication failed" in text or "no password supplied" in text or "no pg_hba.conf entry" in text:
        return "db_auth", {"target": dest, "detail": text}
    if "does not exist" in text and "database" in text:
        return "db_missing", {"target": dest}
    return "db_unreachable", {"target": dest, "detail": text}


def check() -> tuple[str, dict] | None:
    """Start check of the database server: connection, versions, TimescaleDB, rights. Creates the extension if it is
    missing and may be created. Returns None when all is fine, else (text key, values) for i18n T()."""
    try:
        c = connect()
    except psycopg.Error as e:
        return _connect_problem(e)
    except RuntimeError as e:
        return "db_unreachable", {"target": "?", "detail": str(e)}
    with c:
        try:
            num = int(c.execute("SHOW server_version_num").fetchone()[0])
            if num < MIN_POSTGRES:
                return "db_postgres_version", {"version": c.execute("SHOW server_version").fetchone()[0]}
            row = c.execute("SELECT extversion FROM pg_extension WHERE extname='timescaledb'").fetchone()
            if not row:
                if not c.execute("SELECT 1 FROM pg_available_extensions WHERE name='timescaledb'").fetchone():
                    return "db_no_timescaledb", {"target": target()}
                try:
                    c.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
                except psycopg.Error as e:
                    return "db_timescaledb_create", {"detail": clean_error(e)}
                row = c.execute("SELECT extversion FROM pg_extension WHERE extname='timescaledb'").fetchone()
            version = row[0]
            parts = tuple(int(x) for x in re.findall(r"\d+", version)[:3])
            if parts < MIN_TIMESCALEDB:
                return "db_timescaledb_version", {"version": version}
            license = c.execute("SELECT current_setting('timescaledb.license', true)").fetchone()[0]
            if (license or "").lower() == "apache":
                return "db_timescaledb_apache", {}
            custom = c.execute("SELECT to_regclass('series') IS NOT NULL").fetchone()[0]
            if not custom and not c.execute("SELECT has_schema_privilege(current_schema(), 'CREATE')").fetchone()[0]:
                return "db_no_create", {"user": c.execute("SELECT current_user").fetchone()[0]}
            may = c.execute("SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname=current_user").fetchone()[0]
            for role in ("reader", "agent_writer"):
                r = c.execute("SELECT shobj_description(oid, 'pg_authid') FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
                if r is None and not may:
                    return "db_roles", {"role": role}
                if r is not None and external() and not (r[0] or "").startswith(ROLE_COMMENT):
                    return "db_role_foreign", {"role": role}
        except psycopg.Error as e:
            return "db_setup_failed", {"detail": clean_error(e)}
    return None


def role_mark(c: psycopg.Connection, role: str) -> None:
    """Mark a role as created by METR (see check(): foreign roles on an external server stay untouched)."""
    c.execute(sql.SQL("COMMENT ON ROLE {} IS {}").format(sql.Identifier(role), sql.Literal(ROLE_COMMENT + " (created by METR)")))


def statements() -> list[str]:
    """Statements from schema.sql; {TIMEZONE} is replaced by the installation's time zone (day boundaries of the
    daily metric). It applies from the first start; a later change does not affect the existing metric."""
    from .config import timezone
    from zoneinfo import ZoneInfo
    zone = timezone()
    ZoneInfo(zone)   # invalid time zone: error at start instead of wrong metrics
    parts, current = [], []
    for row in SCHEMA.read_text().replace("{TIMEZONE}", zone.replace("'", "")).splitlines():
        if row.strip() == "-- ---":
            parts.append("\n".join(current))
            current = []
        else:
            current.append(row)
    parts.append("\n".join(current))
    return [t.strip() for t in parts if t.strip() and not all(
        l.startswith("--") or not l.strip() for l in t.splitlines())]


def apply(reader_password: str | None = None, agent_password: str | None = None) -> None:
    """Create the schema (autocommit, because of continuous aggregates) and set up roles.
    agent_password: if omitted, taken from METR_AGENT_PASSWORD (with neither, the agent role has no login)."""
    with connect() as c:
        _legacy(c)
        for a in statements():
            c.execute(a)
        _finish_migration(c)
        _roles(c, reader_password)
        from . import roles
        roles.set_up_agent(c, agent_password or os.environ.get("METR_AGENT_PASSWORD"))


def _legacy(c: psycopg.Connection) -> None:
    """Installations from before the English rename (12/2026) still have the old database names. The migration module exists
    only where such an installation can exist; without it there is nothing to do."""
    try:
        from . import legacy_rename
    except ImportError:
        return
    legacy_rename.migrate_database(c, own_server=not external(), role_comment=ROLE_COMMENT)


def _finish_migration(c: psycopg.Connection) -> None:
    """After the switch to time-weighted metrics (schema.sql, migration), recompute all metrics once from
    the existing raw values. Refreshing cannot run in a transaction, hence here and not in the schema.
    Window up to one hour before now (like the policy); the real-time query computes the current hour."""
    open = c.execute("SELECT 1 FROM migration WHERE name='metrics_time_weighted_refresh' AND done IS NULL").fetchone()
    if not open:
        return
    end_at = c.execute("SELECT now() - interval '1 hour'").fetchone()[0]
    for v in ("metrics_hourly", "metrics_daily"):
        for attempt in range(10):   # a Timescale background job may hold a lock at the same time
            try:
                c.execute(f"CALL refresh_continuous_aggregate('{v}', NULL, %s::timestamptz)", (end_at,))
                break
            except (psycopg.errors.LockNotAvailable, psycopg.errors.InternalError_):
                if attempt == 9:
                    raise
                time.sleep(2)
    c.execute("UPDATE migration SET done = now() WHERE name='metrics_time_weighted_refresh'")


def _roles(c: psycopg.Connection, reader_password: str | None) -> None:
    # Read-only role for the MCP: SELECT on series, values, metrics; never on credentials.
    if not c.execute("SELECT 1 FROM pg_roles WHERE rolname='reader'").fetchone():
        c.execute("CREATE ROLE reader NOLOGIN")
        role_mark(c, "reader")
    if reader_password:
        c.execute(sql.SQL("ALTER ROLE reader LOGIN PASSWORD {}").format(sql.Literal(reader_password)))
    c.execute("GRANT SELECT ON series, reading, metrics_hourly, metrics_daily TO reader")
    # Broker: only id and name, never the user or password column.
    c.execute("GRANT SELECT (id, name, type) ON broker TO reader")


def reset() -> None:
    """Tests only: remove all objects. Timescale background jobs may hold locks at the same time
    ("tuple concurrently deleted", lock time); then retry up to 5 times."""
    import time
    for attempt in range(5):
        try:
            with connect() as c:
                for v in ("metrics_daily", "metrics_hourly"):
                    c.execute(f"DROP MATERIALIZED VIEW IF EXISTS {v} CASCADE")
                c.execute("DROP TABLE IF EXISTS topic_tree, reading, series, selection, ingest_name, broker, dashboard, event, "
                          "session, app_user, setting, migration, metrics_hourly_archive, metrics_daily_archive CASCADE")
            return
        except (psycopg.errors.InternalError_, psycopg.errors.LockNotAvailable, psycopg.errors.DeadlockDetected):
            if attempt == 4:
                raise
            time.sleep(1)


def event(c: psycopg.Connection, kind: str, text: str = "", broker_id: int | None = None, time=None) -> None:
    """time: time of the event (detection); if omitted, the database writes now()."""
    c.execute("INSERT INTO event (time, kind, text, broker_id) VALUES (COALESCE(%s, now()),%s,%s,%s)",
              (time, kind, text, broker_id))
