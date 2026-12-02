"""Datenbankzugriff (psycopg 3) und Schema."""
import os
import pathlib
import time
import psycopg
from psycopg import sql

SCHEMA = pathlib.Path(__file__).with_name("schema.sql")


def url() -> str:
    u = os.environ.get("DB_URL")
    if not u:
        raise RuntimeError("DB_URL fehlt")
    return u


def verbinden(autocommit: bool = True) -> psycopg.Connection:
    return psycopg.connect(url(), autocommit=autocommit, connect_timeout=5)


def warten(sekunden: float = 60) -> None:
    ende = time.time() + sekunden
    while True:
        try:
            verbinden().close()
            return
        except psycopg.OperationalError:
            if time.time() > ende:
                raise
            time.sleep(1)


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
    agent_passwort: ohne Angabe aus AGENT_PASSWORT (ohne beides bleibt die Agenten-Rolle ohne Anmeldung)."""
    with verbinden() as c:
        for a in anweisungen():
            c.execute(a)
        _migration_abschliessen(c)
        _rollen(c, leser_passwort)
        from . import rollen
        rollen.agent_einrichten(c, agent_passwort or os.environ.get("AGENT_PASSWORT"))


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
