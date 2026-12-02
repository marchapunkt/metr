# Glossary

METR uses one English word for each concept, in the code, the database, the API, the MCP tools and the UI.
Use these words when you name things. The German UI texts (`web/src/i18n/de.ts`, German part of `app/i18n.py`)
use the German words in the right column; everything else in the repository is English.

When a German word appears in the right column, it is only there to help translators and maintainers who know the
German UI. Do not use it in code.

## Data and recording

| Code term | Meaning | German UI word |
|---|---|---|
| broker | an MQTT broker; the table `broker` also holds HTTP and Home Assistant sources (`type` = `mqtt`, `http`, `ha`) | Broker |
| source | anything that delivers values: an MQTT broker, an HTTP ingest source, Home Assistant | Quelle |
| ingest | receiving values by HTTP (`/ingest/{key}/{name}`); an *ingest name* is a name an HTTP source has sent | Eingang |
| topic, topic tree | MQTT topic; the tree of all topics seen (`topic_tree`) | Topic, Topic-Baum |
| selection | a rule that says which topics (pattern + field) are recorded | Auswahl |
| recording, record | storing the values of a series; starting/stopping a selection | Aufzeichnung, aufzeichnen |
| series (plural: series) | one recorded value over time: topic + field of one source | Reihe |
| reading | one stored value of a series (table `reading`: `series_id`, `time`, `value`, `delta`) | Messwert |
| raw values | the readings before aggregation | Rohwerte |
| field | a value inside a JSON payload (`field` = JSON path) | Feld |
| type | value type of a series: `auto`, `number`, `state` (topic tree also `json`, `text`) | Typ: auto, Zahl, Zustand |
| kind | how a series behaves: `gauge` (instant value) or `counter` (growing total, e.g. kWh) | Art: Momentwert, Zähler |
| state, states | text states mapped to 1/0 (on/off) | Zustand, Zustände |
| unit | physical unit of a series | Einheit |
| room | room of a series | Raum |
| color | line color of a series | Farbe |
| max jump | largest allowed step of a counter (`max_jump`) | maximaler Sprung |
| metadata (`meta_auto`, `meta_manual`, `meta_agent`, `meta_source`) | name, unit, description, room, tags, color; who set them | Metadaten |
| created by (`created_by`), purpose | `user` or `agent/<name>`, and why | angelegt von, Zweck |

## Metrics and evaluation

| Code term | Meaning | German UI word |
|---|---|---|
| metric, metrics | aggregated values per hour/day: `min`, `max`, `mean`, `count`, `consumption`, `coverage` | Kennzahl, Kennzahlen |
| metrics_hourly, metrics_daily | the two continuous aggregates | Stunden-/Tageskennzahlen |
| mean | time-weighted mean; `mean_raw` is the plain average of the raw values | Mittel |
| coverage | seconds covered by values in a bucket | Abdeckung |
| consumption | sum of counter deltas | Verbrauch |
| generation, direction | `direction` of a counter: `consumption` or `generation` (feed-in, PV) | Bezug, Erzeugung, Richtung |
| price, cost, earnings | price per unit (`price_kind`: `none`, `fixed`, `series`; `price_unit`: `ct`, `eur`), resulting cost or earnings | Preis, Kosten, Ertrag |
| time range (`range`, `start`, `end`) | the period shown or queried | Zeitraum, von, bis |
| interval | bar interval of a chart: `hour`, `day`, `week`, `month`, `year`, `auto` | Raster |
| comparison | compare with `previous_day`, `previous_week`, `previous_month`, `previous_year` | Vergleich, Vortag … |
| overview | latest value, sparkline (`history`) and metrics per series | Übersicht |
| anomaly | a value outside the usual range | Auffälligkeit |
| retention | how long raw values are kept | Aufbewahrung |
| condensed values | metrics that stay after raw values are deleted | Verdichtung |

## Dashboard and appearance

| Code term | Meaning | German UI word |
|---|---|---|
| dashboard | a page of tiles | Dashboard |
| tile | one chart on a dashboard; a *metric tile* shows one value | Kachel, Kennzahl-Kachel |
| chart | the line or bar chart in a tile; `display`: `line`, `consumption`, `cost` | Diagramm, Darstellung |
| axis | `auto`, `left`, `right` | Achse |
| smooth, wide, title | tile and line options | glatt, breit, Titel |
| appearance | theme, style and finish of the UI | Darstellung |
| theme, custom theme | color set; fixed theme names (Tahini, Anthrazit, Tiefblau, …) are proper names | Theme, eigenes Theme |
| style | `tiles`, `open`, `glass` | Stil: Kacheln, Offen, Glas |
| finish | `flat`, `layers`, `material`, `instrument` | Wirkung: Flach, Ebenen, Material, Messgerät |
| depth | shadows, gradients, light edges of a finish (`--depth-*`) | Tiefe |
| surface, text, border, accent, primary, secondary | design tokens (`--surface`, `--text`, `--border`, …) | Fläche, Schrift, Kante, Akzent |
| button, header, sidebar, menu, window | UI parts | Knopf, Kopf, Seitenleiste, Menü, Fenster |
| palette | the color palettes of the theme designer | Palette |

## System

| Code term | Meaning | German UI word |
|---|---|---|
| login, logout, session, user, password | sign-in of the UI (`METR_LOGIN`) | Anmeldung, Abmeldung, Sitzung, Benutzer, Passwort |
| access key | bearer token of the MCP endpoint | Zugangsschlüssel |
| key | HTTP ingest key (stored as hash only) | Schlüssel |
| allowed IPs, direct, rate per minute | options of an HTTP source | erlaubte Absender, direkt, Rate |
| setting | a value in the table `setting` | Einstellung |
| event | an entry in the event log (`event.kind`, `level`: `info`, `warning`, `error`) | Ereignis |
| backup | `pg_dump` file; kinds `daily`, `pre-update`, `manual` | Sicherung: täglich, vor Update, von Hand |
| reader, agent_writer | database roles of the MCP server (read-only) and the writing MCP tools | Leser, Agent-Schreiber |
| tool | an MCP tool | Werkzeug |
| collector | the process that receives MQTT and Home Assistant values | Collector |
| connected, disconnected, inactive, ready | source status | verbunden, getrennt, inaktiv, bereit |
| recorded, rejected, candidate, paused | result of one ingest value | aufgezeichnet, abgelehnt, Kandidat, pausiert |
| package | the installation with ready-made images (`package/`) | Paket |
| interaction patterns | browser test of the UI (`web/dev/interaction-test.mjs`) | Bedienmuster |

## Naming rules

- Python: `snake_case`; TypeScript: `camelCase` for values, `PascalCase` for types and components; CSS: `kebab-case`.
- Verbs first: `query_values`, `start_recording`, `wait_for_topic`.
- `series` is both singular and plural. In code that holds one series and a list at the same time, name the list
  `series_list` (`seriesList`) and the item `series` (or `s`).
- `start`/`end` for time ranges in code and APIs (`from` is a keyword in Python).
- New user-visible texts go into both language files (`app/i18n.py`, `web/src/i18n/de.ts` and `en.ts`), never into code.
