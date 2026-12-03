from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

from maya_agent.constants import UI_DATA_TOPIC
from maya_agent.ui_bridge import MIC_ATTR, STATE_ATTR, UIBridge


class FakeParticipant:
    def __init__(self) -> None:
        self.attributes: dict[str, str] = {}
        self.events: list[dict[str, Any]] = []

    def set_attributes(self, attributes: dict[str, str]) -> None:
        self.attributes.update(attributes)

    def publish_data(
        self,
        payload: bytes | str,
        *,
        reliable: bool = True,
        topic: str = "",
    ) -> None:
        if topic != UI_DATA_TOPIC:
            return
        raw = payload.decode("utf-8") if isinstance(payload, bytes) else payload
        self.events.append(json.loads(raw))


class FakeRoom:
    def __init__(self) -> None:
        self.local_participant = FakeParticipant()
        self.handlers: dict[str, Any] = {}

    def on(self, event: str, callback: Any = None) -> Any:
        self.handlers[event] = callback
        return callback

    def emit(self, event: str, payload: Any) -> None:
        self.handlers[event](payload)


class FakeInput:
    def __init__(self) -> None:
        self.audio_enabled = True
        self.fail = False

    def set_audio_enabled(self, enable: bool) -> None:
        if self.fail:
            raise RuntimeError("cannot toggle")
        self.audio_enabled = enable


class FakeSession(FakeRoom):
    def __init__(self) -> None:
        super().__init__()
        self.input = FakeInput()
        self.interrupted = False

    def interrupt(self) -> None:
        self.interrupted = True


class FakeLLM(FakeRoom):
    def __init__(self) -> None:
        super().__init__()
        self.cancelled = False

    def cancel_active_run(self) -> None:
        self.cancelled = True


def test_bridge_publishes_state_and_mute_transitions() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    bridge = UIBridge(room, session, llm)
    bridge.attach()

    participant = room.local_participant
    assert participant.attributes[STATE_ATTR] == "idle"
    assert participant.attributes[MIC_ATTR] == "on"

    session.emit("agent_state_changed", SimpleNamespace(new_state="listening"))
    assert participant.attributes[STATE_ATTR] == "listening"
    assert participant.events[-1] == {"v": 1, "type": "state", "state": "listening", "mic": True}

    room.emit(
        "data_received",
        SimpleNamespace(
            topic=UI_DATA_TOPIC,
            data=b'{"type":"set_mic","enabled":false}',
        ),
    )
    assert session.input.audio_enabled is False
    assert participant.attributes[STATE_ATTR] == "muted"
    assert participant.attributes[MIC_ATTR] == "off"
    assert participant.events[-1] == {"v": 1, "type": "state", "state": "muted", "mic": False}

    session.emit("agent_state_changed", SimpleNamespace(new_state="thinking"))
    assert participant.attributes[STATE_ATTR] == "thinking"

    room.emit(
        "data_received",
        SimpleNamespace(
            topic=UI_DATA_TOPIC,
            data=b'{"type":"set_mic","enabled":true}',
        ),
    )
    assert session.input.audio_enabled is True
    assert participant.attributes[STATE_ATTR] == "thinking"


def test_bridge_forwards_transcript_and_tools() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    session.emit(
        "conversation_item_added",
        SimpleNamespace(
            item=SimpleNamespace(
                id="msg-1",
                role="assistant",
                raw_text_content="Olá",
                interrupted=False,
            )
        ),
    )
    llm.emit(
        "tool_started",
        {
            "tool": "terminal",
            "toolCallId": "call-1",
            "label": "ls -la",
            "timestamp": 1000.0,
        },
    )
    llm.emit(
        "tool_completed",
        {
            "tool": "terminal",
            "toolCallId": "call-1",
            "label": "ls -la",
            "timestamp": 1001.0,
            "duration_ms": 1200,
        },
    )

    assert room.local_participant.events[-3]["type"] == "transcript"
    assert room.local_participant.events[-2] == {
        "v": 1,
        "type": "tool",
        "status": "running",
        "toolCallId": "call-1",
        "tool": "terminal",
        "label": "ls -la",
        "emoji": None,
        "timestamp": 1000.0,
    }
    assert room.local_participant.events[-1] == {
        "v": 1,
        "type": "tool",
        "status": "completed",
        "toolCallId": "call-1",
        "tool": "terminal",
        "label": "ls -la",
        "emoji": None,
        "timestamp": 1001.0,
        "duration_ms": 1200,
    }


def test_bridge_ignores_invalid_packets_and_audio_failures() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()
    session.input.fail = True

    room.emit("data_received", SimpleNamespace(topic="other", data=b"not json"))
    room.emit("data_received", SimpleNamespace(topic=UI_DATA_TOPIC, data=b"not json"))
    room.emit(
        "data_received",
        SimpleNamespace(topic=UI_DATA_TOPIC, data=b'{"type":"set_mic","enabled":false}'),
    )

    assert session.input.audio_enabled is True


def test_bridge_cancel_stops_run_and_interrupts_session() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    room.emit(
        "data_received",
        SimpleNamespace(topic=UI_DATA_TOPIC, data=b'{"type":"cancel"}'),
    )

    assert llm.cancelled is True
    assert session.interrupted is True


def test_bridge_interrupt_only_interrupts_session() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    room.emit(
        "data_received",
        SimpleNamespace(topic=UI_DATA_TOPIC, data=b'{"type":"interrupt"}'),
    )

    assert llm.cancelled is False
    assert session.interrupted is True


class AsyncParticipant(FakeParticipant):
    async def set_attributes(self, attributes: dict[str, str]) -> None:
        super().set_attributes(attributes)

    async def publish_data(
        self,
        payload: bytes | str,
        *,
        reliable: bool = True,
        topic: str = "",
    ) -> None:
        super().publish_data(payload, reliable=reliable, topic=topic)


class AsyncRoom(FakeRoom):
    def __init__(self) -> None:
        super().__init__()
        self.local_participant = AsyncParticipant()


async def test_bridge_awaits_async_livekit_calls() -> None:
    room = AsyncRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()
    await asyncio.sleep(0)

    participant = room.local_participant
    assert participant.attributes[STATE_ATTR] == "idle"
    assert participant.events[-1] == {"v": 1, "type": "state", "state": "idle", "mic": True}


def test_bridge_streams_assistant_text_before_final_item() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit("content_started", {})
    llm.emit("content", {"id": "hermes", "text": "Olá"})
    llm.emit(
        "tool_started",
        {
            "tool": "terminal",
            "toolCallId": "call-1",
            "label": "ls -la",
            "timestamp": 1000.0,
        },
    )
    llm.emit("content", {"id": "hermes", "text": " mundo"})
    llm.emit("content_done", {"id": "hermes"})
    session.emit(
        "conversation_item_added",
        SimpleNamespace(
            item=SimpleNamespace(
                id="final",
                role="assistant",
                raw_text_content="Olá mundo",
                interrupted=False,
            )
        ),
    )

    events = room.local_participant.events
    starts = [event for event in events if event["type"] == "transcript_start"]
    deltas = [event for event in events if event["type"] == "transcript_delta"]
    ends = [event for event in events if event["type"] == "transcript_end"]

    assert len(starts) == 2
    assert starts[0]["role"] == "assistant"
    assert "".join(event["text"] for event in deltas) == "Olá mundo"
    assert [event["text"] for event in ends] == ["Olá", " mundo"]
    assert any(event["type"] == "tool" and event["toolCallId"] == "call-1" for event in events)
    assert not any(
        event["type"] == "transcript" and event.get("text") == "Olá mundo" for event in events
    )


def test_bridge_attaches_images_from_final_item_to_streamed_message() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit("content_started", {})
    llm.emit("content", {"id": "hermes", "text": "Prontas."})
    llm.emit("content_done", {})
    stream_id = next(
        event["id"]
        for event in room.local_participant.events
        if event["type"] == "transcript_start"
    )
    final_text = "Prontas.\n\nMEDIA:/tmp/maya/gato1.jpg"

    session.emit(
        "conversation_item_added",
        SimpleNamespace(
            item=SimpleNamespace(
                id="final",
                role="assistant",
                raw_text_content=final_text,
                interrupted=False,
            )
        ),
    )

    ends = [
        event
        for event in room.local_participant.events
        if event["type"] == "transcript_end"
    ]
    assert ends[-1] == {
        "v": 1,
        "type": "transcript_end",
        "id": stream_id,
        "text": final_text,
        "interrupted": False,
    }


def test_bridge_ignores_final_images_without_a_matching_stream() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    session.emit(
        "conversation_item_added",
        SimpleNamespace(
            item=SimpleNamespace(
                id="final",
                role="assistant",
                raw_text_content="MEDIA:/tmp/maya/gato1.jpg",
                interrupted=False,
            )
        ),
    )

    assert not any(
        event["type"] == "transcript_end"
        for event in room.local_participant.events
    )


def test_bridge_updates_streamed_message_with_captured_final_images() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit("content_started", {})
    llm.emit("content", {"id": "hermes", "text": "Prontas."})
    llm.emit("content_done", {})
    stream_id = next(
        event["id"]
        for event in room.local_participant.events
        if event["type"] == "transcript_start"
    )
    final_text = "Prontas.\n\nMEDIA:/tmp/maya/gato1.jpg"

    llm.emit("final_transcript", {"text": final_text, "since": 1000.0})

    assert room.local_participant.events[-1] == {
        "v": 1,
        "type": "transcript_end",
        "id": stream_id,
        "text": final_text,
        "interrupted": False,
    }


def test_bridge_replays_pending_clarify_on_participant_connected() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit(
        "clarify",
        {
            "run_id": "run-1",
            "prompt_id": "question-1",
            "execution_generation": 2,
            "question": "Qual opção?",
            "choices": ["A", "B"],
        },
    )
    count = len(room.local_participant.events)
    room.emit("participant_connected", SimpleNamespace(identity="new-user"))

    clarify_events = [
        event for event in room.local_participant.events[count:] if event["type"] == "clarify"
    ]
    assert clarify_events[0]["request_id"] == "question-1"


def test_bridge_forwards_tool_results() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit(
        "tool_result",
        {
            "toolCallId": "call-1",
            "tool": "terminal",
            "output": "hello",
            "error": False,
            "duration_ms": 42,
        },
    )

    assert room.local_participant.events[-1] == {
        "v": 1,
        "type": "tool_result",
        "toolCallId": "call-1",
        "tool": "terminal",
        "output": "hello",
        "error": False,
        "duration_ms": 42,
    }


def test_bridge_forwards_clarify_and_done() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit(
        "clarify",
        {
            "run_id": "run-1",
            "prompt_id": "question-1",
            "execution_generation": 4,
            "question": "O que o job deve fazer?",
            "choices": ["Avisar", "Verificar"],
            "multi_select": False,
        },
    )
    assert room.local_participant.events[-1] == {
        "v": 1,
        "type": "clarify",
        "run_id": "run-1",
        "request_id": "question-1",
        "question": "O que o job deve fazer?",
        "choices": ["Avisar", "Verificar"],
        "multi_select": False,
        "execution_generation": 4,
        "timeout_s": None,
    }

    llm.emit("clarify_done", {"request_id": "question-1"})
    assert room.local_participant.events[-1] == {
        "v": 1,
        "type": "clarify_done",
        "request_id": "question-1",
    }


def test_bridge_forwards_background_count() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit("background", {"active": 1, "items": [{"run_id": "run-1", "text": "oi"}]})

    assert room.local_participant.events[-1] == {
        "v": 1,
        "type": "background",
        "active": 1,
        "items": [{"run_id": "run-1", "text": "oi"}],
    }


def test_bridge_renders_background_result_as_transcript() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit(
        "background_result",
        {"id": "background-10", "text": "Terminou a tarefa em segundo plano."},
    )

    event = room.local_participant.events[-1]
    assert event["type"] == "transcript"
    assert event["id"] == "background-10"
    assert event["role"] == "assistant"
    assert event["text"] == "Terminou a tarefa em segundo plano."
    assert event["final"] is True


def test_bridge_forwards_approval_with_execution_generation() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit(
        "approval",
        {
            "run_id": "run-1",
            "request_id": "req-1",
            "command": "rm -rf /tmp/x",
            "description": "Comando perigoso",
            "choices": ["once", "deny"],
            "execution_generation": 7,
        },
    )

    assert room.local_participant.events[-1] == {
        "v": 1,
        "type": "approval",
        "run_id": "run-1",
        "request_id": "req-1",
        "command": "rm -rf /tmp/x",
        "description": "Comando perigoso",
        "choices": ["once", "deny"],
        "execution_generation": 7,
    }


def test_bridge_replays_background_snapshot() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    llm.background_snapshot = lambda: {  # type: ignore[attr-defined]
        "active": 1,
        "items": [{"run_id": "deleg_1", "text": "2 tarefas: verificar", "started_at": 1.0}],
    }

    bridge = UIBridge(room, session, llm)
    bridge.attach()

    events = room.local_participant.events
    assert any(event.get("type") == "background" and event.get("active") == 1 for event in events)

    before = len(events)
    room.emit("participant_connected", SimpleNamespace(identity="user"))
    replay = events[before:]
    assert any(event.get("type") == "background" for event in replay)
    background = next(event for event in replay if event.get("type") == "background")
    assert background["items"][0]["run_id"] == "deleg_1"


def test_bridge_reconciles_background_on_attach_and_connect() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    calls: list[int] = []
    llm.reconcile_background = lambda: calls.append(1)  # type: ignore[attr-defined]
    llm.background_snapshot = lambda: {"active": 0, "items": []}  # type: ignore[attr-defined]

    bridge = UIBridge(room, session, llm)
    bridge.attach()
    assert calls

    before = len(calls)
    room.emit("participant_connected", SimpleNamespace(identity="user"))
    assert len(calls) > before


def test_bridge_prefers_full_background_transcript() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    UIBridge(room, session, llm).attach()

    llm.emit(
        "background_result",
        {
            "id": "background-11",
            "text": "Resumo curto.",
            "transcript": "Resultado completo com link https://example.com/lampada",
        },
    )

    event = room.local_participant.events[-1]
    assert event["type"] == "transcript"
    assert event["text"] == "Resultado completo com link https://example.com/lampada"


def test_bridge_interrupts_the_agent() -> None:
    room = FakeRoom()
    session = FakeSession()
    llm = FakeLLM()
    calls: list[int] = []
    session.interrupt = lambda: calls.append(1)  # type: ignore[attr-defined]
    UIBridge(room, session, llm).attach()

    room.emit(
        "data_received",
        SimpleNamespace(
            topic=UI_DATA_TOPIC,
            data=b'{"type":"interrupt"}',
        ),
    )

    assert calls == [1]
