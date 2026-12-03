from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from collections.abc import Callable
from typing import Any, Protocol
from uuid import uuid4

from .constants import UI_DATA_TOPIC
from .media_refs import has_image_reference

logger = logging.getLogger("maya.ui_bridge")

STATE_ATTR = "maya.state"
MIC_ATTR = "maya.mic"
USER_SPEAKING_ATTR = "maya.user_speaking"

_AGENT_STATES = {"listening", "thinking", "speaking"}
STREAM_IMAGE_WINDOW_SECONDS = 30.0


class EventEmitter(Protocol):
    def on(self, event: str, callback: Callable[..., Any] | None = None) -> Callable[..., Any]: ...


class AudioInputControl(Protocol):
    @property
    def audio_enabled(self) -> bool: ...

    def set_audio_enabled(self, enable: bool) -> None: ...


class SessionControl(EventEmitter, Protocol):
    input: AudioInputControl


class ParticipantControl(Protocol):
    def publish_data(
        self,
        payload: bytes | str,
        *,
        reliable: bool = True,
        topic: str = "",
    ) -> None: ...

    def set_attributes(self, attributes: dict[str, str]) -> None: ...


class RoomControl(Protocol):
    local_participant: ParticipantControl

    def on(self, event: str, callback: Callable[..., Any] | None = None) -> Callable[..., Any]: ...


class DataPacket:
    topic: str | None
    data: bytes


class UIBridge:
    def __init__(self, room: RoomControl, session: SessionControl, llm: EventEmitter) -> None:
        self._room = room
        self._session = session
        self._llm = llm
        self._attributes: dict[str, str] = {}
        self._agent_state = "idle"
        self._pending: set[asyncio.Task[Any]] = set()
        self._stream_id: str | None = None
        self._stream_text = ""
        self._streamed_assistant = False
        self._last_stream_id: str | None = None
        self._last_stream_at = 0.0
        self._stream_after_last_tool = True
        self._pending_clarify: dict[str, dict[str, Any]] = {}

    def attach(self) -> None:
        self._room.on("data_received", self._on_data)
        self._room.on("participant_connected", self._on_participant_connected)
        self._session.on("agent_state_changed", self._on_agent_state)
        self._session.on("user_state_changed", self._on_user_state)
        self._session.on("conversation_item_added", self._on_item_added)
        self._llm.on("progress_done", self._on_progress_done)
        self._llm.on("tool_started", self._on_tool_started)
        self._llm.on("tool_completed", self._on_tool_completed)
        self._llm.on("tool_result", self._on_tool_result)
        self._llm.on("clarify", self._on_clarify)
        self._llm.on("clarify_done", self._on_clarify_done)
        self._llm.on("approval", self._on_approval)
        self._llm.on("error", self._on_error)
        self._llm.on("cancelled", self._on_cancelled)
        self._llm.on("background", self._on_background)
        self._llm.on("background_result", self._on_background_result)
        self._llm.on("content_started", self._on_content_started)
        self._llm.on("content", self._on_content_delta)
        self._llm.on("content_done", self._on_content_done)
        self._llm.on("final_transcript", self._on_final_transcript)
        enable_capture = getattr(self._llm, "enable_final_transcript_capture", None)
        if callable(enable_capture):
            enable_capture()
        self._publish_state()
        self._sync_background()

    def _on_agent_state(self, event: Any) -> None:
        state = getattr(event, "new_state", None)
        if state in _AGENT_STATES:
            self._agent_state = state
        elif state in {"idle", "initializing"}:
            self._agent_state = "idle"
        self._publish_state()

    def _on_user_state(self, event: Any) -> None:
        speaking = getattr(event, "new_state", None) == "speaking"
        self._set_attributes({USER_SPEAKING_ATTR: "true" if speaking else "false"})
        self._emit({"type": "user_speaking", "speaking": speaking})

    def _on_item_added(self, event: Any) -> None:
        item = getattr(event, "item", None)
        role = getattr(item, "role", None)
        text = (getattr(item, "raw_text_content", None) or "").strip()
        if role not in {"user", "assistant"} or not text:
            return
        if role == "user":
            self._streamed_assistant = False
            self._last_stream_id = None
            self._stream_after_last_tool = True
        if role == "assistant" and self._streamed_assistant:
            if (
                self._last_stream_id is not None
                and self._stream_after_last_tool
                and time.monotonic() - self._last_stream_at
                <= STREAM_IMAGE_WINDOW_SECONDS
                and has_image_reference(text)
            ):
                stream_id = self._last_stream_id
                self._last_stream_id = None
                self._emit(
                    {
                        "type": "transcript_end",
                        "id": stream_id,
                        "text": text,
                        "interrupted": bool(getattr(item, "interrupted", False)),
                    }
                )
            return
        self._emit(
            {
                "type": "transcript",
                "id": getattr(item, "id", None),
                "role": role,
                "text": text,
                "timestamp": getattr(item, "created_at", None) or time.time(),
                "final": True,
                "interrupted": bool(getattr(item, "interrupted", False)),
            }
        )

    def _on_final_transcript(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        text = payload.get("text")
        if not isinstance(text, str) or not has_image_reference(text):
            return
        stream_id = self._last_stream_id
        if stream_id is None:
            return
        if time.monotonic() - self._last_stream_at > STREAM_IMAGE_WINDOW_SECONDS:
            return
        self._last_stream_id = None
        self._emit(
            {
                "type": "transcript_end",
                "id": stream_id,
                "text": text,
                "interrupted": False,
            }
        )

    def _on_progress_done(self, payload: Any) -> None:
        self._emit({"type": "tools_done"})

    def _on_tool_started(self, payload: dict[str, Any]) -> None:
        self._finalize_stream(interrupted=False)
        self._stream_after_last_tool = False
        self._emit(
            {
                "type": "tool",
                "status": "running",
                "toolCallId": payload.get("toolCallId"),
                "tool": payload.get("tool"),
                "label": payload.get("label"),
                "emoji": payload.get("emoji"),
                "timestamp": payload.get("timestamp") or time.time(),
            }
        )

    def _on_tool_completed(self, payload: dict[str, Any]) -> None:
        self._emit(
            {
                "type": "tool",
                "status": "completed",
                "toolCallId": payload.get("toolCallId"),
                "tool": payload.get("tool"),
                "label": payload.get("label"),
                "emoji": payload.get("emoji"),
                "timestamp": payload.get("timestamp") or time.time(),
                "duration_ms": payload.get("duration_ms"),
            }
        )

    def _on_tool_result(self, payload: dict[str, Any]) -> None:
        self._emit(
            {
                "type": "tool_result",
                "toolCallId": payload.get("toolCallId"),
                "tool": payload.get("tool"),
                "output": payload.get("output"),
                "error": bool(payload.get("error")),
                "duration_ms": payload.get("duration_ms"),
            }
        )

    def _clarify_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": "clarify",
            "run_id": payload.get("run_id"),
            "request_id": payload.get("prompt_id") or payload.get("request_id"),
            "question": payload.get("question"),
            "choices": payload.get("choices"),
            "multi_select": payload.get("multi_select"),
            "execution_generation": payload.get("execution_generation"),
            "timeout_s": payload.get("timeout_s"),
        }

    def _on_clarify(self, payload: dict[str, Any]) -> None:
        request_id = str(payload.get("prompt_id") or payload.get("request_id") or "")
        if request_id:
            self._pending_clarify[request_id] = payload
        self._emit(self._clarify_event(payload))

    def _on_clarify_done(self, payload: dict[str, Any]) -> None:
        request_id = payload.get("request_id")
        if request_id:
            self._pending_clarify.pop(str(request_id), None)
        else:
            self._pending_clarify.clear()
        self._emit({"type": "clarify_done", "request_id": request_id})

    def _on_participant_connected(self, _participant: Any) -> None:
        self._publish_state()
        for payload in tuple(self._pending_clarify.values()):
            self._emit(self._clarify_event(payload))
        self._sync_background()

    def _sync_background(self) -> None:
        reconcile = getattr(self._llm, "reconcile_background", None)
        if callable(reconcile):
            try:
                reconcile()
            except Exception:
                logger.debug("failed to reconcile background tasks", exc_info=True)
        self._replay_background()

    def _replay_background(self) -> None:
        snapshot = getattr(self._llm, "background_snapshot", None)
        if not callable(snapshot):
            return
        try:
            payload = snapshot()
        except Exception:
            logger.debug("failed to read background snapshot", exc_info=True)
            return
        if not isinstance(payload, dict):
            return
        self._emit(
            {
                "type": "background",
                "active": int(payload.get("active") or 0),
                "items": payload.get("items") or [],
            }
        )

    def _on_approval(self, payload: dict[str, Any]) -> None:
        self._emit(
            {
                "type": "approval",
                "run_id": payload.get("run_id"),
                "request_id": payload.get("request_id"),
                "command": payload.get("command"),
                "description": payload.get("description"),
                "choices": payload.get("choices"),
                "execution_generation": payload.get("execution_generation"),
            }
        )

    def _on_error(self, event: Any) -> None:
        self._finalize_stream(interrupted=True)
        error = getattr(event, "error", None)
        self._emit(
            {
                "type": "error",
                "message": str(error)[:300] if error is not None else "Erro inesperado.",
            }
        )

    def _on_cancelled(self, payload: Any) -> None:
        self._finalize_stream(interrupted=True)
        stopped = isinstance(payload, dict) and bool(payload.get("stopped"))
        self._emit({"type": "run", "status": "cancelled" if stopped else "background"})

    def _on_background(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        self._emit(
            {
                "type": "background",
                "active": int(payload.get("active") or 0),
                "items": payload.get("items") or [],
            }
        )

    def _on_background_result(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        text = payload.get("transcript")
        if not isinstance(text, str) or not text.strip():
            text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            return
        self._emit(
            {
                "type": "transcript",
                "id": payload.get("id") or f"background-{uuid4().hex}",
                "role": "assistant",
                "text": text.strip(),
                "timestamp": time.time(),
                "final": True,
                "interrupted": False,
            }
        )

    def _start_stream(self) -> None:
        self._stream_id = f"stream-{uuid4().hex}"
        self._stream_text = ""
        self._streamed_assistant = True
        self._stream_after_last_tool = True
        self._emit(
            {
                "type": "transcript_start",
                "id": self._stream_id,
                "role": "assistant",
            }
        )

    def _on_content_started(self, payload: Any) -> None:
        self._finalize_stream(interrupted=True)
        self._start_stream()
        self._emit({"type": "run", "status": "active"})

    def _on_content_delta(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        text = payload.get("text")
        if not isinstance(text, str) or not text:
            return
        if self._stream_id is None:
            self._start_stream()
        self._stream_text += text
        self._emit(
            {
                "type": "transcript_delta",
                "id": self._stream_id,
                "text": text,
            }
        )

    def _on_content_done(self, payload: Any) -> None:
        self._finalize_stream(interrupted=False)

    def _finalize_stream(self, *, interrupted: bool) -> None:
        if self._stream_id is None:
            return
        self._last_stream_id = self._stream_id
        self._last_stream_at = time.monotonic()
        self._emit(
            {
                "type": "transcript_end",
                "id": self._stream_id,
                "text": self._stream_text,
                "interrupted": interrupted,
            }
        )
        self._stream_id = None

    def _on_data(self, packet: DataPacket) -> None:
        if packet.topic != UI_DATA_TOPIC:
            return
        try:
            payload = json.loads(packet.data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            logger.debug("ignoring malformed UI packet")
            return
        if not isinstance(payload, dict):
            return
        kind = payload.get("type")
        if kind == "set_mic":
            enabled = bool(payload.get("enabled", True))
            try:
                self._session.input.set_audio_enabled(enabled)
            except Exception:
                logger.debug("failed to apply UI microphone state", exc_info=True)
                return
            self._publish_state()
        elif kind == "cancel":
            self._cancel_run()
        elif kind == "interrupt":
            self._interrupt_session()

    def _cancel_run(self) -> None:
        cancel = getattr(self._llm, "cancel_active_run", None)
        if callable(cancel):
            try:
                self._schedule(cancel())
            except Exception:
                logger.debug("failed to stop the Hermes run", exc_info=True)
        self._interrupt_session()

    def _interrupt_session(self) -> None:
        interrupt = getattr(self._session, "interrupt", None)
        if not callable(interrupt):
            return
        try:
            result = interrupt()
        except Exception:
            logger.debug("failed to interrupt the agent", exc_info=True)
            return
        self._schedule(result)

    def _mic_enabled(self) -> bool:
        try:
            return bool(self._session.input.audio_enabled)
        except Exception:
            return True

    def _publish_state(self) -> None:
        mic_enabled = self._mic_enabled()
        if self._agent_state in {"thinking", "speaking"}:
            state = self._agent_state
        elif not mic_enabled:
            state = "muted"
        else:
            state = self._agent_state
        self._set_attributes(
            {
                STATE_ATTR: state,
                MIC_ATTR: "on" if mic_enabled else "off",
            }
        )
        self._emit({"type": "state", "state": state, "mic": mic_enabled})

    def _set_attributes(self, attributes: dict[str, str]) -> None:
        self._attributes.update(attributes)
        try:
            result = self._room.local_participant.set_attributes(dict(self._attributes))
        except Exception:
            logger.debug("failed to publish UI attributes", exc_info=True)
            return
        self._schedule(result)

    def _emit(self, event: dict[str, Any]) -> None:
        payload = json.dumps({"v": 1, **event}, ensure_ascii=False).encode("utf-8")
        try:
            result = self._room.local_participant.publish_data(
                payload,
                reliable=True,
                topic=UI_DATA_TOPIC,
            )
        except Exception:
            logger.debug("failed to publish UI event", exc_info=True)
            return
        self._schedule(result)

    def _schedule(self, awaitable: Any) -> None:
        if not inspect.isawaitable(awaitable):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            if inspect.iscoroutine(awaitable):
                awaitable.close()
            return
        task = loop.create_task(awaitable)
        self._pending.add(task)

        def _done(done: asyncio.Task[Any]) -> None:
            self._pending.discard(done)
            if done.cancelled():
                return
            error = done.exception()
            if error is not None:
                logger.warning("UI publish failed", exc_info=error)

        task.add_done_callback(_done)
