"""Database role agent_writer for the writing MCP tools.

Exactly the rights needed, nothing else:
- Read: series, values, metrics, selections, dashboards, topic tree, names of the HTTP inputs (ingest_name);
  on broker only id, name, active, type (never credentials, never the key hash or allowed addresses of an HTTP source).
- Selection: create and delete (= end a recording), row rule: only entries with created_by 'agent/...'.
- Series: create and change only the metadata columns; meta_manual cannot be changed, and a trigger
  prevents the role from changing a field the user has set (second lock next to the tool logic).
- Dashboard: create and change layout; no delete.
- Event: insert (traceability).
No right to write/delete reading, delete series/dashboard/broker, or read event.

Everything is idempotent and runs on every app start (db.apply). Roles are cluster-wide and are not in the
pg_dump: create them before a restore (see section Backup of the README).
"""
import psycopg
from psycopg import sql

ROLE = "agent_writer"

_RIGHTS = (
    "GRANT SELECT ON series, reading, metrics_hourly, metrics_daily, selection, dashboard, topic_tree, ingest_name "
    "TO agent_writer",
    "GRANT SELECT (id, name, active, type) ON broker TO agent_writer",
    "GRANT INSERT (broker_id, pattern, field, type, kind, created_by, purpose) ON selection TO agent_writer",
    "GRANT DELETE ON selection TO agent_writer",
    "GRANT INSERT (broker_id, selection_id, topic, field, type, kind, name, unit, description, room, tags, created_by, "
    "purpose, meta_agent) ON series TO agent_writer",
    "GRANT UPDATE (selection_id, name, unit, description, room, tags, color, kind, meta_auto, meta_agent, meta_source) ON series TO agent_writer",
    "GRANT INSERT (name, layout, created_by, purpose) ON dashboard TO agent_writer",
    "GRANT UPDATE (layout, updated) ON dashboard TO agent_writer",
    "GRANT INSERT (kind, text, broker_id) ON event TO agent_writer",
    "GRANT USAGE ON SEQUENCE selection_id_seq, series_id_seq, dashboard_id_seq, event_id_seq TO agent_writer",
)

# Row rules on selection: apply only to agent_writer (the table owner is not affected).
_RULES = {
    "read_agent": "CREATE POLICY read_agent ON selection FOR SELECT TO agent_writer USING (true)",
    "create_agent": "CREATE POLICY create_agent ON selection FOR INSERT TO agent_writer "
                     "WITH CHECK (created_by LIKE 'agent/%')",
    "stop_agent": "CREATE POLICY stop_agent ON selection FOR DELETE TO agent_writer "
                     "USING (created_by LIKE 'agent/%')",
}

_PROTECT = """
CREATE OR REPLACE FUNCTION protect_user_series() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE f text;
BEGIN
  IF current_user <> 'agent_writer' THEN
    RETURN NEW;
  END IF;
  FOREACH f IN ARRAY OLD.meta_manual LOOP
    IF (f = 'name' AND NEW.name IS DISTINCT FROM OLD.name)
       OR (f = 'unit' AND NEW.unit IS DISTINCT FROM OLD.unit)
       OR (f = 'description' AND NEW.description IS DISTINCT FROM OLD.description)
       OR (f = 'room' AND NEW.room IS DISTINCT FROM OLD.room)
       OR (f = 'tags' AND NEW.tags IS DISTINCT FROM OLD.tags)
       OR (f = 'color' AND NEW.color IS DISTINCT FROM OLD.color)
       OR (f = 'kind' AND NEW.kind IS DISTINCT FROM OLD.kind) THEN
      RAISE EXCEPTION 'Field % was set by the user; an agent does not change it', f USING ERRCODE = 'insufficient_privilege';
    END IF;
  END LOOP;
  RETURN NEW;
END $$
"""


def set_up_agent(c: psycopg.Connection, password: str | None) -> None:
    if not c.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (ROLE,)).fetchone():
        c.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(ROLE)))
        from .db import role_mark
        role_mark(c, ROLE)
    if password:
        c.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(ROLE), sql.Literal(password)))
    for g in _RIGHTS:
        c.execute(g)
    c.execute("ALTER TABLE selection ENABLE ROW LEVEL SECURITY")
    present = {r[0] for r in c.execute("SELECT policyname FROM pg_policies WHERE tablename='selection'")}
    for name, stmt in _RULES.items():
        if name not in present:
            c.execute(stmt)
    c.execute(_PROTECT)
    c.execute("CREATE OR REPLACE TRIGGER protect_user_series BEFORE UPDATE ON series "
              "FOR EACH ROW EXECUTE FUNCTION protect_user_series()")
