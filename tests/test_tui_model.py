from __future__ import annotations

import time

from maya_agent.tui.model import (
    ApprovalItem,
    ClarifyItem,
    ToolItem,
    TranscriptItem,
    TuiState,
)


def test_transcript_streaming_lifecycle() -> None:
    state = TuiState()
    state.apply({"type": "transcript_start", "id": "a1", "role": "assistant"})
    state.apply({"type": "transcript_delta", "id": "a1", "text": "Olá, "})
    state.apply({"type": "transcript_delta", "id": "a1", "text": "Maya."})
    state.apply({"type": "transcript_end", "id": "a1", "text": "Olá, Maya.", "interrupted": False})

    assert len(state.entries) == 1
    item = state.entries[0]
    assert isinstance(item, TranscriptItem)
    assert item.text == "Olá, Maya."
    assert item.streaming is False
    assert item.role == "assistant"


def test_transcript_event_is_upserted() -> None:
    state = TuiState()
    state.apply({"type": "transcript", "id": "u1", "role": "user", "text": "primeiro"})
    state.apply({"type": "transcript", "id": "u1", "role": "user", "text": "segundo"})

    assert len(state.entries) == 1
    item = state.entries[0]
    assert isinstance(item, TranscriptItem)
    assert item.text == "segundo"


def test_tool_lifecycle_and_result() -> None:
    state = TuiState()
    state.apply(
        {
            "type": "tool",
            "status": "running",
            "toolCallId": "t1",
            "tool": "web_search",
            "label": "clima são paulo",
        }
    )
    state.apply(
        {
            "type": "tool",
            "status": "completed",
            "toolCallId": "t1",
            "tool": "web_search",
            "label": "clima são paulo",
            "duration_ms": 820,
        }
    )
    state.apply(
        {
            "type": "tool_result",
            "toolCallId": "t1",
            "tool": "web_search",
            "output": "24 °C",
            "error": False,
            "duration_ms": 830,
        }
    )

    assert len(state.entries) == 1
    tool = state.entries[0]
    assert isinstance(tool, ToolItem)
    assert tool.status == "completed"
    assert tool.output == "24 °C"
    assert tool.duration_ms == 830


def test_tools_done_completes_running_tools() -> None:
    state = TuiState()
    state.apply({"type": "tool", "status": "running", "toolCallId": "t1", "tool": "terminal"})
    state.apply({"type": "tools_done"})

    tool = state.entries[0]
    assert isinstance(tool, ToolItem)
    assert tool.status == "completed"


def test_clarify_and_approval_lifecycle() -> None:
    state = TuiState()
    state.apply(
        {
            "type": "clarify",
            "run_id": "run-1",
            "request_id": "clarify-1",
            "question": "Agendar?",
            "choices": ["sim", "não"],
            "multi_select": False,
            "execution_generation": 3,
        }
    )
    state.apply(
        {
            "type": "approval",
            "run_id": "run-1",
            "request_id": "approval-1",
            "command": "rm -rf build/",
            "choices": ["once", "deny"],
            "execution_generation": 3,
        }
    )

    clarify = state.pending_clarify()
    approval = state.pending_approval()
    assert isinstance(clarify, ClarifyItem)
    assert clarify.question == "Agendar?"
    assert isinstance(approval, ApprovalItem)
    assert approval.command == "rm -rf build/"

    state.apply({"type": "clarify_done", "request_id": "clarify-1"})
    assert state.pending_clarify() is None

    approval.status = "resolved"
    approval.choice = "deny"
    assert state.pending_approval() is None


def test_duplicate_prompts_are_ignored() -> None:
    state = TuiState()
    event = {
        "type": "approval",
        "run_id": "run-1",
        "request_id": "a1",
        "command": "ls",
        "choices": ["once", "deny"],
    }
    state.apply(event)
    state.apply(event)
    approvals = [entry for entry in state.entries if isinstance(entry, ApprovalItem)]
    assert len(approvals) == 1


def test_mic_toggle_updates_orb() -> None:
    state = TuiState()
    state.apply({"type": "state", "state": "listening", "mic": True})
    assert state.orb == "listening"

    state.set_mic(False)
    assert state.mic_on is False
    assert state.orb == "muted"

    state.apply({"type": "state", "state": "speaking", "mic": False})
    assert state.orb == "speaking"


def test_unknown_event_is_ignored() -> None:
    state = TuiState()
    before = state.version
    state.apply({"type": "not_a_real_event"})
    assert state.version == before


def test_room_is_created_lazily() -> None:
    from types import SimpleNamespace

    from maya_agent.tui.app import TuiApp

    app = TuiApp(SimpleNamespace(), identity="maya-tui", conversation_id="abc123")
    assert app.room is None


def test_background_event_populates_tasks_and_opens_panel() -> None:
    state = TuiState()
    state.apply(
        {
            "type": "background",
            "active": 2,
            "items": [
                {"run_id": "run-123456789", "text": "Pesquisando", "started_at": 1.0},
                {"run_id": "run-987654321", "text": "Compilando"},
            ],
        }
    )

    assert state.background_active == 2
    assert [item.text for item in state.background_items] == ["Pesquisando", "Compilando"]
    assert state.background_items[0].run_id == "run-123456789"
    assert state.tasks_open is True


def test_jobs_selection_and_toggles() -> None:
    from maya_agent.tui.tasks import CronJob, HealthStatus

    state = TuiState()
    state.set_jobs(
        [
            CronJob(id="a", name="A", schedule="1h", enabled=True),
            CronJob(id="b", name="B", schedule="2h", enabled=False),
        ]
    )
    assert state.selected_job == 0

    state.move_job(1)
    assert state.selected_job == 1
    state.move_job(1)
    assert state.selected_job == 0

    state.set_jobs([CronJob(id="a", name="A", schedule="1h", enabled=True)])
    state.selected_job = 5
    state.set_jobs([CronJob(id="a", name="A", schedule="1h", enabled=True)])
    assert state.selected_job == 0

    assert state.tasks_open is False
    state.toggle_tasks()
    assert state.tasks_open is True
    state.toggle_details()
    assert state.details_open is True

    state.set_health(HealthStatus(hermes="ok", livekit="down", docker="ok"))
    assert state.health_problem is not None


def test_scroll_and_notice_helpers() -> None:
    state = TuiState()
    state.scroll(3)
    assert state.scroll_offset == 3
    state.scroll(-10)
    assert state.scroll_offset == 0
    state.scroll_top()
    assert state.scroll_offset > 0
    state.scroll_bottom()
    assert state.scroll_offset == 0

    state.set_notice("copiado")
    assert state.notice == "copiado"
    assert state.notice_until > 0


def test_focus_tool_cycles_through_tools() -> None:
    state = TuiState()
    now = time.time()
    state.entries = [
        ToolItem(id="t1", tool="terminal", label="ls", status="completed", timestamp=now),
        TranscriptItem(id="m1", role="assistant", text="ok", timestamp=now),
        ToolItem(id="t2", tool="web_search", label="clima", status="completed", timestamp=now),
    ]

    state.focus_tool(1)
    assert state.focused_tool == "t1"
    state.focus_tool(1)
    assert state.focused_tool == "t2"
    state.focus_tool(1)
    assert state.focused_tool == "t1"
    state.focus_tool(-1)
    assert state.focused_tool == "t2"
    assert isinstance(state.focused_tool_item(), ToolItem)
    assert state.focused_tool_item().id == "t2"  # type: ignore[union-attr]
