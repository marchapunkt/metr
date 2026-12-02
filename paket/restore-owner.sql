-- After a restore on your own database server (README, "Using your own database server"): a superuser restores the
-- backup, because the TimescaleDB catalog belongs to the extension owner. The restored tables then belong to that
-- superuser. This script gives the METR objects in the schema public back to the METR user, so METR can update its
-- schema at the next start. It touches only the schema public of the current database, never the extension itself.
--   psql -v owner=metr -d metr -f restore-owner.sql        (run as the superuser that did the restore)
\set ON_ERROR_STOP on
SELECT set_config('metr.owner', :'owner', false);
DO $$
DECLARE
  r record;
  new_owner text := current_setting('metr.owner');
BEGIN
  -- tables (hypertables pass the owner on to their chunks), views and continuous aggregates
  FOR r IN
    SELECT c.relname, c.relkind,
           EXISTS (SELECT 1 FROM timescaledb_information.continuous_aggregates a
                   WHERE a.view_schema = 'public' AND a.view_name = c.relname) AS cagg
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')
      AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')
  LOOP
    EXECUTE format('ALTER %s public.%I OWNER TO %I',
                   CASE WHEN r.cagg OR r.relkind = 'm' THEN 'MATERIALIZED VIEW'
                        WHEN r.relkind = 'v' THEN 'VIEW' ELSE 'TABLE' END, r.relname, new_owner);
  END LOOP;
  -- sequences that no table owns (owned ones follow their table)
  FOR r IN
    SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'S'
      AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype IN ('a', 'i', 'e'))
  LOOP
    EXECUTE format('ALTER SEQUENCE public.%I OWNER TO %I', r.relname, new_owner);
  END LOOP;
  -- functions (for example the trigger function of METR)
  FOR r IN
    SELECT p.oid::regprocedure AS f FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public' AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
  LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO %I', r.f, new_owner);
  END LOOP;
END $$;
