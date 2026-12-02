# METR – Home Assistant add-on

Measurement, Evaluation, Tracking & Recording: records selected values from Home Assistant (and optionally from
MQTT brokers or HTTP sources), keeps hourly and daily statistics, shows dashboards with comparable charts and lets
AI agents read and analyse the values over MCP.

- Web UI in the Home Assistant sidebar (Ingress), no second login.
- Connects to Home Assistant automatically (Supervisor); entities appear in a tree grouped by area and domain.
- Only what you select is recorded. Names, units, areas and counters come from Home Assistant.
- Database (PostgreSQL with TimescaleDB) inside the add-on; data in the add-on folder, included in HA backups.

See the Documentation tab for details.
