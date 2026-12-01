from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable
from uuid import uuid4

from livekit.agents import (
    Agent,
    AgentSession,
    APIConnectionError,
    APIStatusError,
    TurnHandlingOptions,
    inference,
)
from livekit.agents import vad as vad_base

from .approvals import ApprovalBroker
from .config import AppSettings, TurnSettings
from .instructions import build_instructions
from .llm_hermes import HermesLLM, StreamTransport, build_hermes_llm
from .stt_whisper import build_whisper_stt
from .tts_elevenlabs import build_elevenlabs_tts

PROGRESS_PHRASE = "Um instante."
APPROVAL_PHRASE = "Preciso de uma aprovação. Abri um painel no computador."
ERROR_PHRASE = "Tive um problema ao falar com o Hermes. Tente de novo em instantes."
AUTH_ERROR_PHRASE = "Não consegui autenticar com o Hermes. Confira a chave da API."
BUSY_ERROR_PHRASE = "O Hermes está ocupado agora. Tente de novo em instantes."
TIMEOUT_ERROR_PHRASE = "O Hermes demorou demais para responder. Tente de novo."
UNAVAILABLE_ERROR_PHRASE = "O Hermes parece estar fora do ar. Tente de novo em instantes."
PROGRESS_DELAY_SECONDS = 2.0
BACKGROUND_ANNOUNCE_WAIT_SECONDS = 30.0
BACKGROUND_ANNOUNCE_POLL_SECONDS = 0.25

logger = logging.getLogger("maya.session")


def session_identity(
    room_name: str,
    room_sid: str,
    remote_identities: Iterable[str],
    fallback_key: str,
) -> tuple[str, str]:
    session_id = (room_name or room_sid or "").strip() or fallback_key
    identity = next(
        (value.strip() for value in remote_identities if value and value.strip()),
        "",
    )
    return session_id, identity or fallback_key


def error_phrase(error: BaseException | None) -> str:
    if isinstance(error, APIStatusError):
        if error.status_code in {401, 403}:
            return AUTH_ERROR_PHRASE
        if error.status_code == 408:
            return TIMEOUT_ERROR_PHRASE
        if error.status_code == 429:
            return BUSY_ERROR_PHRASE
        if error.status_code >= 500:
            return UNAVAILABLE_ERROR_PHRASE
        return ERROR_PHRASE
    if isinstance(error, APIConnectionError):
        message = str(error).lower()
        if "idle" in message or "timed out" in message or "timeout" in message:
            return TIMEOUT_ERROR_PHRASE
        return UNAVAILABLE_ERROR_PHRASE
    if isinstance(error, TimeoutError):
        return TIMEOUT_ERROR_PHRASE
    return ERROR_PHRASE


def build_turn_handling(settings: TurnSettings) -> TurnHandlingOptions:
    return TurnHandlingOptions(
        turn_detection=inference.TurnDetector(version=settings.detector_version),
        endpointing={
            "mode": settings.endpointing_mode,
            "min_delay": settings.min_endpointing_delay,
            "max_delay": settings.max_endpointing_delay,
        },
        interruption={
            "enabled": True,
            "mode": "vad",
            "min_duration": settings.min_interruption_duration,
            "discard_audio_if_uninterruptible": True,
            "resume_false_interruption": True,
            "false_interruption_timeout": 1.5,
        },
        preemptive_generation={
            "enabled": True,
            "preemptive_tts": False,
        },
    )


def build_agent(settings: AppSettings) -> Agent:
    return Agent(instructions=build_instructions(settings.maya), tools=[])


def attach_hermes_handlers(
    session: AgentSession,
    hermes: HermesLLM,
    broker: ApprovalBroker,
) -> None:
    progress_speech = None
    progress_task: asyncio.Task[None] | None = None
    announce_tasks: set[asyncio.Task[None]] = set()

    async def speak_progress() -> None:
        nonlocal progress_speech
        try:
            await asyncio.sleep(PROGRESS_DELAY_SECONDS)
        except asyncio.CancelledError:
            return
        if getattr(session, "agent_state", "thinking") == "speaking":
            return
        if progress_speech is not None and not progress_speech.done():
            return
        try:
            progress_speech = session.say(
                PROGRESS_PHRASE,
                add_to_chat_ctx=False,
                allow_interruptions=True,
            )
        except Exception:
            logger.debug("progress speech failed", exc_info=True)

    def on_progress(payload: dict) -> None:
        nonlocal progress_task
        if payload.get("status") != "running":
            return
        if getattr(session, "agent_state", "thinking") == "speaking":
            return
        if progress_task is not None and not progress_task.done():
            return
        if progress_speech is not None and not progress_speech.done():
            return
        progress_task = asyncio.create_task(speak_progress(), name="maya-progress-speech")

    def stop_progress() -> None:
        nonlocal progress_speech, progress_task
        if progress_task is not None and not progress_task.done():
            progress_task.cancel()
        progress_task = None
        if progress_speech is not None and not progress_speech.done():
            try:
                progress_speech.interrupt()
            except RuntimeError:
                logger.debug("progress speech cannot be interrupted", exc_info=True)
        progress_speech = None

    async def announce_background(text: str) -> None:
        deadline = time.monotonic() + BACKGROUND_ANNOUNCE_WAIT_SECONDS
        while time.monotonic() < deadline:
            user_speaking = getattr(session, "user_state", "listening") == "speaking"
            agent_busy = getattr(session, "agent_state", "listening") in {
                "speaking",
                "thinking",
            }
            if not user_speaking and not agent_busy:
                break
            await asyncio.sleep(BACKGROUND_ANNOUNCE_POLL_SECONDS)
        try:
            session.say(
                text,
                add_to_chat_ctx=False,
                allow_interruptions=True,
            )
        except Exception:
            logger.debug("background announcement failed", exc_info=True)

    def on_background_result(payload: dict) -> None:
        if not isinstance(payload, dict):
            return
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            return
        task = asyncio.create_task(
            announce_background(text.strip()),
            name="maya-background-announce",
        )
        announce_tasks.add(task)
        task.add_done_callback(announce_tasks.discard)

    def on_content_started(payload: dict) -> None:
        stop_progress()

    def on_cancelled(payload: dict) -> None:
        stop_progress()

    def on_progress_done(payload: dict) -> None:
        stop_progress()

    def on_approval(payload: dict) -> None:
        if not payload.get("silent"):
            session.say(APPROVAL_PHRASE, add_to_chat_ctx=False, allow_interruptions=False)
        broker.publish(payload)

    def on_error(event: object) -> None:
        if getattr(event, "recoverable", False):
            return
        session.say(
            error_phrase(getattr(event, "error", None)),
            add_to_chat_ctx=False,
            allow_interruptions=False,
        )

    def on_close(event: object) -> None:
        stop_progress()
        for task in tuple(announce_tasks):
            task.cancel()
        announce_tasks.clear()
        broker.close_later()

    hermes.on("progress", on_progress)
    hermes.on("progress_done", on_progress_done)
    hermes.on("content_started", on_content_started)
    hermes.on("cancelled", on_cancelled)
    hermes.on("approval", on_approval)
    hermes.on("background_result", on_background_result)
    hermes.on("error", on_error)
    session.on("close", on_close)


def build_session(
    settings: AppSettings,
    vad: vad_base.VAD,
    *,
    session_id: str | None = None,
    session_key: str | None = None,
    stream: StreamTransport | None = None,
    approval_broker: ApprovalBroker | None = None,
) -> AgentSession:
    voice_instruction = build_instructions(settings.maya)
    hermes = build_hermes_llm(
        settings.hermes,
        session_id=session_id or uuid4().hex,
        voice_instruction=voice_instruction,
        stream=stream,
        session_key=session_key,
    )
    session = AgentSession(
        vad=vad,
        stt=build_whisper_stt(settings.whisper, settings.maya.language_code),
        llm=hermes,
        tts=build_elevenlabs_tts(settings.elevenlabs, settings.maya.language_code),
        turn_handling=build_turn_handling(settings.turn),
    )
    broker = approval_broker or ApprovalBroker(
        base_url=settings.hermes.base_url,
        api_key=settings.hermes.api_key,
        port=settings.hermes.approval_port,
        enabled=settings.hermes.approval_enabled,
        ttl_seconds=settings.hermes.approval_ttl_seconds,
    )
    attach_hermes_handlers(session, hermes, broker)
    return session
