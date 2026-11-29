from __future__ import annotations

import asyncio
import logging
import os

from dotenv import load_dotenv
from livekit import agents
from livekit.agents import AgentServer, JobContext, JobProcess, RoomInputOptions
from livekit.plugins import silero

from . import hotkeys
from .config import PROJECT_ROOT, load_settings
from .constants import AGENT_NAME
from .instructions import greeting_instructions
from .latency import attach_turn_latency_logger
from .llm_hermes import HermesLLM
from .session import build_agent, build_session, session_identity
from .stt_whisper import build_whisper_stt
from .ui_bridge import UIBridge

logger = logging.getLogger("maya")

AGENT_IDLE_TIMEOUT_SECONDS = 300.0


def prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load()
    try:
        settings = load_settings(os.environ)
    except Exception:
        logger.exception("cannot prewarm Whisper: invalid settings")
        return
    build_whisper_stt(settings.whisper, settings.maya.language_code).prewarm()


async def entrypoint(ctx: JobContext) -> None:
    settings = load_settings(os.environ)
    logger.info(
        "starting Maya: language=%s whisper=%s/%s hermes=%s@%s elevenlabs=%s "
        "turn_detector=%s",
        settings.maya.language,
        settings.whisper.model,
        settings.whisper.device,
        settings.hermes.model,
        settings.hermes.base_url,
        settings.elevenlabs.model_id,
        settings.turn.detector_version,
    )

    vad = ctx.proc.userdata.get("vad") or silero.VAD.load()
    session_id, session_key = session_identity(
        ctx.room.name,
        "",
        (participant.identity for participant in ctx.room.remote_participants.values()),
        settings.hermes.session_key,
    )
    session = build_session(
        settings,
        vad,
        session_id=session_id,
        session_key=session_key,
    )
    hotkeys.register(session, asyncio.get_running_loop())
    llm = session.llm
    attach_turn_latency_logger(
        session,
        llm=llm,
        room=ctx.room.name,
        session_id=llm.session_id if isinstance(llm, HermesLLM) else None,
    )

    await session.start(
        agent=build_agent(settings),
        room=ctx.room,
        room_input_options=RoomInputOptions(close_on_disconnect=False),
    )
    ui_bridge = UIBridge(ctx.room, session, llm)
    ui_bridge.attach()

    idle_task: asyncio.Task[None] | None = None

    async def close_after_idle() -> None:
        await asyncio.sleep(AGENT_IDLE_TIMEOUT_SECONDS)
        if not ctx.room.remote_participants:
            logger.info("closing idle Maya session")
            ctx.shutdown("idle timeout")

    def on_participant_connected(_participant: object) -> None:
        nonlocal idle_task
        if idle_task is not None and not idle_task.done():
            idle_task.cancel()
        idle_task = None

    def on_participant_disconnected(_participant: object) -> None:
        nonlocal idle_task
        if ctx.room.remote_participants:
            return
        if idle_task is not None and not idle_task.done():
            idle_task.cancel()
        idle_task = asyncio.create_task(close_after_idle(), name="maya-idle-close")

    ctx.room.on("participant_connected", on_participant_connected)
    ctx.room.on("participant_disconnected", on_participant_disconnected)

    await session.generate_reply(instructions=greeting_instructions(settings.maya))


def build_server() -> AgentServer:
    server = AgentServer(setup_fnc=prewarm)
    server.rtc_session(agent_name=AGENT_NAME)(entrypoint)
    return server


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    hotkeys.install()
    agents.cli.run_app(build_server())


if __name__ == "__main__":
    main()
