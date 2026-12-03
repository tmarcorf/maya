from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import aiohttp
from aiohttp import web
from dotenv import load_dotenv
from livekit import api
from livekit.api import agent_dispatch_service, room_service

from .config import PROJECT_ROOT, AppSettings, load_settings
from .constants import AGENT_NAME

logger = logging.getLogger("maya.ui_server")

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
CONVERSATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
JOB_ACTIONS = {"pause", "resume", "run"}
HERMES_PROFILE_PATH_RE = re.compile(r"^/p/([^/]+)")
MEDIA_CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}
MEDIA_MAX_BYTES = 25 * 1024 * 1024


def normalize_identity(raw: str | None) -> str:
    value = re.sub(r"[^A-Za-z0-9_.@-]+", "-", (raw or "").strip())[:64].strip("-")
    return value or "maya-user"


def normalize_conversation_id(raw: str | None) -> str:
    value = (raw or "").strip()
    if CONVERSATION_ID_RE.fullmatch(value):
        return value
    return uuid4().hex[:12]


def conversation_room(settings: AppSettings, conversation_id: str) -> str:
    return f"{settings.livekit.room}-{conversation_id}"


def livekit_http_url(raw: str) -> str:
    if raw.startswith("wss://"):
        return f"https://{raw[6:]}"
    if raw.startswith("ws://"):
        return f"http://{raw[5:]}"
    return raw


def hermes_api_base(settings: AppSettings) -> str:
    base = settings.hermes.base_url.rstrip("/")
    return base[:-3] if base.endswith("/v1") else base


def hermes_profile_name(settings: AppSettings) -> str | None:
    match = HERMES_PROFILE_PATH_RE.match(urlsplit(settings.hermes.base_url).path)
    return match.group(1) if match else None


def hermes_media_roots(
    settings: AppSettings,
    *,
    hermes_home: Path | None = None,
) -> list[Path]:
    home = hermes_home or Path(
        os.environ.get("HERMES_HOME", "").strip() or Path.home() / ".hermes"
    )
    root = home.expanduser().resolve()
    candidates = [root / "images", root / "screenshots", root / "cache"]
    profile = hermes_profile_name(settings)
    if profile:
        profile_home = root / "profiles" / profile
        candidates = [
            profile_home / "images",
            profile_home / "screenshots",
            profile_home / "cache",
            *candidates,
        ]
    return [path.resolve() for path in candidates]


def resolve_media_path(
    settings: AppSettings,
    raw_path: str | None,
    *,
    hermes_home: Path | None = None,
) -> Path | None:
    value = (raw_path or "").strip()
    if not value or len(value) > 4096:
        return None
    try:
        target = Path(value).expanduser().resolve()
    except (OSError, RuntimeError):
        return None
    if target.suffix.lower() not in MEDIA_CONTENT_TYPES:
        return None
    roots = hermes_media_roots(settings, hermes_home=hermes_home)
    if not any(target == root or root in target.parents for root in roots):
        return None
    return target


def hermes_run_approval_url(settings: AppSettings, run_id: str) -> str:
    return f"{settings.hermes.base_url.rstrip('/')}/runs/{run_id}/approval"


def hermes_run_clarify_url(settings: AppSettings, run_id: str) -> str:
    return f"{settings.hermes.base_url.rstrip('/')}/runs/{run_id}/clarify"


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
    return token.to_jwt()


async def ensure_agent_dispatch(settings: AppSettings, room: str, *, force: bool = False) -> None:
    base = livekit_http_url(settings.livekit.url)
    timeout = aiohttp.ClientTimeout(total=5.0)
    async with aiohttp.ClientSession(timeout=timeout) as http:
        rooms = room_service.RoomService(
            http,
            base,
            settings.livekit.api_key,
            settings.livekit.api_secret,
        )
        dispatches = agent_dispatch_service.AgentDispatchService(
            http,
            base,
            settings.livekit.api_key,
            settings.livekit.api_secret,
        )
        try:
            await rooms.create_room(room_service.CreateRoomRequest(name=room))
        except Exception as exc:
            if "already exists" not in str(exc).lower():
                raise

        participants = await rooms.list_participants(
            room_service.ListParticipantsRequest(room=room)
        )
        agents = [
            participant
            for participant in participants.participants
            if participant.identity.startswith("agent-")
        ]
        if agents and not force:
            return
        for participant in agents:
            try:
                await rooms.remove_participant(
                    room_service.RoomParticipantIdentity(room=room, identity=participant.identity)
                )
            except Exception:
                logger.warning(
                    "failed to remove stale agent %s", participant.identity, exc_info=True
                )

        for existing in await dispatches.list_dispatch(room):
            if existing.agent_name != AGENT_NAME:
                continue
            await dispatches.delete_dispatch(existing.id, room)
        await dispatches.create_dispatch(
            agent_dispatch_service.CreateAgentDispatchRequest(
                room=room,
                agent_name=AGENT_NAME,
            )
        )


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
    app.router.add_get("/api/sessions/{session_id}/messages", handle_session_messages)
    app.router.add_get(
        "/api/conversations/{conversation_id}/messages",
        handle_conversation_messages,
    )
    app.router.add_post("/api/runs/{run_id}/approval", handle_run_approval)
    app.router.add_post("/api/runs/{run_id}/clarify", handle_run_clarify)
    app.router.add_get("/api/jobs", handle_list_jobs)
    app.router.add_post("/api/jobs/{job_id}/{action}", handle_job_action)
    app.router.add_get("/api/media", handle_media)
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
    conversation_id = normalize_conversation_id(body.get("conversation_id"))
    room = conversation_room(settings, conversation_id)
    try:
        await ensure_agent_dispatch(settings, room)
    except Exception:
        logger.exception("failed to prepare LiveKit room %s", room)
        return web.json_response(
            {"error": "Não foi possível conectar ao LiveKit. Verifique se ele está rodando."},
            status=503,
        )
    token = mint_token(settings, identity, room=room)
    return web.json_response(
        {
            "url": settings.livekit.url,
            "token": token,
            "room": room,
            "identity": identity,
            "conversation_id": conversation_id,
            "session_id": room,
        },
        headers={"Cache-Control": "no-store"},
    )


async def handle_session_messages(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    session_id = request.match_info["session_id"]
    if not SESSION_ID_RE.fullmatch(session_id):
        return web.json_response({"error": "invalid session id"}, status=400)
    return await _proxy_session_messages(settings, session_id)


async def handle_conversation_messages(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    conversation_id = request.match_info["conversation_id"]
    if not CONVERSATION_ID_RE.fullmatch(conversation_id):
        return web.json_response({"error": "invalid conversation id"}, status=400)
    session_id = conversation_room(settings, conversation_id)
    return await _proxy_session_messages(settings, session_id)


async def _proxy_session_messages(settings: AppSettings, session_id: str) -> web.Response:
    url = f"{hermes_api_base(settings)}/api/sessions/{session_id}/messages"
    timeout = aiohttp.ClientTimeout(total=10.0)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(
                url,
                headers={"Authorization": f"Bearer {settings.hermes.api_key}"},
                params={"limit": "500"},
            ) as response,
        ):
            body = await response.read()
            return web.Response(
                body=body,
                status=response.status,
                content_type=response.content_type or "application/json",
            )
    except (aiohttp.ClientError, TimeoutError):
        logger.warning("failed to load Hermes session %s", session_id, exc_info=True)
        return web.json_response({"error": "history unavailable"}, status=502)


async def handle_run_clarify(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    run_id = request.match_info["run_id"]
    if not SESSION_ID_RE.fullmatch(run_id):
        return web.json_response({"error": "invalid run id"}, status=400)
    try:
        body = await request.json()
    except (ValueError, aiohttp.ContentTypeError):
        body = {}
    if not isinstance(body, dict):
        body = {}

    request_id = body.get("request_id")
    generation = body.get("execution_generation")
    answer = body.get("answer")
    if (
        not isinstance(request_id, str)
        or not request_id
        or not isinstance(generation, int)
        or not isinstance(answer, str)
    ):
        return web.json_response({"error": "invalid clarify response"}, status=400)

    payload = {
        "request_id": request_id,
        "execution_generation": generation,
        "answer": answer,
    }
    timeout = aiohttp.ClientTimeout(total=15.0)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.post(
                hermes_run_clarify_url(settings, run_id),
                json=payload,
                headers={"Authorization": f"Bearer {settings.hermes.api_key}"},
            ) as response,
        ):
            response_body = await response.read()
            return web.Response(
                body=response_body,
                status=response.status,
                content_type=response.content_type or "application/json",
            )
    except (aiohttp.ClientError, TimeoutError):
        logger.warning("failed to answer clarify for run %s", run_id, exc_info=True)
        return web.json_response({"error": "clarify unavailable"}, status=502)


async def handle_run_approval(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    run_id = request.match_info["run_id"]
    if not SESSION_ID_RE.fullmatch(run_id):
        return web.json_response({"error": "invalid run id"}, status=400)
    try:
        body = await request.json()
    except (ValueError, aiohttp.ContentTypeError):
        body = {}
    if not isinstance(body, dict):
        body = {}

    choice = str(body.get("choice") or "")
    if choice not in {"once", "session", "always", "deny"}:
        return web.json_response({"error": "invalid choice"}, status=400)

    payload: dict[str, object] = {"choice": choice}
    request_id = body.get("request_id")
    if isinstance(request_id, str) and request_id:
        payload["request_id"] = request_id
    generation = body.get("execution_generation")
    if isinstance(generation, int):
        payload["execution_generation"] = generation

    timeout = aiohttp.ClientTimeout(total=15.0)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.post(
                hermes_run_approval_url(settings, run_id),
                json=payload,
                headers={"Authorization": f"Bearer {settings.hermes.api_key}"},
            ) as response,
        ):
            response_body = await response.read()
            return web.Response(
                body=response_body,
                status=response.status,
                content_type=response.content_type or "application/json",
            )
    except (aiohttp.ClientError, TimeoutError):
        logger.warning("failed to resolve approval for run %s", run_id, exc_info=True)
        return web.json_response({"error": "approval unavailable"}, status=502)


async def _probe(url: str, headers: dict[str, str] | None = None) -> str:
    timeout = aiohttp.ClientTimeout(total=2.5)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(url, headers=headers) as response,
        ):
            return "ok" if response.status < 400 else f"http-{response.status}"
    except (aiohttp.ClientError, TimeoutError):
        return "down"


async def _docker_status() -> str:
    docker = shutil.which("docker")
    if docker is None:
        return "missing"
    try:
        process = await asyncio.create_subprocess_exec(
            docker,
            "info",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        code = await asyncio.wait_for(process.wait(), timeout=3.0)
        return "ok" if code == 0 else "down"
    except (TimeoutError, OSError):
        return "down"


async def handle_media(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    target = resolve_media_path(settings, request.query.get("path"))
    if target is None:
        return web.json_response({"error": "media not available"}, status=403)
    try:
        if not target.is_file():
            return web.json_response({"error": "media not found"}, status=404)
        if target.stat().st_size > MEDIA_MAX_BYTES:
            return web.json_response({"error": "media too large"}, status=413)
        data = await asyncio.to_thread(target.read_bytes)
    except OSError:
        return web.json_response({"error": "media not found"}, status=404)
    return web.Response(
        body=data,
        content_type=MEDIA_CONTENT_TYPES[target.suffix.lower()],
        headers={"Cache-Control": "private, max-age=3600"},
    )


async def handle_health(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    hermes_status = await _probe(
        f"{settings.hermes.base_url}/health",
        headers={"Authorization": f"Bearer {settings.hermes.api_key}"},
    )
    livekit_status = await _probe(f"{livekit_http_url(settings.livekit.url).rstrip('/')}/")
    docker_status = "unknown"
    if livekit_status != "ok":
        docker_status = await _docker_status()
    return web.json_response(
        {
            "maya": "ok",
            "hermes": hermes_status,
            "livekit": livekit_status,
            "docker": docker_status,
        }
    )


async def handle_list_jobs(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    url = f"{hermes_api_base(settings)}/api/jobs"
    timeout = aiohttp.ClientTimeout(total=10.0)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(
                url,
                headers={"Authorization": f"Bearer {settings.hermes.api_key}"},
            ) as response,
        ):
            body = await response.read()
            return web.Response(
                body=body,
                status=response.status,
                content_type=response.content_type or "application/json",
            )
    except (aiohttp.ClientError, TimeoutError):
        logger.warning("failed to list Hermes jobs", exc_info=True)
        return web.json_response({"error": "jobs unavailable"}, status=502)


async def handle_job_action(request: web.Request) -> web.Response:
    settings: AppSettings = request.app["settings"]
    job_id = request.match_info["job_id"]
    action = request.match_info["action"]
    if not JOB_ID_RE.fullmatch(job_id) or action not in JOB_ACTIONS:
        return web.json_response({"error": "invalid job request"}, status=400)

    url = f"{hermes_api_base(settings)}/api/jobs/{job_id}/{action}"
    timeout = aiohttp.ClientTimeout(total=15.0)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.post(
                url,
                headers={"Authorization": f"Bearer {settings.hermes.api_key}"},
            ) as response,
        ):
            body = await response.read()
            return web.Response(
                body=body,
                status=response.status,
                content_type=response.content_type or "application/json",
            )
    except (aiohttp.ClientError, TimeoutError):
        logger.warning("failed to run job action %s for %s", action, job_id, exc_info=True)
        return web.json_response({"error": "job action unavailable"}, status=502)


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
