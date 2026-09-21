from __future__ import annotations

import asyncio

import uvicorn

from .config import Settings
from .display.gateway import create_device_gateway
from .web.app import create_app


async def _serve_with_physical_gateway(settings: Settings) -> None:
    app = create_app(settings)
    gateway = create_device_gateway(settings, app.state.device_transport)
    learner_server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=settings.host,
            port=settings.port,
            reload=False,
            ws_max_size=4096,
            # The only proxy in front of the loopback listener is Tailscale Serve
            # on the same host; forwarded addresses must not replace the real
            # loopback peer, or the same-origin WebSocket check cannot hold.
            proxy_headers=False,
        )
    )
    device_server = uvicorn.Server(
        uvicorn.Config(
            gateway,
            host=settings.physical_gateway_host,
            port=settings.physical_gateway_port,
            reload=False,
            ws_max_size=4096,
            ssl_certfile=str(settings.physical_gateway_certificate),
            ssl_keyfile=str(settings.physical_gateway_private_key),
        )
    )
    await asyncio.gather(learner_server.serve(), device_server.serve())


def run() -> None:
    settings = Settings.from_environment()
    if settings.physical_gateway_enabled:
        try:
            asyncio.run(_serve_with_physical_gateway(settings))
        except KeyboardInterrupt:
            pass
        return
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        reload=False,
        ws_max_size=4096,
        proxy_headers=False,
    )


if __name__ == "__main__":
    run()
