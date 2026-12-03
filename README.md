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

## Requirements

- **Docker** with the **Compose plugin version 2.20 or newer** (`docker compose version` shows it). 2.20 is the oldest
  version that understands `depends_on` with `required: false`, which `docker-compose.yml` uses to make the bundled
  database optional. The old stand-alone `docker-compose` (version 1) does not work.
  - Linux: Docker Engine with the Compose plugin (https://docs.docker.com/engine/install/).
  - Windows 10 or 11 (64-bit): Docker Desktop with the WSL 2 backend (Docker Desktop 4.22 or newer contains Compose 2.20).
  - macOS: Docker Desktop (4.22 or newer).
  - NAS: only if its Docker package contains Compose 2.20 or newer.
- **Processor:** x86-64 (amd64) or 64-bit ARM (arm64). The images exist for both.
- **Memory:** about 0.5 GB while running (measured on the author's installation: database 390 MB, app 72 MB,
  collector 29 MB, backup service 7 MB). Plan 1 GB free memory.
- **Storage:** about 3 GB for the images (database 2.4 GB, app 0.4 GB, updater 0.3 GB, partly shared; measured), plus
  your data. The data grows with the number of recorded values; raw values are kept 90 days, hourly and daily metrics
  longer. Guide value: plan 5 GB to start with.
- **Ports on the computer:** 8095 (web interface) and 8098 (HTTP input). Both can be changed (`METR_PORT`,
  `METR_INGEST_PORT`). The database has no port on the computer.
- **Outgoing connections:** to your MQTT broker and Home Assistant (if you use them), to `ghcr.io` for installing and
  updating, and to `api.github.com` for the update check (can be turned off).
- **Browser:** a current Chrome, Edge, Firefox or Safari (at least Chrome/Edge 111, Firefox 128, Safari 16.4; the
  interface uses Tailwind CSS 4, which needs these versions).
- **Optional:** an MQTT broker (for example Mosquitto), Home Assistant, your own database server instead of the bundled one
  (PostgreSQL 15+ with TimescaleDB 2.20+, Community license; see "Using your own database server"). Without a broker you can still send values by HTTP.
- **Update button:** the optional `updater` service mounts the Docker socket `/var/run/docker.sock` (Docker Desktop
  provides it on Windows and macOS too). Whoever controls this socket has full rights on the computer; see "Update".
  It does not work with rootless Docker or Podman; there you update by hand.
- **Rights:** on Linux your user must be allowed to use Docker (group `docker`, or `sudo`). On Windows and macOS,
  Docker Desktop must be running.

## Install on Linux or macOS (one command)

Open a terminal on the computer and enter:

```
curl -fsSL https://raw.githubusercontent.com/marchapunkt/metr/main/package/install.sh | bash
```

Prefer to read the script before you run it? Download it, read it, then start it:
`curl -fsSLO https://raw.githubusercontent.com/marchapunkt/metr/main/package/install.sh`, then `bash install.sh`.

The script creates the folder `~/metr`, generates random passwords and the encryption key (all in `.env`),
downloads the programs and starts them. At the end it shows the address, for example `http://192.0.2.20:8095`
(your address will differ). Open it in the browser. Backups go to the folder `backups/`.

If the script reports "No access to Docker": run it with `sudo` (`… | sudo bash`) or add your user
to the `docker` group (`sudo usermod -aG docker $USER`, then sign out and in again).

Other ports or another folder: set values before `bash`, for example
`curl -fsSL …/install.sh | METR_PORT=9000 METR_DIR=/srv/metr bash`.
All options are listed at the top of `install.sh`.

Language: the script speaks German if `LANG` starts with `de`, otherwise English. Set `METR_LANGUAGE=de` or
`METR_LANGUAGE=en` before `bash` to choose. The choice is then stored as `METR_LANGUAGE` in `.env`.

A fixed version instead of the newest: set `METR_VERSION` before `bash`, for example
`curl -fsSL …/install.sh | METR_VERSION=0.1.0 bash`. The number is the release without the leading `v`. The script
writes it to `.env`, and Compose then uses it as the image tag for the app and the update service (default: `latest`).
The bundled database is pinned separately and does not follow it. With a fixed version, `docker compose pull` and the
update button fetch the same version again; to move to another one, change `METR_VERSION` in `.env`, then run
`docker compose pull` and `docker compose up -d`. The script and `docker-compose.yml` themselves always come from the
`main` branch.

Second installation on the same computer: give it its own folder, its own project name and its own ports, for example
`curl -fsSL …/install.sh | METR_DIR=~/metr-test METR_PROJECT=metr-test METR_PORT=9000 METR_INGEST_PORT=9001 bash`.
The project name (`COMPOSE_PROJECT_NAME` in `.env`) gives the containers, the network and the volumes (database data,
backups) their own names, so the two installations do not share data. Only the two ports are fixed on the host
(`METR_PORT`, `METR_INGEST_PORT`); they must differ. Without the script, do the same by hand in the new folder's `.env`.

## Install on Windows

You need Windows 10 or 11 (64-bit) and Docker Desktop with the WSL 2 backend (the default). Start Docker Desktop and
wait until it shows "Engine running". Then open **PowerShell** (no administrator rights needed) and enter:

```
Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/marchapunkt/metr/main/package/install.ps1 -OutFile install.ps1
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The script does the same as `install.sh`: it creates the folder `metr` in your user folder, writes `.env`
with random passwords and the key (only your user may read it), downloads the images and starts them. At the end it
shows the address. It works with Windows PowerShell 5.1 and PowerShell 7. Options, for example another port or folder:
`powershell -ExecutionPolicy Bypass -File .\install.ps1 -Port 9000 -Dir D:\metr` (all options are listed at the
top of the script).

On Windows the same settings are `-Version 0.1.0` for a fixed version, and `-Dir`, `-Project`, `-Port`, `-IngestPort`
for a second installation (see above).

Differences to Linux: the backups stay in the Docker volume `backups` (no folder permissions needed). To copy them
to a folder: `docker compose cp backup:/backup .\backups` in the installation folder. All other commands in this
README (`docker compose …`) work unchanged in PowerShell; run them in the installation folder
(`cd $HOME\metr`).

## Install with Docker Compose only (any system)

You can also install without a script:

1. Create a folder and put `package/docker-compose.yml` and `package/.env.example` from this repository into it.
2. Copy `.env.example` to `.env` and fill in the five secrets (`METR_SECRET_KEY`, `METR_DB_PASSWORD`,
   `METR_READER_PASSWORD`, `METR_AGENT_PASSWORD`, `METR_UPDATER_TOKEN`). The key comes from
   `docker run --rm ghcr.io/marchapunkt/metr python -m app.secret new-key`; the passwords are any long random
   strings of letters and digits.
3. `docker compose up -d`

## First sign-in

1. User `admin`, password `admin`.
2. The interface immediately asks for your own password (at least 10 characters). Remember it well.
3. Under Settings › Broker, enter your MQTT broker (address, port, and if needed user and password).
4. Under Topics you see everything that arrives at the broker. Turn on the values you want to record.

Forgot the password? In the installation folder:
`docker compose exec db psql -U mqtt -d mqtt -c "DELETE FROM app_user"` and then `docker compose restart app`.
`admin` / `admin` then applies again, with a forced change.

## Send values by HTTP (without MQTT)

Under Settings › HTTP input you create a source. Enter the address of the device that may send.
The device then calls, for example, `http://<computer>:8098/ingest/<key>/heating/flow?value=42.5`.
Port 8098 is open only for these calls. The interface shows the finished commands to copy.

**Docker Desktop (Windows, macOS):** the app sees every sender with the address of the Docker network gateway (for example
`172.18.0.1`), not with the real address of the device (measured on Windows 11 with Docker Desktop 4.101). A source that allows only
`192.0.2.0/24` therefore rejects every call. Allow the private Docker range `172.16.0.0/12` for the source instead
(the rejected address is shown in the source log). The key in the address remains the protection. On Linux the real address arrives.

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
The tool descriptions are in English. Error messages to agents use the installation language (`METR_LANGUAGE`, English if empty).

## Update

**By button:** Under Settings › System you see "New version available" when there is one. One click on
"Update now" first backs up the database and then fetches the new version. The page reloads afterwards.

**By hand** (same result, without the updater service; works in Bash and in PowerShell):

```
cd ~/metr
docker compose exec -T backup python -m app.backup now pre-update
docker compose pull
docker compose up -d
```

The update check asks GitHub for the latest version at most every 6 hours. It sends only
this request. To turn it off: set `METR_UPDATE_CHECK=off` in `.env`, then run `docker compose up -d`.

**How the button is secured.** A small service called `updater` runs the update. It needs access to
Docker. Whoever controls Docker has full rights on the computer. So the service is tightly limited:

- It has no port to the outside. Only the app reaches it, in the internal Docker Compose network.
- It requires its own key (`METR_UPDATER_TOKEN` in `.env`). The browser never knows this key.
- It can do exactly three things, always in this order: back up the database, pull new images, restart the services
  `app`, `collector` and `backup`. There is no free command and no input from outside.
- It sees the installation folder read-only (as `/install`). It changes no setting and no version.

The remaining risk: whoever could change the images under `ghcr.io/marchapunkt/` would reach your computer through an update.
The same is true for an update by hand. If you do not want the service: remove `updater` from `COMPOSE_PROFILES`
and set `METR_UPDATER_URL=` empty in `.env`, then run `docker compose up -d --remove-orphans`.
Updates then work only by hand.

## Backup

Every day at 03:30 the `backup` service stores a backup of the database. It keeps the last 7
(`METR_BACKUP_KEEP`). Before every update one more is added (the last 3 stay). Where the backups are:
`METR_BACKUP_VOLUME` in `.env`: the folder `backups/` after `install.sh`, the Docker volume `backups` after
`install.ps1` or with `.env.example` (copy out with `docker compose cp backup:/backup ./backups`).
To turn the daily backup off: `METR_BACKUP_DAILY=off` in `.env`. To back up right now:
`docker compose exec -T backup python -m app.backup now manual`.

Also back up the file `.env`. It holds the key `METR_SECRET_KEY`; without it, stored broker passwords can no longer
be read.

**Restore** (for example on a new computer, with `.env` put back and the backup file in the backup folder or volume;
all lines work in Bash and in PowerShell):

```
cd ~/metr
docker compose up -d db backup
docker compose exec -T db psql -U mqtt -d postgres -c "DROP DATABASE IF EXISTS mqtt WITH (FORCE)" -c "CREATE DATABASE mqtt"
# Roles exist per database server and are not part of the backup: create them first
docker compose exec -T db psql -U mqtt -d mqtt -c "CREATE ROLE reader NOLOGIN" -c "CREATE ROLE agent_writer NOLOGIN"
docker compose exec -T db psql -U mqtt -d mqtt -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "SELECT timescaledb_pre_restore()"
# The file name starts with daily-, pre-update- or manual-, for example daily-YYYYMMDD-HHMMSS.dump
# or, for a backup you made with "now manual", manual-YYYYMMDD-HHMMSS.dump
docker compose exec -T backup python -m app.backup restore daily-YYYYMMDD-HHMMSS.dump
docker compose exec -T db psql -U mqtt -d mqtt -c "SELECT timescaledb_post_restore()"
docker compose up -d
```

Messages from `pg_restore` about roles that already exist or about the timescaledb extension are harmless. The same
holds for `role ... already exists` from the `CREATE ROLE` line when you restore on the same database server.
The app sets the role passwords from `.env` at startup.

## Using your own database server

By default METR brings its own database (service `db`). You can use a PostgreSQL server that you run yourself
instead, for example a server that already runs on your network.

**What the server needs**

- PostgreSQL 15 or newer.
- The TimescaleDB extension, version 2.20 or newer, with the **Community license** (`timescaledb.license = 'timescale'`,
  the default of the official Timescale images and packages). METR uses continuous aggregates, refresh policies,
  a retention policy and `time_bucket` with a time zone. Its continuous aggregates contain time-zone arithmetic
  that TimescaleDB accepts only from version 2.20 (tested with the official images: 2.19 and older refuse it), and 2.20
  exists only for PostgreSQL 15 and newer. Continuous aggregates and policies are not part of the
  Apache-2 edition that many managed PostgreSQL services offer; METR refuses to start on it with a clear message.
- An empty database for METR alone and a user that owns it. The extension must exist in this database or the user
  must be allowed to create it (`CREATE EXTENSION timescaledb`, usually done once by an administrator; `timescaledb`
  must be in `shared_preload_libraries`).
- The user must be allowed to create roles (`CREATEROLE`): METR creates two roles, `reader` (read-only access for
  agents) and `agent_writer` (limited write access for agents), and marks them with the comment `METR`. If roles
  with these names already exist and were not created by METR, it does not touch them and stops with a message.
  Roles exist per server, so use a server or cluster where these names are free.

METR creates its tables only in this one database and changes nothing else on the server.

**Switch it on** in `.env`, then run `docker compose up -d --remove-orphans`:

```
COMPOSE_PROFILES=updater
METR_DB_HOST=db.example.org
METR_DB_PORT=5432
METR_DB_NAME=metr
METR_DB_USER=metr
METR_DB_PASSWORD=<password>
METR_DB_SSLMODE=require
```

`COMPOSE_PROFILES` no longer contains `db`, so the bundled database does not start. The password may contain any
characters. At startup the app checks the connection, the versions, the extension and the rights. If something is
missing, the log (`docker compose logs app`) and Settings › System show a clear message, and the app tries again
every 15 seconds; it does not crash in a loop. The password never appears in the log.

**Backups:** the `backup` service keeps working against your server with `pg_dump` 17 and the normal METR user
(tested with a user that is not a superuser), as long as the server runs PostgreSQL 17 or older. For a newer server,
or when your server has its own backups, set `METR_BACKUP_DAILY=off`; the backup is then your task. The backup before
an update by button also uses `pg_dump`.

**Restore on your own server.** Loading a TimescaleDB backup needs a superuser of the server, because the catalog of
the extension belongs to it (tested: as a normal user the hypertables and continuous aggregates are lost). So an
administrator does it:

1. Prepare an empty database: `CREATE DATABASE metr OWNER metr;`, then in it `CREATE EXTENSION timescaledb;` and
   `SELECT timescaledb_pre_restore();`.
2. Load the file as the superuser, for example with the backup service of METR (it reads the file from the backup
   folder or volume):
   `docker compose exec -T -e METR_DB_USER=<superuser> -e METR_DB_PASSWORD=<its password> backup python -m app.backup restore <file>`
3. `SELECT timescaledb_post_restore();` in the database, then give the tables back to the METR user with the file
   `package/restore-owner.sql` from this repository: `psql -v owner=metr -d metr -f restore-owner.sql` (as the superuser).
4. `docker compose up -d`. Messages about missing roles during step 2 are harmless; METR sets its rights again
   at startup.

**Move existing data** from the bundled database to your server (there is no automatic move): make a backup with
`docker compose exec -T backup python -m app.backup now manual`, switch `.env` to your server as above, then
restore the file `manual-….dump` on your server as described. The data of the bundled database stays in the volume
`data` until you remove it.

## Uninstall

- Stop and keep the data: `cd ~/metr` and `docker compose down`
- Remove everything (including all recorded values and the backup volume): `docker compose down -v`, then delete the
  folder (Linux: `sudo rm -rf ~/metr`).

## Settings in `.env`

| Name | Meaning | Default |
| --- | --- | --- |
| `COMPOSE_PROFILES` | `db` = bundled database, `updater` = update button | `db,updater` |
| `METR_PORT` | Port of the web interface | 8095 |
| `METR_INGEST_PORT` | Port only for the HTTP input | 8098 |
| `METR_BASE_URL` | Address of the web interface in links (for example from agents) | `http://<ip>:<METR_PORT>` |
| `METR_TIMEZONE` | Time zone of all displays (also in the interface) and of the day boundaries. Applies from the first start. | Europe/Berlin |
| `METR_LANGUAGE` | `de` or `en`: default language of the interface, of error messages to agents (MCP) and of events. Empty: the interface follows the browser language (fallback English). Every browser can choose its own in the settings. | set by the install script |
| `METR_LOGIN` | `off` turns sign-in off. Only in a protected network. | on |
| `METR_MCP_NO_TOKEN` | `on`: MCP always on and without a key. Only in a protected network. | off |
| `METR_MCP_HOSTS` | further allowed addresses (host:port) for MCP without a key | empty |
| `METR_UPDATE_CHECK` | Check for new versions | on |
| `METR_VERSION` | Image version (`latest` or for example `1.2.0`) | latest |
| `METR_BACKUP_DAILY`, `METR_BACKUP_TIME`, `METR_BACKUP_KEEP` | daily backup | on, 03:30, 7 |
| `METR_BACKUP_VOLUME` | where backups go: a Docker volume name or a folder such as `./backups` | `backups` (volume) |
| `METR_UID`, `METR_GID` | user and group of the backup service (for a backup folder on Linux/macOS) | 10010 |
| `METR_INGEST_DEFAULT_IPS` | Preset of allowed senders for new HTTP sources | empty |
| `METR_INGEST_PROXIES` | Addresses of your own reverse proxy (only then X-Forwarded-For counts) | empty |
| `METR_INGEST_URL` | Address shown in the example commands of the HTTP input | from `METR_BASE_URL` and `METR_INGEST_PORT` |
| `METR_DB_HOST`, `METR_DB_PORT`, `METR_DB_NAME`, `METR_DB_USER`, `METR_DB_SSLMODE` | database server (see "Using your own database server") | db, 5432, mqtt, mqtt, prefer |
| `METR_DB_PASSWORD`, `METR_READER_PASSWORD`, `METR_AGENT_PASSWORD`, `METR_UPDATER_TOKEN`, `METR_SECRET_KEY` | secrets, generated by the install scripts | — |
| `METR_IMAGE`, `METR_UPDATER_IMAGE`, `METR_UPDATE_REPO`, `METR_UPDATER_URL`, `METR_INSTALL_DIR` | set by the install scripts; rarely changed | — |

Switches accept `on`/`off` (also `true`/`false`, `yes`/`no`, `1`/`0`). After a change: `docker compose up -d`.

Each browser chooses the color scheme of the interface itself (Settings › Appearance). There you can also set a scheme as the default for all browsers without their own choice. The line colors of the charts do not depend on the scheme; for each series you can choose a color from a fixed palette.

## Help and contributing

Questions and bugs: open an issue. Security problems: see `SECURITY.md` (private report, no public issue).
Contributions are welcome: see `CONTRIBUTING.md`. Changes per version: `CHANGELOG.md`.

## License

MIT, see `LICENSE`. Licenses of the software it uses: `THIRD_PARTY_LICENSES.md`.
