"""Start der App: Oberfläche/API/MCP auf PORT (Standard 8095), dazu optional ein eigener Port nur für den
HTTP-Eingang (METR_INGEST_PORT_INTERNAL). Beide Server teilen sich eine App im selben Prozess (gemeinsames Rate-Limit und
Protokoll der letzten Eingänge). Auf dem Eingangs-Port lässt app.anmeldung.Schutz nur /eingang/* durch.
Aufruf: python -m app.start"""
import asyncio
import os

import uvicorn

from . import konfig


async def _haupt() -> None:
    from .api.main import app
    port = int(os.environ.get("METR_PORT", "8095"))
    server = [uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, proxy_headers=False))]
    ep = konfig.eingang_port()
    if ep and ep != port:
        # Lifespan nur einmal (Schema, MCP-Sitzungsverwalter); der zweite Server nutzt denselben Zustand.
        server.append(uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=ep, lifespan="off", proxy_headers=False)))
    await asyncio.gather(*(s.serve() for s in server))


if __name__ == "__main__":
    asyncio.run(_haupt())
