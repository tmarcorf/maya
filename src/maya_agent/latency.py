from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any, Protocol

from livekit.agents import AgentStateChangedEvent, UserStateChangedEvent

logger = logging.getLogger("maya.latency")


class SessionEmitter(Protocol):
    def on(self, event: str, callback: Callable[..., Any] | None = None) -> Callable[..., Any]: ...


def _ms(value: Any) -> int | None:
    if isinstance(value, (int, float)):
        return round(max(0.0, float(value)) * 1000)
    return None


def attach_turn_latency_logger(
    session: SessionEmitter,
    *,
    llm: SessionEmitter | None = None,
    room: str | None = None,
    session_id: str | None = None,
    log: logging.Logger = logger,
) -> None:
    last_speech_at: float | None = None
    logged_first_audio = False
    breakdown_logged = False
    first_audio_ms: int | None = None
    first_token_ms: int | None = None
    tool_ack_ms: int | None = None
    stt_ms: int | None = None
    transcription_ms: int | None = None
    llm_duration_ms: int | None = None
    tts_ttfb_ms: int | None = None
    tool_ms = 0

    def reset_turn() -> None:
        nonlocal logged_first_audio, breakdown_logged, first_audio_ms
        nonlocal first_token_ms, tool_ack_ms, stt_ms, transcription_ms
        nonlocal llm_duration_ms, tts_ttfb_ms, tool_ms
        logged_first_audio = False
        breakdown_logged = False
        first_audio_ms = None
        first_token_ms = None
        tool_ack_ms = None
        stt_ms = None
        transcription_ms = None
        llm_duration_ms = None
        tts_ttfb_ms = None
        tool_ms = 0

    def on_user_state(ev: UserStateChangedEvent) -> None:
        nonlocal last_speech_at
        if ev.new_state == "listening" and ev.old_state == "speaking":
            last_speech_at = ev.speech_timestamp or ev.created_at
            reset_turn()
        elif ev.new_state == "speaking":
            last_speech_at = None

    def on_agent_state(ev: AgentStateChangedEvent) -> None:
        nonlocal logged_first_audio, first_audio_ms
        if ev.new_state != "speaking" or logged_first_audio or last_speech_at is None:
            return

        first_audio_ms = round(max(0.0, ev.created_at - last_speech_at) * 1000)
        record = {
            "room": room,
            "session_id": session_id,
            "first_audio_ms": first_audio_ms,
            "first_token_ms": first_token_ms,
            "stt_ms": stt_ms,
            "tool_ack_ms": tool_ack_ms,
            "tool_ms": tool_ms or None,
            "llm_duration_ms": llm_duration_ms,
            "tts_ttfb_ms": tts_ttfb_ms,
        }
        log.info(
            "turn latency: end of speech -> first agent audio: %d ms %s",
            first_audio_ms,
            json.dumps(record, ensure_ascii=False),
        )
        logged_first_audio = True

    def on_llm_metrics(ev: Any) -> None:
        nonlocal first_token_ms, llm_duration_ms
        if last_speech_at is None:
            return
        ttft = getattr(ev, "ttft", None)
        if first_token_ms is None and isinstance(ttft, (int, float)) and ttft >= 0:
            first_token_ms = _ms(ttft)
        duration = _ms(getattr(ev, "duration", None))
        if duration is not None:
            llm_duration_ms = duration

    def on_stt_metrics(ev: Any) -> None:
        nonlocal stt_ms
        if last_speech_at is None:
            return
        duration = _ms(getattr(ev, "duration", None))
        if duration:
            stt_ms = duration

    def on_tts_metrics(ev: Any) -> None:
        nonlocal tts_ttfb_ms
        if last_speech_at is None:
            return
        ttfb = _ms(getattr(ev, "ttfb", None))
        if ttfb is not None:
            tts_ttfb_ms = ttfb

    def on_progress(payload: Any) -> None:
        nonlocal tool_ack_ms
        if last_speech_at is None or tool_ack_ms is not None or not isinstance(payload, dict):
            return
        timestamp = payload.get("timestamp")
        if isinstance(timestamp, (int, float)):
            tool_ack_ms = round(max(0.0, float(timestamp) - last_speech_at) * 1000)

    def on_tool_completed(payload: Any) -> None:
        nonlocal tool_ms
        if last_speech_at is None or not isinstance(payload, dict):
            return
        duration = payload.get("duration_ms")
        if isinstance(duration, (int, float)):
            tool_ms += round(max(0.0, float(duration)))

    def on_item_added(ev: Any) -> None:
        nonlocal transcription_ms, breakdown_logged, first_token_ms, tts_ttfb_ms
        item = getattr(ev, "item", None)
        role = getattr(item, "role", None)
        metrics = getattr(item, "metrics", None)
        if not isinstance(metrics, dict):
            return
        if role == "user":
            delay = _ms(metrics.get("transcription_delay"))
            if delay is not None:
                transcription_ms = delay
            return
        if role != "assistant" or last_speech_at is None or breakdown_logged:
            return
        if not any(
            key in metrics for key in ("e2e_latency", "tts_node_ttfb", "started_speaking_at")
        ):
            return

        if first_token_ms is None:
            first_token_ms = _ms(metrics.get("llm_node_ttft"))
        tts_ttfb_ms = _ms(metrics.get("tts_node_ttfb")) or tts_ttfb_ms
        record = {
            "room": room,
            "session_id": session_id,
            "first_audio_ms": first_audio_ms,
            "first_token_ms": first_token_ms,
            "stt_ms": stt_ms if stt_ms is not None else transcription_ms,
            "transcription_ms": transcription_ms,
            "tool_ack_ms": tool_ack_ms,
            "tool_ms": tool_ms or None,
            "llm_duration_ms": llm_duration_ms,
            "tts_ttfb_ms": tts_ttfb_ms,
            "e2e_ms": _ms(metrics.get("e2e_latency")),
            "playback_ms": _ms(metrics.get("playback_latency")),
        }
        log.info("turn breakdown: %s", json.dumps(record, ensure_ascii=False))
        breakdown_logged = True

    session.on("user_state_changed", on_user_state)
    session.on("agent_state_changed", on_agent_state)
    session.on("conversation_item_added", on_item_added)

    stt = getattr(session, "stt", None)
    if stt is not None:
        stt.on("metrics_collected", on_stt_metrics)
    tts = getattr(session, "tts", None)
    if tts is not None:
        tts.on("metrics_collected", on_tts_metrics)
    if llm is not None:
        llm.on("metrics_collected", on_llm_metrics)
        llm.on("progress", on_progress)
        llm.on("tool_completed", on_tool_completed)
