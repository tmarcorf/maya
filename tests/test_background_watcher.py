from __future__ import annotations

import asyncio
import json
from typing import Any

from maya_agent.background_watcher import (
    BackgroundCompletionWatcher,
    delegation_id_from_delivery,
    observe_background_tool_result,
    spoken_summary,
)
from maya_agent.config import HermesSettings


def _settings() -> HermesSettings:
    return HermesSettings(
        base_url="http://127.0.0.1:8642/p/maya-voice/v1",
        api_key="hermes-key",
        model="hermes-agent",
        session_key="maya-user",
        max_retries=1,
        timeout_seconds=180.0,
        approval_enabled=True,
        approval_port=8765,
    )


def _dispatch(delegation_id: str = "deleg_abc123", goals: list[str] | None = None) -> str:
    return json.dumps(
        {
            "status": "dispatched",
            "mode": "background",
            "count": len(goals or ["Calcule 11*11."]),
            "delegation_id": delegation_id,
            "goals": goals or ["Calcule 11*11."],
        }
    )


def _delivery(
    delegation_id: str = "deleg_abc123",
    *,
    goal: str = "Calcule 11*11.",
    summary: str = "121",
    status: str = "completed",
    message_id: int = 10,
    display_kind: str = "async_delegation_complete",
) -> dict[str, Any]:
    content = (
        f"[ASYNC DELEGATION BATCH COMPLETE — {delegation_id}]\n"
        "A background fan-out unit you dispatched earlier has finished.\n\n"
        f"--- ✓ TASK 1/1: {goal}  (status={status}, api_calls=1, 1.0s) ---\n"
        f"{summary}\n"
        "Full live transcript (complete tool/assistant trace): "
        "/home/user/.hermes/cache/delegation/live/task-0.log"
    )
    return {
        "id": message_id,
        "role": "user",
        "display_kind": display_kind,
        "content": content,
    }


def test_observe_background_tool_result_parses_dispatch() -> None:
    parsed = observe_background_tool_result(_dispatch(goals=["a", "b"]))

    assert parsed == ("deleg_abc123", ("a", "b"))


def test_observe_background_tool_result_ignores_sync_calls() -> None:
    sync = json.dumps({"status": "completed", "delegation_id": "deleg_abc123"})

    assert observe_background_tool_result(sync) is None
    assert observe_background_tool_result("not-json") is None


def test_delegation_id_from_delivery() -> None:
    assert (
        delegation_id_from_delivery("[ASYNC DELEGATION BATCH COMPLETE — deleg_xyz]") == "deleg_xyz"
    )
    assert delegation_id_from_delivery("nothing here") is None


def test_spoken_summary_for_single_task() -> None:
    text = spoken_summary(_delivery()["content"], "async_delegation_complete")

    assert "Terminou a tarefa em segundo plano" in text
    assert "Calcule 11*11" in text
    assert "121" in text
    assert "/home/user" not in text


def test_spoken_summary_for_multiple_tasks() -> None:
    content = (
        "[ASYNC DELEGATION BATCH COMPLETE — deleg_abc123]\n"
        "--- ✓ TASK 1/2: Primeiros primos  (status=completed) ---\n2, 3, 5\n"
        "--- ✓ TASK 2/2: Divisores  (status=completed) ---\n1, 2, 4\n"
    )

    text = spoken_summary(content, "async_delegation_complete")

    assert "Terminaram 2 tarefas em segundo plano" in text
    assert "Primeiros primos" in text and "Divisores" in text


def test_spoken_summary_reports_failure() -> None:
    text = spoken_summary(
        _delivery(status="failed", summary="boom")["content"],
        "async_delegation_complete",
    )

    assert "falhou" in text
    assert "boom" in text


def test_spoken_summary_preserves_fractions_and_dates() -> None:
    content = _delivery(summary="Use 1/2 xícara em 27/11/2026.")["content"]

    text = spoken_summary(content, "async_delegation_complete")

    assert "1/2" in text
    assert "27/11/2026" in text


def test_spoken_summary_handles_process_completion() -> None:
    text = spoken_summary("build finished", "process_complete")

    assert text.startswith("Um processo em segundo plano terminou")


async def test_watcher_emits_result_and_clears_tasks() -> None:
    messages: list[dict[str, Any]] = []
    delivered = asyncio.Event()
    results: list[dict[str, Any]] = []
    changes: list[int] = []

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    def emit(event: str, payload: Any) -> None:
        if event == "background_result":
            results.append(payload)
            delivered.set()

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=emit,
        on_tasks_changed=lambda: changes.append(watcher.active),
        fetch=fetch,
        poll_seconds=0.01,
    )
    watcher.observe_tool_result("delegate_task", _dispatch())

    assert watcher.active == 1
    assert watcher.background_items()[0]["run_id"] == "deleg_abc123"

    messages.append(_delivery())
    await asyncio.wait_for(delivered.wait(), timeout=1.0)
    await asyncio.sleep(0.05)

    assert watcher.active == 0
    assert results[0]["count"] == 1
    assert "121" in results[0]["text"]
    assert changes[0] == 1
    assert changes[-1] == 0
    await watcher.aclose()


async def test_watcher_deduplicates_delivery_rows() -> None:
    messages: list[dict[str, Any]] = []
    delivered = asyncio.Event()
    results: list[dict[str, Any]] = []

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    def emit(event: str, payload: Any) -> None:
        if event == "background_result":
            results.append(payload)
            delivered.set()

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=emit,
        fetch=fetch,
        poll_seconds=0.01,
    )
    watcher.observe_tool_result("delegate_task", _dispatch())
    messages.append(_delivery())
    await asyncio.wait_for(delivered.wait(), timeout=1.0)
    await asyncio.sleep(0.05)

    assert len(results) == 1
    await watcher.aclose()


async def test_watcher_ignores_untracked_delivery_rows() -> None:
    messages = [_delivery(delegation_id="deleg_other")]
    emitted: list[dict[str, Any]] = []

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=lambda event, payload: emitted.append(payload),
        fetch=fetch,
        poll_seconds=0.01,
    )
    watcher.observe_tool_result("delegate_task", _dispatch())
    await asyncio.sleep(0.05)

    assert watcher.active == 1
    assert emitted == []
    await watcher.aclose()


async def test_watcher_expires_undelivered_tasks() -> None:
    now = [1000.0]
    emitted: list[dict[str, Any]] = []

    async def fetch() -> list[dict[str, Any]]:
        return []

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=lambda event, payload: emitted.append(payload),
        fetch=fetch,
        poll_seconds=0.01,
        max_wait_seconds=30.0,
        clock=lambda: now[0],
    )
    watcher.observe_tool_result("delegate_task", _dispatch())
    now[0] += 31.0
    await asyncio.sleep(0.05)

    assert watcher.active == 0
    assert emitted == []
    await watcher.aclose()


def _assistant_final(
    message_id: int,
    *,
    content: str = "Terminei o trabalho em segundo plano.",
    timestamp: float = 1001.0,
    finish_reason: str = "stop",
) -> dict[str, Any]:
    return {
        "id": message_id,
        "role": "assistant",
        "content": content,
        "timestamp": timestamp,
        "finish_reason": finish_reason,
    }


async def test_watcher_recovers_interrupted_turn() -> None:
    messages: list[dict[str, Any]] = []
    delivered = asyncio.Event()
    results: list[dict[str, Any]] = []

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    def emit(event: str, payload: Any) -> None:
        if event == "background_result":
            results.append(payload)
            delivered.set()

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=emit,
        fetch=fetch,
        poll_seconds=0.01,
    )
    watcher.watch_interrupted_turn(995.0, run_id="chatcmpl-1")
    messages.append(_assistant_final(20, content="**Pronto.** O resultado é 42."))
    await asyncio.wait_for(delivered.wait(), timeout=1.0)

    assert results[0]["results"][0]["display_kind"] == "turn_complete"
    assert results[0]["text"] == "Pronto. O resultado é 42."
    await watcher.aclose()


async def test_watcher_ignores_interim_and_old_turn_rows() -> None:
    messages: list[dict[str, Any]] = [
        _assistant_final(10, content="antigo", timestamp=900.0),
        _assistant_final(11, content="parcial", timestamp=1001.0, finish_reason="tool_calls"),
    ]
    delivered = asyncio.Event()
    results: list[dict[str, Any]] = []

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    def emit(event: str, payload: Any) -> None:
        if event == "background_result":
            results.append(payload)
            delivered.set()

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=emit,
        fetch=fetch,
        poll_seconds=0.01,
    )
    watcher.watch_interrupted_turn(1000.0)
    await asyncio.sleep(0.05)
    assert results == []

    messages.append(_assistant_final(12, content="final"))
    await asyncio.wait_for(delivered.wait(), timeout=1.0)

    assert results[0]["text"] == "final"
    await watcher.aclose()


async def test_watcher_cancel_interrupted_turns() -> None:
    messages = [_assistant_final(20)]
    emitted: list[dict[str, Any]] = []

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=lambda event, payload: emitted.append(payload),
        fetch=fetch,
        poll_seconds=0.01,
    )
    watcher.watch_interrupted_turn(995.0)
    watcher.cancel_interrupted_turns()
    await asyncio.sleep(0.05)

    assert emitted == []
    await watcher.aclose()


async def test_watcher_coalesces_multiple_completions() -> None:
    messages: list[dict[str, Any]] = []
    delivered = asyncio.Event()
    results: list[dict[str, Any]] = []

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    def emit(event: str, payload: Any) -> None:
        if event == "background_result":
            results.append(payload)
            delivered.set()

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=emit,
        fetch=fetch,
        poll_seconds=0.01,
    )
    watcher.observe_tool_result("delegate_task", _dispatch("deleg_one", ["one"]))
    watcher.observe_tool_result("delegate_task", _dispatch("deleg_two", ["two"]))
    messages.extend(
        [
            _delivery("deleg_one", goal="one", summary="1", message_id=10),
            _delivery("deleg_two", goal="two", summary="2", message_id=11),
        ]
    )
    await asyncio.wait_for(delivered.wait(), timeout=1.0)

    assert results[0]["count"] == 2
    assert "one" in results[0]["text"] and "two" in results[0]["text"]
    await watcher.aclose()


async def test_observe_tool_result_tracks_unknown_tool_name() -> None:
    async def fetch() -> list[dict[str, Any]]:
        return []

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=lambda event, payload: None,
        fetch=fetch,
        poll_seconds=0.01,
    )
    watcher.observe_tool_result("", _dispatch("deleg_unknown", ["goal"]))

    items = watcher.background_items()
    assert len(items) == 1
    assert items[0]["run_id"] == "deleg_unknown"
    await watcher.aclose()


async def test_reconcile_discovers_running_delegation() -> None:
    now = 1000.0
    messages: list[dict[str, Any]] = [
        {
            "id": 1,
            "role": "assistant",
            "timestamp": now - 10,
            "tool_calls": [{"id": "call-1", "function": {"name": "delegate_task"}}],
        },
        {
            "id": 2,
            "role": "tool",
            "tool_call_id": "call-1",
            "content": _dispatch("deleg_recon", ["goal a", "goal b"]),
        },
    ]

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=lambda event, payload: None,
        fetch=fetch,
        poll_seconds=0.01,
        max_wait_seconds=3600.0,
        clock=lambda: now,
    )
    await watcher.reconcile()

    items = watcher.background_items()
    assert len(items) == 1
    assert items[0]["run_id"] == "deleg_recon"
    assert "2 tarefas" in items[0]["text"]
    await watcher.aclose()


async def test_reconcile_skips_completed_delegation() -> None:
    now = 1000.0
    messages: list[dict[str, Any]] = [
        {
            "id": 1,
            "role": "assistant",
            "timestamp": now - 10,
            "tool_calls": [{"id": "call-1", "function": {"name": "delegate_task"}}],
        },
        {
            "id": 2,
            "role": "tool",
            "tool_call_id": "call-1",
            "content": _dispatch("deleg_done", ["goal"]),
        },
        _delivery(delegation_id="deleg_done", message_id=3),
    ]

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=lambda event, payload: None,
        fetch=fetch,
        poll_seconds=0.01,
        max_wait_seconds=3600.0,
        clock=lambda: now,
    )
    await watcher.reconcile()

    assert watcher.active == 0
    await watcher.aclose()


async def test_background_result_carries_full_transcript() -> None:
    messages: list[dict[str, Any]] = []
    delivered = asyncio.Event()
    payloads: list[dict[str, Any]] = []
    long_summary = ("detalhe da pesquisa " * 120) + "link https://example.com/lampada"

    async def fetch() -> list[dict[str, Any]]:
        return list(messages)

    def emit(event: str, payload: Any) -> None:
        if event == "background_result":
            payloads.append(payload)
            delivered.set()

    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=emit,
        fetch=fetch,
        poll_seconds=0.01,
    )
    watcher.observe_tool_result("delegate_task", _dispatch())
    messages.append(_delivery(summary=long_summary, message_id=20))

    await asyncio.wait_for(delivered.wait(), timeout=1.0)
    await watcher.aclose()

    payload = payloads[0]
    assert "https://example.com/lampada" in payload["transcript"]
    assert len(payload["transcript"]) > len(payload["text"])
    assert "https://example.com/lampada" not in payload["text"]
    assert payload["results"][0]["transcript"] == payload["transcript"]
