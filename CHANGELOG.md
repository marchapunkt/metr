# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.2] - 2026-12-03

### Fixed

- Home Assistant add-on did not start (0.1.0, 0.1.1): the start script called the key tool (`python -m app.secret`) with a command it does not have. The add-on now starts and creates its key.
- The update log no longer shows the misleading line "backup Skipped - Image is already being pulled by app" (Compose pulls the one image of `app`, `collector` and `backup` once; the backup itself ran before the pull). The update service also clears the end time of the previous run when a new run starts.
- Usage text of the discovery probe (`python -m app.collector.discovery`) named the old module and options.

### Changed

- Tests: the Home Assistant add-on image is built and started with a simulated supervisor in the test workflow; new static checks compare calls of `python -m app.*`, argparse names, `METR_*` variables, Compose service names, paths and add-on options between scripts, documents and code; the Home Assistant tests run in the source and in the exported layout and read the add-on version from `config.yaml`.

## [0.1.1] - 2026-12-03

### Changed

- Updated dependencies: minimum versions of `uvicorn`, `httpx` and `pydantic`, and the web packages `lucide-react` and `playwright` (test tool).

### Fixed

- A change you save in the interface (for example a unit) could, in rare cases, be overwritten by the automatic filling of empty fields that ran at the same moment. The automatic filling now writes only if the series is unchanged since it read it.

### Documentation

- README: install a fixed version with `METR_VERSION` (Linux and Windows).
- README: run a second installation on the same computer (own folder, project name and ports).
- README: the restore example also shows a `manual-…` backup file.

## [0.1.0] - 2026-12-02

First public release.

### Added

- Three sources: MQTT brokers, simple HTTP calls (HTTP input) and Home Assistant (read only).
- Storage in TimescaleDB; hourly and daily metrics.
- Dashboards with charts, including a comparison with an earlier period (dashed line), consumption and cost views from counters and prices.
- Themes, styles and finishes (flat, layers, material, instrument) and a theme designer for your own color themes.
- MCP interface for AI agents (off by default, access key).
- Sign-in with a forced password change on first use.
- German and English interface.
- Home Assistant add-on with sidebar entry (Ingress) and its own database.
- Daily database backup and a backup before every update.
- Update by button (update service) or by hand; install with one command (`package/install.sh`).
- Install on Windows with Docker Desktop (`package/install.ps1`) or with plain `docker compose` on any system.
- Optional use of your own database server (PostgreSQL 15 or newer with TimescaleDB 2.20 or newer) instead of the bundled one.
- Write failures of the database are shown in the status and in the event log.
- Container images for amd64 and arm64 on `ghcr.io`.

[Unreleased]: https://github.com/marchapunkt/metr/compare/v0.1.2...HEAD
[0.1.2]: https://github.com/marchapunkt/metr/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/marchapunkt/metr/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/marchapunkt/metr/releases/tag/v0.1.0
