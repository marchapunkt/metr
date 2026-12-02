"""Datenbankzugriff (psycopg 3) und Schema."""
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


def verbinden(autocommit: bool = True) -> psycopg.Connection:
    return psycopg.connect(url(), autocommit=autocommit, connect_timeout=5)


def warten(sekunden: float | None = 60) -> None:
    """Wait until the database answers. sekunden=None: wait forever and log the reason once per change."""
    log = logging.getLogger("db")
    ende = None if sekunden is None else time.time() + sekunden
    zuletzt = ""
    while True:
        try:
            verbinden().close()
            return
        except psycopg.OperationalError as e:
            if ende is not None and (time.time() > ende or _connect_problem(e)[0] in ("db_auth", "db_missing")):
                raise   # waiting does not help against a wrong password or a missing database
            grund = clean_error(e)
            if sekunden is None and grund != zuletzt:
                log.warning("Waiting for the database %s: %s", target(), grund)
                zuletzt = grund
            time.sleep(1 if ende is not None else 5)


def _connect_problem(e: psycopg.Error) -> tuple[str, dict]:
    text = clean_error(e)
    ziel = target()
    if "password authentication failed" in text or "no password supplied" in text or "no pg_hba.conf entry" in text:
        return "db_auth", {"target": ziel, "detail": text}
    if "does not exist" in text and "database" in text:
        return "db_missing", {"target": ziel}
    return "db_unreachable", {"target": ziel, "detail": text}


def check() -> tuple[str, dict] | None:
    """Start check of the database server: connection, versions, TimescaleDB, rights. Creates the extension if it is
    missing and may be created. Returns None when all is fine, else (text key, values) for texte.t()."""
    try:
        c = verbinden()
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
            ver = row[0]
            teile = tuple(int(x) for x in re.findall(r"\d+", ver)[:3])
            if teile < MIN_TIMESCALEDB:
                return "db_timescaledb_version", {"version": ver}
            lizenz = c.execute("SELECT current_setting('timescaledb.license', true)").fetchone()[0]
            if (lizenz or "").lower() == "apache":
                return "db_timescaledb_apache", {}
            eigen = c.execute("SELECT to_regclass('reihe') IS NOT NULL").fetchone()[0]
            if not eigen and not c.execute("SELECT has_schema_privilege(current_schema(), 'CREATE')").fetchone()[0]:
                return "db_no_create", {"user": c.execute("SELECT current_user").fetchone()[0]}
            darf = c.execute("SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname=current_user").fetchone()[0]
            for rolle in ("leser", "agent_schreiber"):
                r = c.execute("SELECT shobj_description(oid, 'pg_authid') FROM pg_roles WHERE rolname=%s", (rolle,)).fetchone()
                if r is None and not darf:
                    return "db_roles", {"role": rolle}
                if r is not None and external() and not (r[0] or "").startswith(ROLE_COMMENT):
                    return "db_role_foreign", {"role": rolle}
        except psycopg.Error as e:
            return "db_setup_failed", {"detail": clean_error(e)}
    return None


def role_mark(c: psycopg.Connection, rolle: str) -> None:
    """Mark a role as created by METR (see check(): foreign roles on an external server stay untouched)."""
    c.execute(sql.SQL("COMMENT ON ROLE {} IS {}").format(sql.Identifier(rolle), sql.Literal(ROLE_COMMENT + " (created by METR)")))


def anweisungen() -> list[str]:
    """Anweisungen aus schema.sql; {ZEITZONE} wird durch die Zeitzone der Installation ersetzt (Tagesgrenzen der
    Tageskennzahl). Sie gilt ab dem ersten Start; eine spätere Änderung wirkt nicht auf die bestehende Kennzahl."""
    from .konfig import zeitzone
    from zoneinfo import ZoneInfo
    zone = zeitzone()
    ZoneInfo(zone)   # ungültige Zeitzone: Fehler beim Start statt falscher Kennzahlen
    teile, aktuell = [], []
    for zeile in SCHEMA.read_text().replace("{ZEITZONE}", zone.replace("'", "")).splitlines():
        if zeile.strip() == "-- ---":
            teile.append("\n".join(aktuell))
            aktuell = []
        else:
            aktuell.append(zeile)
    teile.append("\n".join(aktuell))
    return [t.strip() for t in teile if t.strip() and not all(
        l.startswith("--") or not l.strip() for l in t.splitlines())]


def anwenden(leser_passwort: str | None = None, agent_passwort: str | None = None) -> None:
    """Schema anlegen (autocommit, wegen fortlaufender Aggregate) und Rollen einrichten.
    agent_passwort: ohne Angabe aus METR_AGENT_PASSWORD (ohne beides bleibt die Agenten-Rolle ohne Anmeldung)."""
    with verbinden() as c:
        for a in anweisungen():
            c.execute(a)
        _migration_abschliessen(c)
        _rollen(c, leser_passwort)
        from . import rollen
        rollen.agent_einrichten(c, agent_passwort or os.environ.get("METR_AGENT_PASSWORD"))


def _migration_abschliessen(c: psycopg.Connection) -> None:
    """Nach dem Umstieg auf zeitgewichtete Kennzahlen (schema.sql, Migration) einmalig alle Kennzahlen aus
    den vorhandenen Rohwerten neu berechnen. Auffrischen geht nicht in einer Transaktion, daher hier und nicht im Schema.
    Fenster bis eine Stunde vor jetzt (wie die Richtlinie); die laufende Stunde rechnet die Echtzeit-Abfrage."""
    offen = c.execute("SELECT 1 FROM migration WHERE name='kennzahl_zeitmittel_auffrischen' AND erledigt IS NULL").fetchone()
    if not offen:
        return
    ende = c.execute("SELECT now() - interval '1 hour'").fetchone()[0]
    for v in ("kennzahl_stunde", "kennzahl_tag"):
        for versuch in range(10):   # ein Timescale-Hintergrundjob kann gleichzeitig sperren
            try:
                c.execute(f"CALL refresh_continuous_aggregate('{v}', NULL, %s::timestamptz)", (ende,))
                break
            except (psycopg.errors.LockNotAvailable, psycopg.errors.InternalError_):
                if versuch == 9:
                    raise
                time.sleep(2)
    c.execute("UPDATE migration SET erledigt = now() WHERE name='kennzahl_zeitmittel_auffrischen'")


def _rollen(c: psycopg.Connection, leser_passwort: str | None) -> None:
    # Nur-Lese-Rolle für den MCP: SELECT auf Reihen, Werte, Kennzahlen; nie auf Zugangsdaten.
    if not c.execute("SELECT 1 FROM pg_roles WHERE rolname='leser'").fetchone():
        c.execute("CREATE ROLE leser NOLOGIN")
        role_mark(c, "leser")
    if leser_passwort:
        c.execute(sql.SQL("ALTER ROLE leser LOGIN PASSWORD {}").format(sql.Literal(leser_passwort)))
    c.execute("GRANT SELECT ON reihe, messwert, kennzahl_stunde, kennzahl_tag TO leser")
    # Broker: nur Id und Name, nie Benutzer oder Passwort-Spalte.
    c.execute("GRANT SELECT (id, name, typ) ON broker TO leser")


def zuruecksetzen() -> None:
    """Nur für Tests: alle Objekte entfernen. Hintergrundjobs von Timescale können gleichzeitig sperren
    ("tuple concurrently deleted", Sperrzeit), dann bis zu 5-mal erneut versuchen."""
    import time
    for versuch in range(5):
        try:
            with verbinden() as c:
                for v in ("kennzahl_tag", "kennzahl_stunde"):
                    c.execute(f"DROP MATERIALIZED VIEW IF EXISTS {v} CASCADE")
                c.execute("DROP TABLE IF EXISTS topic_baum, messwert, reihe, auswahl, eingang_name, broker, dashboard, ereignis, "
                          "sitzung, benutzer, einstellung, migration, kennzahl_stunde_archiv, kennzahl_tag_archiv CASCADE")
            return
        except (psycopg.errors.InternalError_, psycopg.errors.LockNotAvailable, psycopg.errors.DeadlockDetected):
            if versuch == 4:
                raise
            time.sleep(1)


def ereignis(c: psycopg.Connection, art: str, text: str = "", broker_id: int | None = None, zeit=None) -> None:
    """zeit: Zeitpunkt des Ereignisses (Erkennung); ohne Angabe schreibt die Datenbank now()."""
    c.execute("INSERT INTO ereignis (zeit, art, text, broker_id) VALUES (COALESCE(%s, now()),%s,%s,%s)",
              (zeit, art, text, broker_id))
