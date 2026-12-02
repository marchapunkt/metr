-- Schema mqtt-statistik. Anweisungen sind durch Zeilen "-- ---" getrennt (db.anwenden).
-- Idempotent: mehrfaches Ausführen ändert nichts.
CREATE EXTENSION IF NOT EXISTS timescaledb;
-- ---
CREATE TABLE IF NOT EXISTS broker (
  id            serial PRIMARY KEY,
  name          text NOT NULL,
  host          text NOT NULL,
  port          integer NOT NULL DEFAULT 1883,
  benutzer      text NOT NULL DEFAULT '',
  passwort_enc  bytea,
  aktiv         boolean NOT NULL DEFAULT true,
  erstellt      timestamptz NOT NULL DEFAULT now(),
  geaendert     timestamptz NOT NULL DEFAULT now()
);
-- ---
CREATE TABLE IF NOT EXISTS auswahl (
  id        serial PRIMARY KEY,
  broker_id integer NOT NULL REFERENCES broker(id) ON DELETE CASCADE,
  muster    text NOT NULL,
  feld      text NOT NULL DEFAULT '',
  typ       text NOT NULL DEFAULT 'auto' CHECK (typ IN ('auto','zahl','zustand')),
  art       text NOT NULL DEFAULT 'momentwert' CHECK (art IN ('momentwert','zaehler')),
  aktiv     boolean NOT NULL DEFAULT true,
  erstellt  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (broker_id, muster, feld)
);
-- ---
CREATE TABLE IF NOT EXISTS reihe (
  id           serial PRIMARY KEY,
  broker_id    integer NOT NULL REFERENCES broker(id) ON DELETE CASCADE,
  auswahl_id   integer REFERENCES auswahl(id) ON DELETE SET NULL,
  topic        text NOT NULL,
  feld         text NOT NULL DEFAULT '',
  typ          text NOT NULL DEFAULT 'auto' CHECK (typ IN ('auto','zahl','zustand')),
  art          text NOT NULL DEFAULT 'momentwert' CHECK (art IN ('momentwert','zaehler')),
  name         text NOT NULL,
  einheit      text NOT NULL DEFAULT '',
  beschreibung text NOT NULL DEFAULT '',
  raum         text NOT NULL DEFAULT '',
  tags         text[] NOT NULL DEFAULT '{}',
  erstellt     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (broker_id, topic, feld)
);
-- ---
CREATE TABLE IF NOT EXISTS messwert (
  reihe_id integer NOT NULL,
  zeit     timestamptz NOT NULL,
  wert     double precision NOT NULL,
  delta    double precision
);
-- ---
SELECT create_hypertable('messwert', 'zeit', chunk_time_interval => INTERVAL '7 days', if_not_exists => true);
-- ---
CREATE UNIQUE INDEX IF NOT EXISTS messwert_reihe_zeit ON messwert (reihe_id, zeit DESC);
-- ---
-- Vorgänger je Messwert (Wert und Zeit des vorigen Werts derselben Reihe) für das zeitgewichtete Mittel der Kennzahlen.
-- Ein Trigger setzt sie bei jedem INSERT (Collector, HTTP-Eingang, Import) und berichtigt den Nachfolger, wenn ein
-- älterer Wert später eintrifft.
ALTER TABLE messwert ADD COLUMN IF NOT EXISTS vorher_wert double precision
-- ---
ALTER TABLE messwert ADD COLUMN IF NOT EXISTS vorher_zeit timestamptz
-- ---
CREATE OR REPLACE FUNCTION messwert_vorher() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.vorher_zeit IS NULL THEN
    SELECT m.wert, m.zeit INTO NEW.vorher_wert, NEW.vorher_zeit FROM messwert m
     WHERE m.reihe_id = NEW.reihe_id AND m.zeit < NEW.zeit ORDER BY m.zeit DESC LIMIT 1;
  END IF;
  RETURN NEW;
END $$
-- ---
CREATE OR REPLACE FUNCTION messwert_nachfolger() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE messwert m SET vorher_wert = NEW.wert, vorher_zeit = NEW.zeit
   WHERE m.reihe_id = NEW.reihe_id
     AND m.zeit = (SELECT min(n.zeit) FROM messwert n WHERE n.reihe_id = NEW.reihe_id AND n.zeit > NEW.zeit)
     AND (m.vorher_zeit IS NULL OR m.vorher_zeit < NEW.zeit);
  RETURN NULL;
END $$
-- ---
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'messwert_vorher' AND tgrelid = 'messwert'::regclass) THEN
    CREATE TRIGGER messwert_vorher BEFORE INSERT ON messwert FOR EACH ROW EXECUTE FUNCTION messwert_vorher();
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'messwert_nachfolger' AND tgrelid = 'messwert'::regclass) THEN
    CREATE TRIGGER messwert_nachfolger AFTER INSERT ON messwert FOR EACH ROW EXECUTE FUNCTION messwert_nachfolger();
  END IF;
END $$
-- ---
-- Einmalige Schritte nach einer Migration, die nicht in einer Transaktion laufen können (db.anwenden führt sie aus).
CREATE TABLE IF NOT EXISTS migration (
  name     text PRIMARY KEY,
  angelegt timestamptz NOT NULL DEFAULT now(),
  erledigt timestamptz
)
-- ---
-- Migration auf zeitgewichtete Kennzahlen: Kennzahl-Sichten mit dem alten Mittel (ohne Spalte abdeckung)
-- werden ersetzt. Vorher bekommen alle vorhandenen Messwerte ihren Vorgänger. Kennzahl-Zeilen, deren Rohwerte die
-- Aufbewahrung schon gelöscht hat, könnten nicht neu berechnet werden: sie kommen unverändert in kennzahl_*_archiv
-- (nichts geht verloren). Die Neuberechnung (Auffrischen über den ganzen Rohwert-Zeitraum) macht db.anwenden einmalig.
DO $$
DECLARE erster timestamptz;
BEGIN
  IF EXISTS (SELECT 1 FROM timescaledb_information.continuous_aggregates
              WHERE view_name = 'kennzahl_stunde' AND view_definition NOT LIKE '%abdeckung%') THEN
    UPDATE messwert m SET vorher_wert = x.pw, vorher_zeit = x.pz
      FROM (SELECT reihe_id, zeit, lag(wert) OVER w AS pw, lag(zeit) OVER w AS pz FROM messwert
             WINDOW w AS (PARTITION BY reihe_id ORDER BY zeit)) x
     WHERE m.reihe_id = x.reihe_id AND m.zeit = x.zeit AND x.pz IS NOT NULL AND m.vorher_zeit IS DISTINCT FROM x.pz;
    SELECT min(zeit) INTO erster FROM messwert;
    CREATE TABLE IF NOT EXISTS kennzahl_stunde_archiv AS SELECT * FROM kennzahl_stunde WITH NO DATA;
    CREATE TABLE IF NOT EXISTS kennzahl_tag_archiv AS SELECT * FROM kennzahl_tag WITH NO DATA;
    INSERT INTO kennzahl_stunde_archiv SELECT * FROM kennzahl_stunde WHERE erster IS NULL OR bucket + INTERVAL '1 hour' <= erster;
    INSERT INTO kennzahl_tag_archiv SELECT * FROM kennzahl_tag WHERE erster IS NULL OR bucket + INTERVAL '1 day' <= erster;
    DROP MATERIALIZED VIEW kennzahl_tag CASCADE;
    DROP MATERIALIZED VIEW kennzahl_stunde CASCADE;
    INSERT INTO migration (name) VALUES ('kennzahl_zeitmittel_auffrischen') ON CONFLICT (name) DO UPDATE SET erledigt = NULL;
  END IF;
END $$
-- ---
CREATE TABLE IF NOT EXISTS dashboard (
  id        serial PRIMARY KEY,
  name      text NOT NULL,
  layout    jsonb NOT NULL DEFAULT '{}',
  geaendert timestamptz NOT NULL DEFAULT now()
);
-- ---
CREATE TABLE IF NOT EXISTS ereignis (
  id        bigserial PRIMARY KEY,
  zeit      timestamptz NOT NULL DEFAULT now(),
  broker_id integer,
  art       text NOT NULL,
  text      text NOT NULL DEFAULT ''
);
-- ---
CREATE INDEX IF NOT EXISTS ereignis_zeit ON ereignis (zeit DESC);
-- ---
-- Kennzahlen je Stunde und Tag. mittel ist zeitgewichtet: der letzte Wert gilt bis zum nächsten,
-- auch über die Stundengrenze (Anteil ab Beginn der Stunde aus vorher_wert/vorher_zeit). Bei Zuständen 0/1 ist das der
-- Zeitanteil "ein". Der letzte Wert einer Stunde gilt bis zu ihrem Ende. integral (Wert mal Sekunden) und abdeckung
-- (Sekunden) erlauben zeitgewichtete Mittel über mehrere Stunden: sum(integral)/sum(abdeckung).
-- mittel_werte ist das bisherige arithmetische Mittel der Rohwerte (jeder Wert zählt gleich).
CREATE MATERIALIZED VIEW IF NOT EXISTS kennzahl_stunde
WITH (timescaledb.continuous) AS
SELECT reihe_id,
       time_bucket(INTERVAL '1 hour', zeit) AS bucket,
       min(wert) AS minimum, max(wert) AS maximum,
       COALESCE((sum(COALESCE(vorher_wert, 0) * date_part('epoch', zeit - greatest(COALESCE(vorher_zeit, zeit), time_bucket(INTERVAL '1 hour', zeit)))) + last(wert, zeit) * date_part('epoch', (time_bucket(INTERVAL '1 hour', zeit) + INTERVAL '1 hour') - max(zeit))) / NULLIF(sum(date_part('epoch', zeit - greatest(COALESCE(vorher_zeit, zeit), time_bucket(INTERVAL '1 hour', zeit)))) + date_part('epoch', (time_bucket(INTERVAL '1 hour', zeit) + INTERVAL '1 hour') - max(zeit)), 0), last(wert, zeit)) AS mittel,
       count(*) AS anzahl, sum(delta) AS verbrauch,
       avg(wert) AS mittel_werte,
       sum(COALESCE(vorher_wert, 0) * date_part('epoch', zeit - greatest(COALESCE(vorher_zeit, zeit), time_bucket(INTERVAL '1 hour', zeit)))) + last(wert, zeit) * date_part('epoch', (time_bucket(INTERVAL '1 hour', zeit) + INTERVAL '1 hour') - max(zeit)) AS integral,
       sum(date_part('epoch', zeit - greatest(COALESCE(vorher_zeit, zeit), time_bucket(INTERVAL '1 hour', zeit)))) + date_part('epoch', (time_bucket(INTERVAL '1 hour', zeit) + INTERVAL '1 hour') - max(zeit)) AS abdeckung
FROM messwert
GROUP BY reihe_id, time_bucket(INTERVAL '1 hour', zeit)
WITH NO DATA;
-- ---
CREATE MATERIALIZED VIEW IF NOT EXISTS kennzahl_tag
WITH (timescaledb.continuous) AS
SELECT reihe_id,
       time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}') AS bucket,
       min(wert) AS minimum, max(wert) AS maximum,
       COALESCE((sum(COALESCE(vorher_wert, 0) * date_part('epoch', zeit - greatest(COALESCE(vorher_zeit, zeit), time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}')))) + last(wert, zeit) * date_part('epoch', ((time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}') AT TIME ZONE '{ZEITZONE}') + INTERVAL '1 day') AT TIME ZONE '{ZEITZONE}' - max(zeit))) / NULLIF(sum(date_part('epoch', zeit - greatest(COALESCE(vorher_zeit, zeit), time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}')))) + date_part('epoch', ((time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}') AT TIME ZONE '{ZEITZONE}') + INTERVAL '1 day') AT TIME ZONE '{ZEITZONE}' - max(zeit)), 0), last(wert, zeit)) AS mittel,
       count(*) AS anzahl, sum(delta) AS verbrauch,
       avg(wert) AS mittel_werte,
       sum(COALESCE(vorher_wert, 0) * date_part('epoch', zeit - greatest(COALESCE(vorher_zeit, zeit), time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}')))) + last(wert, zeit) * date_part('epoch', ((time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}') AT TIME ZONE '{ZEITZONE}') + INTERVAL '1 day') AT TIME ZONE '{ZEITZONE}' - max(zeit)) AS integral,
       sum(date_part('epoch', zeit - greatest(COALESCE(vorher_zeit, zeit), time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}')))) + date_part('epoch', ((time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}') AT TIME ZONE '{ZEITZONE}') + INTERVAL '1 day') AT TIME ZONE '{ZEITZONE}' - max(zeit)) AS abdeckung
FROM messwert
GROUP BY reihe_id, time_bucket(INTERVAL '1 day', zeit, '{ZEITZONE}')
WITH NO DATA;
-- ---
-- Auffrischung reicht nie über 80 Tage zurück (Aufbewahrung Rohwerte 90 Tage):
-- gelöschte Rohwerte lassen die Kennzahlen unberührt.
SELECT add_continuous_aggregate_policy('kennzahl_stunde',
  start_offset => INTERVAL '80 days', end_offset => INTERVAL '1 hour',
  schedule_interval => INTERVAL '5 minutes', if_not_exists => true);
-- ---
SELECT add_continuous_aggregate_policy('kennzahl_tag',
  start_offset => INTERVAL '80 days', end_offset => INTERVAL '1 hour',
  schedule_interval => INTERVAL '15 minutes', if_not_exists => true);
-- ---
SELECT add_retention_policy('messwert', INTERVAL '90 days', if_not_exists => true);
-- ---
ALTER MATERIALIZED VIEW kennzahl_stunde SET (timescaledb.materialized_only = false);
-- ---
ALTER MATERIALIZED VIEW kennzahl_tag SET (timescaledb.materialized_only = false);
-- ---
-- Automatisch vorbelegte Metadaten: welche Felder automatisch gefüllt wurden (meta_auto), woher (meta_quelle)
-- und welche der Nutzer je selbst gesetzt hat (meta_manuell, wird nie überschrieben).
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS meta_quelle text NOT NULL DEFAULT ''
-- ---
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS meta_auto text[] NOT NULL DEFAULT '{}'
-- ---
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS meta_manuell text[] NOT NULL DEFAULT '{}'
-- ---
-- Linienfarbe je Reihe aus der festen Palette (app/farben.py); NULL = automatisch nach der Reihenfolge im Diagramm.
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS farbe text
-- ---
-- Zähler: größter erlaubter Sprung je Wert (NULL = keine Grenze); größere Sprünge hält der Collector bis zum nächsten
-- Wert zurück (Ausreißer oder echter Sprung, wert.zaehler_schritt).
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS max_sprung double precision
-- ---
-- Agenten: Wer hat angelegt (nutzer oder agent/<name>) und wozu.
-- Bestehende Einträge stammen vom Menschen (nutzer; ältere Installationen: ein Name). Agenten-Felder in meta_agent (nie in meta_manuell).
ALTER TABLE auswahl ADD COLUMN IF NOT EXISTS angelegt_von text NOT NULL DEFAULT 'nutzer'
-- ---
ALTER TABLE auswahl ADD COLUMN IF NOT EXISTS zweck text NOT NULL DEFAULT ''
-- ---
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS angelegt_von text NOT NULL DEFAULT 'nutzer'
-- ---
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS zweck text NOT NULL DEFAULT ''
-- ---
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS meta_agent text[] NOT NULL DEFAULT '{}'
-- ---
ALTER TABLE dashboard ADD COLUMN IF NOT EXISTS angelegt_von text NOT NULL DEFAULT 'nutzer'
-- ---
ALTER TABLE dashboard ADD COLUMN IF NOT EXISTS zweck text NOT NULL DEFAULT ''
-- ---
-- Topic-Baum übersteht Neustarts: je Topic nur der letzte Wert, kein Verlauf.
-- quelle = host:port des Brokers beim Sehen; nach einem Wechsel des Ziels lädt der Collector nur passende Zeilen.
CREATE TABLE IF NOT EXISTS topic_baum (
  broker_id integer NOT NULL REFERENCES broker(id) ON DELETE CASCADE,
  topic     text NOT NULL,
  quelle    text NOT NULL DEFAULT '',
  erstmals  timestamptz NOT NULL,
  zeit      timestamptz NOT NULL,
  wert      text NOT NULL DEFAULT '',
  typ       text NOT NULL DEFAULT 'text',
  felder    jsonb,
  anzahl    bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (broker_id, topic)
)
-- ---
-- HTTP-Eingang: eine Quelle ist ein Eintrag in broker mit typ='http' (gleiche Reihen, Kennzahlen, Diagramme, MCP).
-- Schlüssel nur als SHA-256 (Klartext wird einmal angezeigt), erlaubte Absender-Adressen, direkte Aufzeichnung, Rate-Limit.
ALTER TABLE broker ADD COLUMN IF NOT EXISTS typ text NOT NULL DEFAULT 'mqtt'
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS schluessel_hash text
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS schluessel_erneuert timestamptz
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS erlaubte_ips text[] NOT NULL DEFAULT '{}'
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS direkt boolean NOT NULL DEFAULT false
-- ---
ALTER TABLE broker ADD COLUMN IF NOT EXISTS rate_pro_minute integer NOT NULL DEFAULT 600
-- ---
CREATE UNIQUE INDEX IF NOT EXISTS broker_schluessel_hash ON broker (schluessel_hash) WHERE schluessel_hash IS NOT NULL
-- ---
-- Namen, die eine HTTP-Quelle je gesendet hat (Gegenstück zum Topic-Baum im RAM des Collectors, hier dauerhaft).
CREATE TABLE IF NOT EXISTS eingang_name (
  broker_id   integer NOT NULL REFERENCES broker(id) ON DELETE CASCADE,
  name        text NOT NULL,
  letzter     text NOT NULL DEFAULT '',
  typ         text NOT NULL DEFAULT 'zahl',
  zeit        timestamptz NOT NULL DEFAULT now(),
  anzahl      bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (broker_id, name)
)
-- ---
-- Erstmals gesehen (wie topic_baum.erstmals): Agenten finden neue Namen (auf_topic_warten mit praefix).
ALTER TABLE eingang_name ADD COLUMN IF NOT EXISTS erstmals timestamptz NOT NULL DEFAULT now()
-- ---
-- Neue Einträge ohne Agent gehören dem Menschen: 'nutzer' (ältere Zeilen behalten ihren Wert).
ALTER TABLE auswahl ALTER COLUMN angelegt_von SET DEFAULT 'nutzer'
-- ---
ALTER TABLE reihe ALTER COLUMN angelegt_von SET DEFAULT 'nutzer'
-- ---
ALTER TABLE dashboard ALTER COLUMN angelegt_von SET DEFAULT 'nutzer'
-- ---
-- Einstellungen, die die Oberfläche ändert (z. B. MCP an/aus, Hash des MCP-Schlüssels).
CREATE TABLE IF NOT EXISTS einstellung (
  schluessel text PRIMARY KEY,
  wert       jsonb NOT NULL,
  geaendert  timestamptz NOT NULL DEFAULT now()
)
-- ---
-- Anmeldung (LOGIN=an): Benutzer mit Passwort-Hash (argon2id), Sitzungen nur als SHA-256 des Cookies.
CREATE TABLE IF NOT EXISTS benutzer (
  id            serial PRIMARY KEY,
  name          text NOT NULL UNIQUE,
  hash          text NOT NULL,
  muss_wechseln boolean NOT NULL DEFAULT true,
  erstellt      timestamptz NOT NULL DEFAULT now(),
  geaendert     timestamptz NOT NULL DEFAULT now()
)
-- ---
CREATE TABLE IF NOT EXISTS sitzung (
  token_hash  text PRIMARY KEY,
  benutzer_id integer NOT NULL REFERENCES benutzer(id) ON DELETE CASCADE,
  erstellt    timestamptz NOT NULL DEFAULT now(),
  ablauf      timestamptz NOT NULL
)
-- ---
-- Verbrauch und Kosten (app/kosten.py). richtung: bezug (Verbrauch kostet) oder erzeugung (Erzeugung oder
-- Einspeisung bringt Ertrag, z. B. PV). Preis je Zähler: ohne, fest (preis_fest in Euro je Einheit des Zählers) oder aus
-- einer Preisreihe (preis_reihe; ihre Werte gelten in Cent oder Euro je Einheit, preis_einheit). Währung ist immer Euro.
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS richtung text NOT NULL DEFAULT 'bezug' CHECK (richtung IN ('bezug','erzeugung'))
-- ---
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS preis_art text NOT NULL DEFAULT 'ohne' CHECK (preis_art IN ('ohne','fest','reihe'))
-- ---
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS preis_fest double precision CHECK (preis_fest IS NULL OR preis_fest >= 0)
-- ---
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS preis_reihe integer REFERENCES reihe(id) ON DELETE SET NULL
-- ---
ALTER TABLE reihe ADD COLUMN IF NOT EXISTS preis_einheit text NOT NULL DEFAULT 'ct' CHECK (preis_einheit IN ('ct','eur'))
-- ---
-- Home Assistant als Quelle (12/2026): ein Eintrag in broker mit typ='ha'. host = Adresse von HA (http(s)://…),
-- passwort_enc = langlebiges Zugangstoken (Fernet wie das Broker-Passwort). Im Add-on: host = http://supervisor/core
-- ohne gespeichertes Token (der Collector nimmt SUPERVISOR_TOKEN aus der Umgebung). ha_zustaende: Abbildung von
-- Zustandstexten auf 1/0 (NULL = Standard aus app/collector/ha.py).
ALTER TABLE broker ADD COLUMN IF NOT EXISTS ha_zustaende jsonb
-- ---
-- Zusatzangaben je Topic im Baum (Home Assistant: Anzeigename, Bereich, entity_id, Einheit, Klassen).
ALTER TABLE topic_baum ADD COLUMN IF NOT EXISTS info jsonb
