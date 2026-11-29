from __future__ import annotations

import logging
import os
import re
from datetime import timedelta
from uuid import uuid4

import aiohttp
from aiohttp import web
from dotenv import load_dotenv
from livekit import api
from livekit.protocol.agent_dispatch import RoomAgentDispatch
from livekit.protocol.room import RoomConfiguration

from .config import PROJECT_ROOT, AppSettings, load_settings
from .constants import AGENT_NAME

logger = logging.getLogger("maya.ui_server")

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


def normalize_identity(raw: str | None) -> str:
    value = re.sub(r"[^A-Za-z0-9_.@-]+", "-", (raw or "").strip())[:64].strip("-")
    return value or "maya-user"


def mint_token(settings: AppSettings, identity: str, room: str | None = None) -> str:
    token = api.AccessToken(
        settings.livekit.api_key,
        settings.livekit.api_secret,
    )
    token.with_identity(identity)
    token.with_name(identity)
    token.with_grants(
        api.VideoGrants(
            room_join=True,
            room=room or settings.livekit.room,
            can_publish=True,
            can_subscribe=True,
            can_publish_data=True,
        )
    )
    token.with_ttl(timedelta(seconds=settings.livekit.token_ttl_seconds))
    token.with_room_config(
        RoomConfiguration(agents=[RoomAgentDispatch(agent_name=AGENT_NAME)])
    )
    return token.to_jwt()


def _allowed_origins(settings: AppSettings) -> set[str]:
    return {
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        f"http://127.0.0.1:{settings.ui.port}",
        f"http://localhost:{settings.ui.port}",
    }


def _cors_headers(origin: str) -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Max-Age": "600",
    }


def make_cors_middleware(settings: AppSettings):
    allowed = _allowed_origins(settings)

    @web.middleware
    async def cors(request: web.Request, handler):
        origin = request.headers.get("Origin")
        if origin is not None and origin not in allowed:
            return web.Response(text="Origem não permitida.", status=403)
        if request.method == "OPTIONS":
            headers = _cors_headers(origin) if origin else {}
            return web.Response(status=204, headers=headers)
        response = await handler(request)
        if origin:
            response.headers.update(_cors_headers(origin))
        return response

    return cors


def build_ui_app(settings: AppSettings) -> web.Application:
    app = web.Application(middlewares=[make_cors_middleware(settings)])
    app["settings"] = settings
    app.router.add_get("/api/health", handle_health)
    app.router.add_post("/api/token", handle_token)
    if FRONTEND_DIST.is_dir():
        app.router.add_get("/", handle_index)
        app.router.add_static("/", FRONTEND_DIST)
    return app


async def handle_index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(FRONTEND_DIST / "index.html")


async def handle_token(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    try:
        body = await request.json()
    except (ValueError, aiohttp.ContentTypeError):
        body = {}
    if not isinstance(body, dict):
        body = {}
    identity = normalize_identity(body.get("identity"))
    room = f"{settings.livekit.room}-{uuid4().hex[:8]}"
    token = mint_token(settings, identity, room=room)
    return web.json_response(
        {
            "url": settings.livekit.url,
            "token": token,
            "room": room,
            "identity": identity,
            "session_id": room,
        },
        headers={"Cache-Control": "no-store"},
    )


async def handle_health(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    hermes_status = "unknown"
    timeout = aiohttp.ClientTimeout(total=3.0)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(
                f"{settings.hermes.base_url}/health",
                headers={"Authorization": f"Bearer {settings.hermes.api_key}"},
            ) as response,
        ):
            hermes_status = "ok" if response.status == 200 else f"http-{response.status}"
    except (aiohttp.ClientError, TimeoutError):
        hermes_status = "down"
    return web.json_response({"maya": "ok", "hermes": hermes_status})


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    load_dotenv(PROJECT_ROOT / ".env")
    settings = load_settings(os.environ)
    app = build_ui_app(settings)
    logger.info(
        "Maya UI on http://%s:%d (room=%s, backend=%s)",
        settings.ui.host,
        settings.ui.port,
        settings.livekit.room,
        settings.hermes.base_url,
    )
    web.run_app(app, host=settings.ui.host, port=settings.ui.port)


if __name__ == "__main__":
    main()
