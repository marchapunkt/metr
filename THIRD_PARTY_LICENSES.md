# Third-party licenses

This project is released under the MIT license (`LICENSE`). It uses the following software. This list covers the direct
dependencies. Exact versions are in `requirements.txt` and `web/package-lock.json`.

## Python (backend)

| Package | License |
| --- | --- |
| fastapi, pydantic, pyyaml, pytest, mcp, argon2-cffi | MIT |
| uvicorn, httpx, websockets | BSD-3-Clause |
| cryptography | Apache-2.0 or BSD-3-Clause |
| paho-mqtt | EPL-2.0 or BSD-3-Clause |
| psycopg | LGPL-3.0 (used as an unmodified library; the binary wheel bundles libpq under the PostgreSQL license) |

## npm (web interface; most are build-time only)

| Package | License |
| --- | --- |
| react, react-dom, vite, tailwindcss, @tailwindcss/vite, @vitejs/plugin-react, @types/* | MIT |
| echarts, typescript, playwright | Apache-2.0 |
| lucide-react | ISC |
| @fontsource-variable/inter-tight, @fontsource-variable/jetbrains-mono (fonts) | SIL OFL 1.1 |

Indirect build tools include `lightningcss` (MPL-2.0, file-level copyleft, used only at build time and not modified).

## Container images

| Image | License |
| --- | --- |
| `timescale/timescaledb` | Apache-2.0 for the open-source core and the Timescale License (TSL) for the community features. METR uses continuous aggregates and policies, which belong to the TSL part. The TSL allows free use, including production use on your own systems. It does not allow offering TimescaleDB itself as a hosted database service. METR does not do that. The image is pulled from Docker Hub by the user and is not part of this repository. |
| `eclipse-mosquitto` (tests only) | EPL-2.0 / EDL-1.0 |
| `python`, `node`, `docker` (base images) | see the image pages; mainly PSF, MIT, Apache-2.0 |
