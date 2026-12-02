from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from maya_agent.tui.app import TuiApp
from maya_agent.tui.tasks import CronJob


def _app() -> TuiApp:
    app = TuiApp(SimpleNamespace(), identity="maya-tui", conversation_id="abc123")
    closed: list[Any] = []

    def fake_spawn(coro: Any) -> None:
        closed.append(coro)
        close = getattr(coro, "close", None)
        if close is not None:
            close()

    app._spawn = fake_spawn  # type: ignore[method-assign]
    return app


def test_key_toggles_tasks_and_details() -> None:
    app = _app()
    app._handle_char("t")
    assert app.state.tasks_open is True
    app._handle_char("t")
    assert app.state.tasks_open is False

    app._handle_char("d")
    assert app.state.details_open is True
    app._handle_char("d")
    assert app.state.details_open is False


def test_tasks_keys_select_cron_jobs() -> None:
    app = _app()
    app.state.set_jobs(
        [
            CronJob(id="a", name="A", schedule="1h", enabled=True),
            CronJob(id="b", name="B", schedule="2h", enabled=False),
        ]
    )
    app.state.tasks_open = True

    app._handle_char("j")
    assert app.state.selected_job == 1
    app._handle_char("k")
    assert app.state.selected_job == 0

    app._handle_keys("\x1b[B")
    assert app.state.selected_job == 1


def test_arrow_scrolls_transcript_when_tasks_closed() -> None:
    app = _app()
    assert app.state.tasks_open is False
    app._handle_keys("\x1b[A")
    assert app.state.scroll_offset > 0
    app._handle_keys("\x1b[6~")
    assert app.state.scroll_offset == 0


def test_y_reports_clipboard_when_not_a_tty() -> None:
    app = _app()
    app.state.entries.append(
        __import__("maya_agent.tui.model", fromlist=["TranscriptItem"]).TranscriptItem(
            id="m1", role="assistant", text="resposta", timestamp=0.0
        )
    )
    app._handle_char("Y")
    assert app.state.notice


def test_m_toggles_mic_and_ctrl_g_no_longer_does() -> None:
    app = _app()
    scheduled: list[Any] = []

    def fake_spawn(coro: Any) -> None:
        scheduled.append(coro)
        close = getattr(coro, "close", None)
        if close is not None:
            close()

    app._spawn = fake_spawn  # type: ignore[method-assign]

    app._handle_char("m")
    assert len(scheduled) == 1

    app._handle_char("\x07")
    assert len(scheduled) == 1


def test_help_toggle_and_escape_interrupt() -> None:
    import time

    from maya_agent.tui.model import ToolItem

    app = _app()
    scheduled: list[Any] = []

    def fake_spawn(coro: Any) -> None:
        scheduled.append(coro)
        close = getattr(coro, "close", None)
        if close is not None:
            close()

    app._spawn = fake_spawn  # type: ignore[method-assign]
    app.state.entries.append(
        ToolItem(id="t1", tool="terminal", label="ls", status="completed", timestamp=time.time())
    )

    app._handle_char("?")
    assert app.state.help_open is True
    app._handle_char("?")
    assert app.state.help_open is False

    app._handle_char("\x1b")
    assert len(scheduled) == 1

    app._handle_char("?")
    assert app.state.help_open is True
    before = len(scheduled)
    app._handle_char("\x1b")
    assert app.state.help_open is False
    assert len(scheduled) == before


def test_bracket_focus_and_copy_tool_output() -> None:
    import time

    from maya_agent.tui.model import ToolItem

    app = _app()
    now = time.time()
    app.state.entries = [
        ToolItem(id="t1", tool="terminal", label="ls", status="completed", timestamp=now),
        ToolItem(
            id="t2",
            tool="web_search",
            label="clima",
            status="completed",
            timestamp=now,
            output="24 °C",
        ),
    ]

    app._handle_char("]")
    assert app.state.focused_tool == "t1"
    app._handle_char("]")
    assert app.state.focused_tool == "t2"

    app._handle_char("y")
    assert app.state.notice == "clipboard indisponível"
