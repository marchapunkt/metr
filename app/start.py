"""App start: UI/API/MCP on PORT (default 8095), plus optionally a dedicated port only for the
HTTP input (METR_INGEST_PORT_INTERNAL). Both servers share one app in the same process (shared rate limit and
log of the latest inputs). On the input port, app.login.Protection lets only /ingest/* through.
Usage: python -m app.start"""
import asyncio
import os

import uvicorn

from . import config


async def _main() -> None:
    from .api.main import app
    port = int(os.environ.get("METR_PORT", "8095"))
    server = [uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, proxy_headers=False))]
    ep = config.ingest_port()
    if ep and ep != port:
        # Lifespan only once (schema, MCP session manager); the second server uses the same state.
        server.append(uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=ep, lifespan="off", proxy_headers=False)))
    await asyncio.gather(*(s.serve() for s in server))


if __name__ == "__main__":
    asyncio.run(_main())
