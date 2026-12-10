"""HTTP layer: GET /health and POST /decide (Problem Statement §5)."""
from __future__ import annotations

import asyncio
import json
import logging
import os

from aiohttp import web

from .engine import Engine

log = logging.getLogger("nightwatch")


def _json(status: int, body: dict) -> web.Response:
    return web.Response(status=status, text=json.dumps(body, ensure_ascii=False, separators=(",", ":")),
                        content_type="application/json")


def build_app(engine: Engine | None = None) -> web.Application:
    engine = engine or Engine(os.environ.get("NW_WAL", "data/wal.jsonl") or None)
    app = web.Application(client_max_size=8 * 1024 * 1024)
    app["engine"] = engine

    async def health(_request):
        return _json(200, {"status": "ok"})

    async def decide(request: web.Request):
        raw = await request.read()
        try:
            status, body = await engine.handle(raw)
        except Exception:  # noqa: BLE001 - never crash the process on one request
            log.exception("unhandled error")
            status, body = 500, {"error": "INTERNAL"}
        return _json(status, body)

    async def on_startup(app_):
        engine.open_wal()

        async def sweeper():
            while True:
                await asyncio.sleep(60)
                engine.sweep()
        app_["sweeper"] = asyncio.get_running_loop().create_task(sweeper())

    async def on_cleanup(app_):
        app_["sweeper"].cancel()

    app.router.add_get("/health", health)
    app.router.add_get("/", health)
    app.router.add_post("/decide", decide)
    app.router.add_post("/decide/", decide)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("PORT", "8080"))
    web.run_app(build_app(), host="0.0.0.0", port=port, access_log=None)


if __name__ == "__main__":
    main()
