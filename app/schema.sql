-- Schema mqtt-statistik. Statements are separated by lines "-- ---" (db.apply).
-- Idempotent: running it several times changes nothing.
CREATE EXTENSION IF NOT EXISTS timescaledb;
-- ---
CREATE TABLE IF NOT EXISTS broker (
  id            serial PRIMARY KEY,
  name          text NOT NULL,
  host          text NOT NULL,
  port          integer NOT NULL DEFAULT 1883,
  username      text NOT NULL DEFAULT '',
  password_enc  bytea,
  active         boolean NOT NULL DEFAULT true,
  created      timestamptz NOT NULL DEFAULT now(),
  updated     timestamptz NOT NULL DEFAULT now()
);
-- ---
CREATE TABLE IF NOT EXISTS selection (
  id        serial PRIMARY KEY,
  broker_id integer NOT NULL REFERENCES broker(id) ON DELETE CASCADE,
  pattern    text NOT NULL,
  field      text NOT NULL DEFAULT '',
  type       text NOT NULL DEFAULT 'auto' CHECK (type IN ('auto','number','state')),
  kind       text NOT NULL DEFAULT 'gauge' CHECK (kind IN ('gauge','counter')),
  active     boolean NOT NULL DEFAULT true,
  created  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (broker_id, pattern, field)
);
-- ---
CREATE TABLE IF NOT EXISTS series (
  id           serial PRIMARY KEY,
  broker_id    integer NOT NULL REFERENCES broker(id) ON DELETE CASCADE,
  selection_id   integer REFERENCES selection(id) ON DELETE SET NULL,
  topic        text NOT NULL,
  field         text NOT NULL DEFAULT '',
  type          text NOT NULL DEFAULT 'auto' CHECK (type IN ('auto','number','state')),
  kind          text NOT NULL DEFAULT 'gauge' CHECK (kind IN ('gauge','counter')),
  name         text NOT NULL,
  unit      text NOT NULL DEFAULT '',
  description text NOT NULL DEFAULT '',
  room         text NOT NULL DEFAULT '',
  tags         text[] NOT NULL DEFAULT '{}',
  created     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (broker_id, topic, field)
);
-- ---
CREATE TABLE IF NOT EXISTS reading (
  series_id integer NOT NULL,
  time     timestamptz NOT NULL,
  value     double precision NOT NULL,
  delta    double precision
);
-- ---
SELECT create_hypertable('reading', 'time', chunk_time_interval => INTERVAL '7 days', if_not_exists => true);
-- ---
CREATE UNIQUE INDEX IF NOT EXISTS reading_series_time ON reading (series_id, time DESC);
-- ---
-- Predecessor of each reading (value and time of the previous reading of the same series) for the time-weighted mean of the metrics.
-- A trigger sets them on every INSERT (collector, HTTP ingest, import) and corrects the successor when an
-- older reading arrives later.
ALTER TABLE reading ADD COLUMN IF NOT EXISTS prev_value double precision
-- ---
ALTER TABLE reading ADD COLUMN IF NOT EXISTS prev_time timestamptz
-- ---
CREATE OR REPLACE FUNCTION reading_previous() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.prev_time IS NULL THEN
    SELECT m.value, m.time INTO NEW.prev_value, NEW.prev_time FROM reading m
     WHERE m.series_id = NEW.series_id AND m.time < NEW.time ORDER BY m.time DESC LIMIT 1;
  END IF;
  RETURN NEW;
END $$
-- ---
CREATE OR REPLACE FUNCTION reading_successor() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE reading m SET prev_value = NEW.value, prev_time = NEW.time
   WHERE m.series_id = NEW.series_id
     AND m.time = (SELECT min(n.time) FROM reading n WHERE n.series_id = NEW.series_id AND n.time > NEW.time)
     AND (m.prev_time IS NULL OR m.prev_time < NEW.time);
  RETURN NULL;
END $$
-- ---
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'reading_previous' AND tgrelid = 'reading'::regclass) THEN
    CREATE TRIGGER reading_previous BEFORE INSERT ON reading FOR EACH ROW EXECUTE FUNCTION reading_previous();
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'reading_successor' AND tgrelid = 'reading'::regclass) THEN
    CREATE TRIGGER reading_successor AFTER INSERT ON reading FOR EACH ROW EXECUTE FUNCTION reading_successor();
  END IF;
END $$
-- ---
-- One-time steps after a migration that cannot run inside a transaction (db.apply runs them).
CREATE TABLE IF NOT EXISTS migration (
  name     text PRIMARY KEY,
  created timestamptz NOT NULL DEFAULT now(),
  done timestamptz
)
-- ---
-- Migration to time-weighted metrics: metric views with the old mean (without the column coverage)
-- are replaced. Before that, all existing readings get their predecessor. Metric rows whose raw readings the
-- retention has already deleted could not be recomputed: they move unchanged into metrics_*_archive
-- (nothing is lost). db.apply does the recomputation (refresh over the whole raw-data range) once.
DO $$
DECLARE first timestamptz;
BEGIN
  IF EXISTS (SELECT 1 FROM timescaledb_information.continuous_aggregates
              WHERE view_name = 'metrics_hourly' AND view_definition NOT LIKE '%coverage%') THEN
    UPDATE reading m SET prev_value = x.pw, prev_time = x.pz
      FROM (SELECT series_id, time, lag(value) OVER w AS pw, lag(time) OVER w AS pz FROM reading
             WINDOW w AS (PARTITION BY series_id ORDER BY time)) x
     WHERE m.series_id = x.series_id AND m.time = x.time AND x.pz IS NOT NULL AND m.prev_time IS DISTINCT FROM x.pz;
    SELECT min(time) INTO first FROM reading;
    CREATE TABLE IF NOT EXISTS metrics_hourly_archive AS SELECT * FROM metrics_hourly WITH NO DATA;
    CREATE TABLE IF NOT EXISTS metrics_daily_archive AS SELECT * FROM metrics_daily WITH NO DATA;
    INSERT INTO metrics_hourly_archive SELECT * FROM metrics_hourly WHERE first IS NULL OR bucket + INTERVAL '1 hour' <= first;
    INSERT INTO metrics_daily_archive SELECT * FROM metrics_daily WHERE first IS NULL OR bucket + INTERVAL '1 day' <= first;
    DROP MATERIALIZED VIEW metrics_daily CASCADE;
    DROP MATERIALIZED VIEW metrics_hourly CASCADE;
    INSERT INTO migration (name) VALUES ('metrics_time_weighted_refresh') ON CONFLICT (name) DO UPDATE SET done = NULL;
  END IF;
END $$
-- ---
CREATE TABLE IF NOT EXISTS dashboard (
  id        serial PRIMARY KEY,
  name      text NOT NULL,
  layout    jsonb NOT NULL DEFAULT '{}',
  updated timestamptz NOT NULL DEFAULT now()
);
-- ---
CREATE TABLE IF NOT EXISTS event (
  id        bigserial PRIMARY KEY,
  time      timestamptz NOT NULL DEFAULT now(),
  broker_id integer,
  kind       text NOT NULL,
  text      text NOT NULL DEFAULT ''
);
-- ---
CREATE INDEX IF NOT EXISTS event_time ON event (time DESC);
-- ---
-- Metrics per hour and day. mean is time-weighted: the last value holds until the next one,
-- also across the hour boundary (share from the start of the hour from prev_value/prev_time). For states 0/1 this is the
-- share of time "on". The last value of an hour holds until its end. integral (value times seconds) and coverage
-- (seconds) allow time-weighted means over several hours: sum(integral)/sum(coverage).
-- mean_raw is the former arithmetic mean of the raw values (every value counts the same).
CREATE MATERIALIZED VIEW IF NOT EXISTS metrics_hourly
WITH (timescaledb.continuous) AS
SELECT series_id,
       time_bucket(INTERVAL '1 hour', time) AS bucket,
       min(value) AS minimum, max(value) AS maximum,
       COALESCE((sum(COALESCE(prev_value, 0) * date_part('epoch', time - greatest(COALESCE(prev_time, time), time_bucket(INTERVAL '1 hour', time)))) + last(value, time) * date_part('epoch', (time_bucket(INTERVAL '1 hour', time) + INTERVAL '1 hour') - max(time))) / NULLIF(sum(date_part('epoch', time - greatest(COALESCE(prev_time, time), time_bucket(INTERVAL '1 hour', time)))) + date_part('epoch', (time_bucket(INTERVAL '1 hour', time) + INTERVAL '1 hour') - max(time)), 0), last(value, time)) AS mean,
       count(*) AS count, sum(delta) AS consumption,
       avg(value) AS mean_raw,
       sum(COALESCE(prev_value, 0) * date_part('epoch', time - greatest(COALESCE(prev_time, time), time_bucket(INTERVAL '1 hour', time)))) + last(value, time) * date_part('epoch', (time_bucket(INTERVAL '1 hour', time) + INTERVAL '1 hour') - max(time)) AS integral,
       sum(date_part('epoch', time - greatest(COALESCE(prev_time, time), time_bucket(INTERVAL '1 hour', time)))) + date_part('epoch', (time_bucket(INTERVAL '1 hour', time) + INTERVAL '1 hour') - max(time)) AS coverage
FROM reading
GROUP BY series_id, time_bucket(INTERVAL '1 hour', time)
WITH NO DATA;
-- ---
CREATE MATERIALIZED VIEW IF NOT EXISTS metrics_daily
WITH (timescaledb.continuous) AS
SELECT series_id,
       time_bucket(INTERVAL '1 day', time, '{TIMEZONE}') AS bucket,
       min(value) AS minimum, max(value) AS maximum,
       COALESCE((sum(COALESCE(prev_value, 0) * date_part('epoch', time - greatest(COALESCE(prev_time, time), time_bucket(INTERVAL '1 day', time, '{TIMEZONE}')))) + last(value, time) * date_part('epoch', ((time_bucket(INTERVAL '1 day', time, '{TIMEZONE}') AT TIME ZONE '{TIMEZONE}') + INTERVAL '1 day') AT TIME ZONE '{TIMEZONE}' - max(time))) / NULLIF(sum(date_part('epoch', time - greatest(COALESCE(prev_time, time), time_bucket(INTERVAL '1 day', time, '{TIMEZONE}')))) + date_part('epoch', ((time_bucket(INTERVAL '1 day', time, '{TIMEZONE}') AT TIME ZONE '{TIMEZONE}') + INTERVAL '1 day') AT TIME ZONE '{TIMEZONE}' - max(time)), 0), last(value, time)) AS mean,
       count(*) AS count, sum(delta) AS consumption,
       avg(value) AS mean_raw,
       sum(COALESCE(prev_value, 0) * date_part('epoch', time - greatest(COALESCE(prev_time, time), time_bucket(INTERVAL '1 day', time, '{TIMEZONE}')))) + last(value, time) * date_part('epoch', ((time_bucket(INTERVAL '1 day', time, '{TIMEZONE}') AT TIME ZONE '{TIMEZONE}') + INTERVAL '1 day') AT TIME ZONE '{TIMEZONE}' - max(time)) AS integral,
       sum(date_part('epoch', time - greatest(COALESCE(prev_time, time), time_bucket(INTERVAL '1 day', time, '{TIMEZONE}')))) + date_part('epoch', ((time_bucket(INTERVAL '1 day', time, '{TIMEZONE}') AT TIME ZONE '{TIMEZONE}') + INTERVAL '1 day') AT TIME ZONE '{TIMEZONE}' - max(time)) AS coverage
FROM reading
GROUP BY series_id, time_bucket(INTERVAL '1 day', time, '{TIMEZONE}')
WITH NO DATA;
-- ---
-- The refresh never reaches back more than 80 days (raw-data retention is 90 days):
-- deleted raw values leave the metrics untouched.
SELECT add_continuous_aggregate_policy('metrics_hourly',
  start_offset => INTERVAL '80 days', end_offset => INTERVAL '1 hour',
  schedule_interval => INTERVAL '5 minutes', if_not_exists => true);
-- ---
SELECT add_continuous_aggregate_policy('metrics_daily',
  start_offset => INTERVAL '80 days', end_offset => INTERVAL '1 hour',
  schedule_interval => INTERVAL '15 minutes', if_not_exists => true);
-- ---
SELECT add_retention_policy('reading', INTERVAL '90 days', if_not_exists => true);
-- ---
ALTER MATERIALIZED VIEW metrics_hourly SET (timescaledb.materialized_only = false);
-- ---
ALTER MATERIALIZED VIEW metrics_daily SET (timescaledb.materialized_only = false);
-- ---
-- Automatically prefilled metadata: which fields were filled automatically (meta_auto), from where (meta_source)
-- and which ones the user has ever set (meta_manual, never overwritten).
ALTER TABLE series ADD COLUMN IF NOT EXISTS meta_source text NOT NULL DEFAULT ''
-- ---
ALTER TABLE series ADD COLUMN IF NOT EXISTS meta_auto text[] NOT NULL DEFAULT '{}'
-- ---
ALTER TABLE series ADD COLUMN IF NOT EXISTS meta_manual text[] NOT NULL DEFAULT '{}'
-- ---
-- Line colour per series from the fixed palette (app/colors.py); NULL = automatic by the order in the chart.
ALTER TABLE series ADD COLUMN IF NOT EXISTS color text
-- ---
-- Counter: largest allowed jump per value (NULL = no limit); the collector holds back larger jumps until the next
-- value (outlier or real jump, value.counter_step).
ALTER TABLE series ADD COLUMN IF NOT EXISTS max_jump double precision
-- ---
-- Agents: who created it (user or agent/<name>) and for what purpose.
-- Existing entries come from the human (user; older installations: a name). Agent fields go in meta_agent (never in meta_manual).
ALTER TABLE selection ADD COLUMN IF NOT EXISTS created_by text NOT NULL DEFAULT 'user'
-- ---
ALTER TABLE selection ADD COLUMN IF NOT EXISTS purpose text NOT NULL DEFAULT ''
-- ---
ALTER TABLE series ADD COLUMN IF NOT EXISTS created_by text NOT NULL DEFAULT 'user'
-- ---
ALTER TABLE series ADD COLUMN IF NOT EXISTS purpose text NOT NULL DEFAULT ''
-- ---
ALTER TABLE series ADD COLUMN IF NOT EXISTS meta_agent text[] NOT NULL DEFAULT '{}'
-- ---
ALTER TABLE dashboard ADD COLUMN IF NOT EXISTS created_by text NOT NULL DEFAULT 'user'
-- ---
ALTER TABLE dashboard ADD COLUMN IF NOT EXISTS purpose text NOT NULL DEFAULT ''
-- ---
-- The topic tree survives restarts: per topic only the last value, no history.
-- source = host:port of the broker when seen; after the target changes, the collector loads only matching rows.
CREATE TABLE IF NOT EXISTS topic_tree (
  broker_id integer NOT NULL REFERENCES broker(id) ON DELETE CASCADE,
  topic     text NOT NULL,
  source    text NOT NULL DEFAULT '',
  first_seen  timestamptz NOT NULL,
  time      timestamptz NOT NULL,
  value      text NOT NULL DEFAULT '',
  type       text NOT NULL DEFAULT 'text',
  fields    jsonb,
  count    bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (broker_id, topic)
)
-- ---
-- HTTP ingest: a source is an entry in broker with type='http' (same series, metrics, charts, MCP).
-- Key only as SHA-256 (the plain text is shown once), allowed sender addresses, direct recording, rate limit.
ALTER TABLE broker ADD COLUMN IF NOT EXISTS type text NOT NULL DEFAULT 'mqtt'
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS key_hash text
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS key_renewed timestamptz
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS allowed_ips text[] NOT NULL DEFAULT '{}'
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS direct boolean NOT NULL DEFAULT false
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS rate_per_minute integer NOT NULL DEFAULT 600
-- ---
CREATE UNIQUE INDEX IF NOT EXISTS broker_key_hash ON broker (key_hash) WHERE key_hash IS NOT NULL
-- ---
-- Names an HTTP source has ever sent (counterpart of the topic tree in the collector's RAM, persistent here).
CREATE TABLE IF NOT EXISTS ingest_name (
  broker_id   integer NOT NULL REFERENCES broker(id) ON DELETE CASCADE,
  name        text NOT NULL,
  last_value     text NOT NULL DEFAULT '',
  type         text NOT NULL DEFAULT 'number',
  time        timestamptz NOT NULL DEFAULT now(),
  count      bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (broker_id, name)
)
-- ---
-- First seen (like topic_tree.first_seen): agents find new names (wait_for_topic with prefix).
ALTER TABLE ingest_name ADD COLUMN IF NOT EXISTS first_seen timestamptz NOT NULL DEFAULT now()
-- ---
-- New entries without an agent belong to the human: 'user' (older rows keep their value).
ALTER TABLE selection ALTER COLUMN created_by SET DEFAULT 'user'
-- ---
ALTER TABLE series ALTER COLUMN created_by SET DEFAULT 'user'
-- ---
ALTER TABLE dashboard ALTER COLUMN created_by SET DEFAULT 'user'
-- ---
-- Settings the UI changes (e.g. MCP on/off, hash of the MCP key).
CREATE TABLE IF NOT EXISTS setting (
  key text PRIMARY KEY,
  value       jsonb NOT NULL,
  updated  timestamptz NOT NULL DEFAULT now()
)
-- ---
-- Login (LOGIN=on): users with password hash (argon2id), sessions only as SHA-256 of the cookie.
CREATE TABLE IF NOT EXISTS app_user (
  id            serial PRIMARY KEY,
  name          text NOT NULL UNIQUE,
  hash          text NOT NULL,
  must_change boolean NOT NULL DEFAULT true,
  created      timestamptz NOT NULL DEFAULT now(),
  updated     timestamptz NOT NULL DEFAULT now()
)
-- ---
CREATE TABLE IF NOT EXISTS session (
  token_hash  text PRIMARY KEY,
  user_id integer NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
  created    timestamptz NOT NULL DEFAULT now(),
  expires      timestamptz NOT NULL
)
-- ---
-- Consumption and cost (app/cost.py). direction: consumption (consumption costs money) or generation (generation or
-- feed-in earns revenue, e.g. PV). Price per counter: none, fixed (price_fixed in euro per unit of the counter) or from
-- a price series (price_series; its values count in cent or euro per unit, price_unit). The currency is always euro.
ALTER TABLE series ADD COLUMN IF NOT EXISTS direction text NOT NULL DEFAULT 'consumption' CHECK (direction IN ('consumption','generation'))
-- ---
ALTER TABLE series ADD COLUMN IF NOT EXISTS price_kind text NOT NULL DEFAULT 'none' CHECK (price_kind IN ('none','fixed','series'))
-- ---
ALTER TABLE series ADD COLUMN IF NOT EXISTS price_fixed double precision CHECK (price_fixed IS NULL OR price_fixed >= 0)
-- ---
ALTER TABLE series ADD COLUMN IF NOT EXISTS price_series integer REFERENCES series(id) ON DELETE SET NULL
-- ---
ALTER TABLE series ADD COLUMN IF NOT EXISTS price_unit text NOT NULL DEFAULT 'ct' CHECK (price_unit IN ('ct','eur'))
-- ---
-- Home Assistant as a source (12/2026): an entry in broker with type='ha'. host = address of HA (http(s)://…),
-- password_enc = long-lived access token (Fernet, like the broker password). In the add-on: host = http://supervisor/core
-- without a stored token (the collector takes SUPERVISOR_TOKEN from the environment). ha_states: mapping of
-- state texts to 1/0 (NULL = default from app/collector/ha.py).
ALTER TABLE broker ADD COLUMN IF NOT EXISTS ha_states jsonb
-- ---
-- Extra information per topic in the tree (Home Assistant: display name, area, entity_id, unit, classes).
ALTER TABLE topic_tree ADD COLUMN IF NOT EXISTS info jsonb
