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


class FakeLLM(FakeRoom):
    pass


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
    llm.emit("progress", {"tool": "terminal", "label": "Running ls"})
    llm.emit("tool_completed", {"tool": "terminal", "duration_ms": 1200})

    assert room.local_participant.events[-3]["type"] == "transcript"
    assert room.local_participant.events[-2]["status"] == "running"
    assert room.local_participant.events[-1] == {
        "v": 1,
        "type": "tool",
        "status": "completed",
        "tool": "terminal",
        "label": None,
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
