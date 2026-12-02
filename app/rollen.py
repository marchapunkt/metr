"""Datenbankrolle agent_schreiber für die schreibenden MCP-Werkzeuge.

Genau die nötigen Rechte, sonst nichts:
- Lesen: Reihen, Werte, Kennzahlen, Auswahl, Dashboards, Topic-Baum, Namen der HTTP-Eingänge (eingang_name);
  am Broker nur id, name, aktiv, typ (nie Zugangsdaten, nie Schlüssel-Hash oder erlaubte Adressen einer HTTP-Quelle).
- Auswahl: anlegen und löschen (= Aufzeichnung beenden), Zeilenregel: nur Einträge mit angelegt_von 'agent/...'.
- Reihe: anlegen und nur die Metadaten-Spalten ändern; meta_manuell ist nicht änderbar, und ein Auslöser
  verhindert, dass die Rolle ein Feld ändert, das der Nutzer gesetzt hat (zweite Sperre neben der Werkzeug-Logik).
- Dashboard: anlegen und Layout ändern; kein Löschen.
- Ereignis: eintragen (Nachvollziehbarkeit).
Kein Recht auf messwert schreiben/löschen, reihe/dashboard/broker löschen, ereignis lesen.

Alles ist idempotent und läuft bei jedem Start der App (db.anwenden). Rollen sind clusterweit und stehen nicht im
pg_dump: vor einem Restore anlegen (siehe Abschnitt Backup der README).
"""
import psycopg
from psycopg import sql

ROLLE = "agent_schreiber"

_RECHTE = (
    "GRANT SELECT ON reihe, messwert, kennzahl_stunde, kennzahl_tag, auswahl, dashboard, topic_baum, eingang_name "
    "TO agent_schreiber",
    "GRANT SELECT (id, name, aktiv, typ) ON broker TO agent_schreiber",
    "GRANT INSERT (broker_id, muster, feld, typ, art, angelegt_von, zweck) ON auswahl TO agent_schreiber",
    "GRANT DELETE ON auswahl TO agent_schreiber",
    "GRANT INSERT (broker_id, auswahl_id, topic, feld, typ, art, name, einheit, beschreibung, raum, tags, angelegt_von, "
    "zweck, meta_agent) ON reihe TO agent_schreiber",
    "GRANT UPDATE (auswahl_id, name, einheit, beschreibung, raum, tags, farbe, art, meta_auto, meta_agent, meta_quelle) ON reihe TO agent_schreiber",
    "GRANT INSERT (name, layout, angelegt_von, zweck) ON dashboard TO agent_schreiber",
    "GRANT UPDATE (layout, geaendert) ON dashboard TO agent_schreiber",
    "GRANT INSERT (art, text, broker_id) ON ereignis TO agent_schreiber",
    "GRANT USAGE ON SEQUENCE auswahl_id_seq, reihe_id_seq, dashboard_id_seq, ereignis_id_seq TO agent_schreiber",
)

# Zeilenregeln auf auswahl: gelten nur für agent_schreiber (der Besitzer der Tabelle ist nicht betroffen).
_REGELN = {
    "agent_lesen": "CREATE POLICY agent_lesen ON auswahl FOR SELECT TO agent_schreiber USING (true)",
    "agent_anlegen": "CREATE POLICY agent_anlegen ON auswahl FOR INSERT TO agent_schreiber "
                     "WITH CHECK (angelegt_von LIKE 'agent/%')",
    "agent_beenden": "CREATE POLICY agent_beenden ON auswahl FOR DELETE TO agent_schreiber "
                     "USING (angelegt_von LIKE 'agent/%')",
}

_SCHUTZ = """
CREATE OR REPLACE FUNCTION reihe_nutzer_schuetzen() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE f text;
BEGIN
  IF current_user <> 'agent_schreiber' THEN
    RETURN NEW;
  END IF;
  FOREACH f IN ARRAY OLD.meta_manuell LOOP
    IF (f = 'name' AND NEW.name IS DISTINCT FROM OLD.name)
       OR (f = 'einheit' AND NEW.einheit IS DISTINCT FROM OLD.einheit)
       OR (f = 'beschreibung' AND NEW.beschreibung IS DISTINCT FROM OLD.beschreibung)
       OR (f = 'raum' AND NEW.raum IS DISTINCT FROM OLD.raum)
       OR (f = 'tags' AND NEW.tags IS DISTINCT FROM OLD.tags)
       OR (f = 'farbe' AND NEW.farbe IS DISTINCT FROM OLD.farbe)
       OR (f = 'art' AND NEW.art IS DISTINCT FROM OLD.art) THEN
      RAISE EXCEPTION 'Feld % hat der Nutzer gesetzt; ein Agent ändert es nicht', f USING ERRCODE = 'insufficient_privilege';
    END IF;
  END LOOP;
  RETURN NEW;
END $$
"""


def agent_einrichten(c: psycopg.Connection, passwort: str | None) -> None:
    if not c.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (ROLLE,)).fetchone():
        c.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(ROLLE)))
        from .db import role_mark
        role_mark(c, ROLLE)
    if passwort:
        c.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(ROLLE), sql.Literal(passwort)))
    for g in _RECHTE:
        c.execute(g)
    c.execute("ALTER TABLE auswahl ENABLE ROW LEVEL SECURITY")
    vorhanden = {r[0] for r in c.execute("SELECT policyname FROM pg_policies WHERE tablename='auswahl'")}
    for name, stmt in _REGELN.items():
        if name not in vorhanden:
            c.execute(stmt)
    c.execute(_SCHUTZ)
    # Älterer Name desselben Auslösers (bis 12/2026): entfernen, damit er nicht doppelt läuft.
    for (alt,) in c.execute("SELECT tgname FROM pg_trigger WHERE tgrelid='reihe'::regclass AND tgname LIKE 'reihe\\_%\\_schuetzen' "
                            "AND tgname <> 'reihe_nutzer_schuetzen'").fetchall():
        c.execute(sql.SQL("DROP TRIGGER IF EXISTS {} ON reihe").format(sql.Identifier(alt)))
        c.execute(sql.SQL("DROP FUNCTION IF EXISTS {}()").format(sql.Identifier(alt)))
    c.execute("CREATE OR REPLACE TRIGGER reihe_nutzer_schuetzen BEFORE UPDATE ON reihe "
              "FOR EACH ROW EXECUTE FUNCTION reihe_nutzer_schuetzen()")
