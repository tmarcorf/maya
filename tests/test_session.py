from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from livekit.agents import APIConnectionError, APIStatusError

from maya_agent.config import TurnSettings, load_settings
from maya_agent.session import (
    AUTH_ERROR_PHRASE,
    BUSY_ERROR_PHRASE,
    ERROR_PHRASE,
    TIMEOUT_ERROR_PHRASE,
    UNAVAILABLE_ERROR_PHRASE,
    attach_hermes_handlers,
    build_agent,
    build_turn_handling,
    error_phrase,
    session_identity,
)


def test_build_turn_handling_wires_settings() -> None:
    settings = TurnSettings(
        detector_version="v1-mini",
        endpointing_mode="dynamic",
        min_endpointing_delay=0.2,
        max_endpointing_delay=1.8,
        min_interruption_duration=0.3,
    )

    options = build_turn_handling(settings)

    assert options["endpointing"]["mode"] == "dynamic"
    assert options["endpointing"]["min_delay"] == 0.2
    assert options["endpointing"]["max_delay"] == 1.8
    assert options["interruption"]["enabled"] is True
    assert options["interruption"]["mode"] == "vad"
    assert options["interruption"]["min_duration"] == 0.3


def _settings(tmp_path):
    prompt_path = tmp_path / "maya.md"
    prompt_path.write_text("Formato de voz de teste.", encoding="utf-8")
    return load_settings(
        {
            "HERMES_API_KEY": "hermes-key",
            "ELEVENLABS_API_KEY": "elevenlabs-key",
            "ELEVENLABS_VOICE_ID": "voice-id",
            "MAYA_PROMPT_PATH": str(prompt_path),
        }
    )


def test_build_agent_has_no_local_tools(tmp_path) -> None:
    agent = build_agent(_settings(tmp_path))

    assert agent.tools == []


def test_session_identity_prefers_room_name_and_remote_user() -> None:
    assert session_identity("room-1", "sid-1", ["alice", "bob"], "fallback") == (
        "room-1",
        "alice",
    )


def test_session_identity_falls_back_to_sid_and_default_key() -> None:
    assert session_identity("", "sid-1", [], "fallback") == ("sid-1", "fallback")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (APIStatusError("unauthorized", status_code=401), AUTH_ERROR_PHRASE),
        (APIStatusError("rate limited", status_code=429), BUSY_ERROR_PHRASE),
        (APIStatusError("unavailable", status_code=503), UNAVAILABLE_ERROR_PHRASE),
        (APIStatusError("request timeout", status_code=408), TIMEOUT_ERROR_PHRASE),
        (APIConnectionError("Hermes stream idle for 60s"), TIMEOUT_ERROR_PHRASE),
        (APIConnectionError("Hermes request timed out"), TIMEOUT_ERROR_PHRASE),
        (APIConnectionError("connection refused"), UNAVAILABLE_ERROR_PHRASE),
        (ValueError("boom"), ERROR_PHRASE),
        (None, ERROR_PHRASE),
    ],
)
def test_error_phrase_matches_the_failure(error: BaseException | None, expected: str) -> None:
    assert error_phrase(error) == expected


class FakeEmitter:
    def __init__(self) -> None:
        self.handlers: dict[str, Any] = {}

    def on(self, event: str, callback: Any = None) -> Any:
        self.handlers[event] = callback
        return callback

    def emit(self, event: str, payload: Any) -> None:
        self.handlers[event](payload)


class FakeHandle:
    def __init__(self) -> None:
        self.interrupted = False

    def done(self) -> bool:
        return False

    def interrupt(self) -> None:
        self.interrupted = True


class FakeSession(FakeEmitter):
    agent_state = "thinking"
    user_state = "listening"

    def __init__(self) -> None:
        super().__init__()
        self.spoken: list[tuple[str, dict[str, Any]]] = []
        self.last_handle: FakeHandle | None = None

    def say(self, text: str, **kwargs: Any) -> FakeHandle:
        self.spoken.append((text, kwargs))
        self.last_handle = FakeHandle()
        return self.last_handle


class FakeBroker:
    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []

    def publish(self, payload: dict[str, Any]) -> None:
        self.published.append(payload)


async def test_attach_hermes_handlers_speaks_progress_and_publishes_approval(
    monkeypatch,
) -> None:
    monkeypatch.setattr("maya_agent.session.PROGRESS_DELAY_SECONDS", 0.0)
    hermes = FakeEmitter()
    session = FakeSession()
    broker = FakeBroker()
    attach_hermes_handlers(session, hermes, broker)  # type: ignore[arg-type]

    hermes.emit("progress", {"status": "running", "timestamp": 1.0})
    await asyncio.sleep(0.01)
    hermes.emit("approval", {"run_id": "run-1", "request_id": "req-1"})

    assert session.spoken[0] == (
        "Um instante.",
        {"add_to_chat_ctx": False, "allow_interruptions": True},
    )
    assert session.spoken[1][0].startswith("Preciso de uma aprovação")
    assert broker.published == [{"run_id": "run-1", "request_id": "req-1"}]


def test_attach_hermes_handlers_speaks_only_terminal_errors() -> None:
    hermes = FakeEmitter()
    session = FakeSession()
    broker = FakeBroker()
    attach_hermes_handlers(session, hermes, broker)  # type: ignore[arg-type]

    hermes.emit("error", SimpleNamespace(recoverable=True))
    hermes.emit("error", SimpleNamespace(recoverable=False))

    assert len(session.spoken) == 1
    assert session.spoken[0][0].startswith("Tive um problema")


def test_attach_hermes_handlers_speaks_specific_errors() -> None:
    hermes = FakeEmitter()
    session = FakeSession()
    broker = FakeBroker()
    attach_hermes_handlers(session, hermes, broker)  # type: ignore[arg-type]

    hermes.emit(
        "error",
        SimpleNamespace(
            recoverable=False,
            error=APIStatusError("unauthorized", status_code=401),
        ),
    )

    assert session.spoken[0][0] == AUTH_ERROR_PHRASE


async def test_content_started_interrupts_progress_speech(monkeypatch) -> None:
    monkeypatch.setattr("maya_agent.session.PROGRESS_DELAY_SECONDS", 0.0)
    hermes = FakeEmitter()
    session = FakeSession()
    broker = FakeBroker()
    attach_hermes_handlers(session, hermes, broker)  # type: ignore[arg-type]

    hermes.emit("progress", {"status": "running", "timestamp": 1.0})
    await asyncio.sleep(0.01)
    handle = session.last_handle
    assert handle is not None

    hermes.emit("content_started", {})

    assert handle.interrupted is True


def test_progress_is_silent_while_agent_speaks() -> None:
    hermes = FakeEmitter()
    session = FakeSession()
    broker = FakeBroker()
    session.agent_state = "speaking"
    attach_hermes_handlers(session, hermes, broker)  # type: ignore[arg-type]

    hermes.emit("progress", {"status": "running", "timestamp": 1.0})

    assert session.spoken == []


async def test_cancelled_interrupts_progress_speech(monkeypatch) -> None:
    monkeypatch.setattr("maya_agent.session.PROGRESS_DELAY_SECONDS", 0.0)
    hermes = FakeEmitter()
    session = FakeSession()
    broker = FakeBroker()
    attach_hermes_handlers(session, hermes, broker)  # type: ignore[arg-type]

    hermes.emit("progress", {"status": "running", "timestamp": 1.0})
    await asyncio.sleep(0.01)
    handle = session.last_handle
    assert handle is not None

    hermes.emit("cancelled", {})

    assert handle.interrupted is True


async def test_background_result_is_spoken_out_of_band() -> None:
    hermes = FakeEmitter()
    session = FakeSession()
    session.agent_state = "listening"
    broker = FakeBroker()
    attach_hermes_handlers(session, hermes, broker)  # type: ignore[arg-type]

    hermes.emit("background_result", {"text": "Terminou uma tarefa em segundo plano."})
    await asyncio.sleep(0.01)

    assert session.spoken == [
        (
            "Terminou uma tarefa em segundo plano.",
            {"add_to_chat_ctx": False, "allow_interruptions": True},
        )
    ]


async def test_background_result_waits_for_user_to_finish(monkeypatch) -> None:
    monkeypatch.setattr("maya_agent.session.BACKGROUND_ANNOUNCE_POLL_SECONDS", 0.001)
    hermes = FakeEmitter()
    session = FakeSession()
    session.agent_state = "listening"
    session.user_state = "speaking"
    broker = FakeBroker()
    attach_hermes_handlers(session, hermes, broker)  # type: ignore[arg-type]

    hermes.emit("background_result", {"text": "Pronto."})
    await asyncio.sleep(0.01)
    assert session.spoken == []

    session.user_state = "listening"
    await asyncio.sleep(0.01)
    assert session.spoken and session.spoken[0][0] == "Pronto."


async def test_progress_done_interrupts_progress_speech(monkeypatch) -> None:
    monkeypatch.setattr("maya_agent.session.PROGRESS_DELAY_SECONDS", 0.0)
    hermes = FakeEmitter()
    session = FakeSession()
    broker = FakeBroker()
    attach_hermes_handlers(session, hermes, broker)  # type: ignore[arg-type]

    hermes.emit("progress", {"status": "running", "timestamp": 1.0})
    await asyncio.sleep(0.01)
    handle = session.last_handle
    assert handle is not None

    hermes.emit("progress_done", {})

    assert handle.interrupted is True
