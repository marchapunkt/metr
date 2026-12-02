# METR

English · [Deutsch](README.de.md)

METR (Measurement, Evaluation, Tracking & Recording) records values from MQTT (for example from a heating system, a smart-home server or sensors) and from simple
HTTP calls. It shows them as charts, calculates hourly and daily metrics, and on request offers
tools to AI agents through MCP. Everything runs on your own computer. Your measured values never leave it. The only outgoing request is the optional
check for new versions (see Update).

![Dashboard with charts and metrics](docs/screenshots/dashboard.png)

## Screenshots

| | |
| --- | --- |
| ![Dashboard](docs/screenshots/dashboard.png)<br>Dashboard with charts and metrics | ![Comparison](docs/screenshots/comparison.png)<br>A chart that compares two periods |
| ![Topics](docs/screenshots/topics.png)<br>Choose which topics to record | ![Theme designer](docs/screenshots/theme-designer.png)<br>Theme designer |
| ![Mobile view](docs/screenshots/mobile.png)<br>The same dashboard on a phone | |

The pictures show example data. They are made with `web/dev/screenshots.mjs`.

## What it records

- **MQTT:** any MQTT broker (Mosquitto and others). You see every topic that arrives and choose which ones to record.
- **HTTP:** devices or scripts that can call a web address send values directly, without MQTT.
- **Home Assistant:** reads entities from Home Assistant (read only), as a source or as a Home Assistant add-on.
- **Agents:** AI agents can look at the data and set up recordings through MCP (off by default).

## Charts and look

- **Comparison:** any chart can show a second period (for example the previous week) as a dashed line next to the current one. A switch on the chart turns it on and off.
- **Consumption and cost:** counters can be shown as consumption per period and, with a price, as cost.
- **Look:** choose theme (colors), style (open, glass or tiles) and finish (light, depth and character: flat, layers, material or instrument) under Settings > Appearance. The theme designer builds your own themes.

## What you need

- A computer that runs all the time: a Linux PC, a mini PC or a NAS with Docker. Processor x86 (amd64) or ARM (arm64).
- Docker with the Compose plugin. Check: `docker compose version` shows a version number.
  If Docker is missing: see https://docs.docker.com/engine/install/ (for Linux); on a NAS use its package center.
- About 1 GB of free storage to start with. The data grows with the number of recorded values.

## Install (one command)

Open a terminal on the computer and enter:

```
curl -fsSL https://raw.githubusercontent.com/marchapunkt/metr/main/paket/install.sh | bash
```

Prefer to read the script before you run it? Download it, read it, then start it:
`curl -fsSLO https://raw.githubusercontent.com/marchapunkt/metr/main/paket/install.sh`, then `bash install.sh`.

The script creates the folder `~/metr`, generates random passwords, downloads the programs and starts them.
At the end it shows the address, for example `http://192.0.2.20:8095` (your address will differ). Open it in the browser.

If the script reports "No access to Docker": run it with `sudo` (`… | sudo bash`) or add your user
to the `docker` group (`sudo usermod -aG docker $USER`, then sign out and in again).

Other ports or another folder: set values before `bash`, for example
`curl -fsSL …/install.sh | PORT=9000 ZIEL=/srv/metr bash`.

Language: the script speaks German if `LANG` starts with `de`, otherwise English. Set `SPRACHE=de` or `SPRACHE=en` before `bash` to choose.
The choice is then stored as `SPRACHE` in `.env`.

## First sign-in

1. User `admin`, password `admin`.
2. The interface immediately asks for your own password (at least 10 characters). Remember it well.
3. Under Settings › Broker, enter your MQTT broker (address, port, and if needed user and password).
4. Under Topics you see everything that arrives at the broker. Turn on the values you want to record.

Forgot the password? In the installation folder:
`docker compose exec db psql -U mqtt -d mqtt -c "DELETE FROM benutzer"` and then `docker compose restart app`.
`admin` / `admin` then applies again, with a forced change.

## Send values by HTTP (without MQTT)

Under Settings › HTTP input you create a source. Enter the address of the device that may send.
The device then calls, for example, `http://<computer>:8098/eingang/<key>/heizung/vorlauf?wert=42.5`.
Port 8098 is open only for these calls. The interface shows the finished commands to copy.

## Home Assistant

Two ways, both read only (nothing is ever switched):

- **As a source:** Settings › Home Assistant › Connect Home Assistant. Enter the address (for example
  `http://homeassistant.local:8123`) and a long-lived access token (Home Assistant: Profile › Security). The token is
  stored encrypted. Entities appear in the topic tree, grouped by area and domain; name, unit, area and meters come
  from Home Assistant.
- **As a Home Assistant add-on:** Settings › Add-ons › Add-on Store › Repositories, add
  `https://github.com/marchapunkt/metr`, install METR. It opens in the sidebar, connects to Home Assistant
  by itself and keeps its database inside the add-on. Details: `homeassistant/metr/DOCS.md`.

## Agents (MCP)

MCP is off at first. You turn it on under Settings › System. The interface then shows an
access key once. The agent needs the address `http://<computer>:8095/mcp` and the header
`Authorization: Bearer <key>`. A new key makes the old one invalid at once.
The tool descriptions are in English. Error messages to agents use the installation language (`SPRACHE`, English if empty).

## Update

**By button:** Under Settings › System you see "New version available" when there is one. One click on
"Update now" first backs up the database and then fetches the new version. The page reloads afterwards.

**By hand** (same result, without the updater service):

```
cd ~/metr
docker compose exec -T sicherung python -m app.sicherung jetzt vor-update
docker compose pull
docker compose up -d
```

The update check asks GitHub for the latest version at most every 6 hours. It sends only
this request. To turn it off: set `UPDATE_PRUEFEN=aus` in `.env`, then run `docker compose up -d`.

**How the button is secured.** A small service called `updater` runs the update. It needs access to
Docker. Whoever controls Docker has full rights on the computer. So the service is tightly limited:

- It has no port to the outside. Only the app reaches it, in the internal Docker Compose network.
- It requires its own key (`UPDATER_TOKEN` in `.env`). The browser never knows this key.
- It can do exactly three things, always in this order: back up the database, pull new images, restart the services
  `app`, `collector` and `sicherung`. There is no free command and no input from outside.
- It sees the installation folder read-only. It changes no setting and no version.

The remaining risk: whoever could change the images under `ghcr.io/marchapunkt/` would reach your computer through an update.
The same is true for an update by hand. If you do not want the service: set the lines
`COMPOSE_PROFILES=` and `UPDATER_URL=` empty in `.env`, then run `docker compose up -d --remove-orphans`.
Updates then work only by hand.

## Backup

Every day at 03:30 the `sicherung` service stores a backup of the database in the folder `sicherung/`.
It keeps the last 7 (`SICHERUNG_BEHALTEN`). Before every update one more is added (the last 3 stay).
To turn it off: `SICHERUNG_TAEGLICH=aus` in `.env`. To back up right now:
`docker compose exec -T sicherung python -m app.sicherung jetzt hand`.

Also back up the file `.env` and the folder `geheim/` (with `sudo`, it belongs to the program).
Without the key in `geheim/`, stored broker passwords can no longer be read.

**Restore** (for example on a new computer, with the folder containing `.env` and `geheim/` put back):

```
cd ~/metr
docker compose up -d db
docker compose exec -T db psql -U mqtt -d postgres -c "DROP DATABASE IF EXISTS mqtt WITH (FORCE)" -c "CREATE DATABASE mqtt"
# Roles exist per database server and are not part of the backup: create them first
docker compose exec -T db psql -U mqtt -d mqtt -c "CREATE ROLE leser NOLOGIN" -c "CREATE ROLE agent_schreiber NOLOGIN"
docker compose exec -T db psql -U mqtt -d mqtt -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "SELECT timescaledb_pre_restore()"
docker compose exec -T db pg_restore -U mqtt -d mqtt --no-owner < sicherung/taeglich-YYYYMMDD-HHMMSS.dump
docker compose exec -T db psql -U mqtt -d mqtt -c "SELECT timescaledb_post_restore()"
docker compose up -d
```

Messages from `pg_restore` about roles that already exist or about the timescaledb extension are harmless.
The app sets the role passwords from `.env` at startup.

## Uninstall

- Stop and keep the data: `cd ~/metr && docker compose down`
- Remove everything (including all recorded values): `cd ~/metr && docker compose down -v`, then delete the
  folder (`sudo rm -rf ~/metr`).

## Settings in `.env`

| Name | Meaning | Default |
| --- | --- | --- |
| `PORT` | Port of the web interface | 8095 |
| `EINGANG_PORT` | Port only for the HTTP input | 8098 |
| `BASIS_URL` | Address of the web interface in links (for example from agents) | `http://<ip>:<PORT>` |
| `ZEITZONE` | Time zone of all displays (also in the interface) and of the day boundaries. Applies from the first start. | Europe/Berlin |
| `SPRACHE` | `de` or `en`: default language of the interface, of error messages to agents (MCP) and of events. Empty: the interface follows the browser language (fallback English). Every browser can choose its own in the settings. | set by the install script |
| `LOGIN` | `aus` turns sign-in off. Only in a protected network. | an (on) |
| `MCP_OHNE_TOKEN` | `ja`: MCP always on and without a key. Only in a protected network. | aus (off) |
| `MCP_HOSTS` | further allowed addresses (host:port) for MCP without a key | empty |
| `UPDATE_PRUEFEN` | Check for new versions | an (on) |
| `VERSION` | Image version (`latest` or for example `1.2.0`) | latest |
| `SICHERUNG_TAEGLICH`, `SICHERUNG_UHRZEIT`, `SICHERUNG_BEHALTEN` | daily backup | an (on), 03:30, 7 |
| `EINGANG_STANDARD_IPS` | Preset of allowed senders for new HTTP sources | empty |
| `EINGANG_PROXIES` | Addresses of your own reverse proxy (only then X-Forwarded-For counts) | empty |

After a change: `docker compose up -d`.

Each browser chooses the color scheme of the interface itself (Settings › Appearance). There you can also set a scheme as the default for all browsers without their own choice. The line colors of the charts do not depend on the scheme; for each series you can choose a color from a fixed palette.

## Help and contributing

Questions and bugs: open an issue. Security problems: see `SECURITY.md` (private report, no public issue).
Contributions are welcome: see `CONTRIBUTING.md`. Changes per version: `CHANGELOG.md`.

## License

MIT, see `LICENSE`. Licenses of the software it uses: `THIRD_PARTY_LICENSES.md`.
