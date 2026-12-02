# METR in Home Assistant

METR records selected values, calculates metrics per hour and per day, shows charts and, if you want,
offers tools to AI agents through MCP. As an add-on it runs entirely inside Home Assistant: the web interface is in the
sidebar, the database is part of the add-on, and the connection to Home Assistant needs no token.

## Install

1. Settings › Add-ons › Add-on Store › menu (three dots) › Repositories.
2. Add `https://github.com/marchapunkt/metr`.
3. Open "METR", install it and start it. Turn on "Show in sidebar".

The first start builds the add-on on your computer (a few minutes on a Raspberry Pi) and creates the database.

## Use

Open METR in the sidebar. Under "Topics" you see the tree of all entities, grouped by area and domain, with the
last value. Only what you turn on there is recorded. Attributes (for example the current temperature of a thermostat)
appear as fields below the entity and can be recorded one by one.

METR takes these things from Home Assistant by itself:

- the display name (`friendly_name`) as the name of the series,
- the unit (`unit_of_measurement`),
- the area as the room (also through the device),
- meters: `state_class` `total` or `total_increasing` becomes the kind "meter" (consumption is calculated from the increments).

Numbers are stored as numbers. States such as `on`/`off`, `open`/`closed` and `home`/`not_home` become 1 and 0.
You can change this list for each source (Settings › Home Assistant). Other text is not stored and counts as
discarded. What you change yourself is never overwritten by METR.

You add further sources (MQTT brokers, HTTP input, a second Home Assistant) under Settings.

## Options

| Option | Meaning |
|---|---|
| `language` | `auto` (same as Home Assistant), `de` or `en` |
| `timezone` | for example `Europe/Berlin`; empty = time zone of Home Assistant |
| `mcp` | allow MCP for AI agents (only through the direct port, see below) |
| `base_url` | address for links that agents send to people; empty = no fixed address |

## Direct port and MCP

Without an entry under "Network", METR can only be reached through Home Assistant. If you enter a port for
`8095/tcp`, the web interface can also be reached directly. It then has its own sign-in (`admin`/`admin`; change the
password at the first sign-in). Agents need this port: turn on the option `mcp`, restart the add-on, turn on "MCP" in the
web interface under Settings › System and copy the access key. The address for the agent is
`http://<home-assistant>:<port>/mcp`.

## Security

- **Sign-in through Ingress:** Home Assistant checks the user before the Supervisor passes a request to the add-on.
  METR trusts the headers `X-Remote-User-*` only when the request comes from the address of the Ingress proxy
  (`172.30.32.2`, taken from the connection, never from `X-Forwarded-For`). The same headers from another add-on in the
  internal network do not count; the normal sign-in applies there. Requests that change data must come from the address
  under which Home Assistant was opened (Origin checked against `X-Forwarded-Host`).
- The sidebar shows METR only to administrators (the Home Assistant default for add-ons).
- **Access to Home Assistant:** through the Supervisor with the token of the add-on (`SUPERVISOR_TOKEN`). The token is
  not stored and never appears in the log. METR only reads states and registries and never sends commands.
  Tokens of further Home Assistant sources are stored encrypted in the database (key in `/data/secret`).
- The database listens only on a socket inside the container, not on the network. The collector listens only on `127.0.0.1`.

## Data and backup

All data is in the add-on folder (`/data`): database and key. Home Assistant backups include it.
The add-on uses "cold" backups: during a backup, Home Assistant stops it for a short time so that the database files
are consistent. Raw values are kept for 90 days. Metrics per hour and per day are kept without limit.

## Design

An add-on runs as exactly one container. A separate database service would be a second add-on, and an add-on cannot
declare another add-on as a dependency. So this add-on contains PostgreSQL with TimescaleDB, the collector and the web
interface in one container. A small start script starts the three programs and watches them. If one of them stops,
the add-on stops, and the watchdog of Home Assistant starts it again.
