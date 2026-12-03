from __future__ import annotations

import time

from maya_agent.tui.model import (
    ApprovalItem,
    ClarifyItem,
    ToolItem,
    TranscriptItem,
    TuiState,
)
from maya_agent.tui.orb import render_orb_lines
from maya_agent.tui.render import plain_screen, transcript_lines


def _state() -> TuiState:
    state = TuiState(orb="speaking", connection="connected")
    now = time.time()
    state.entries = [
        TranscriptItem(id="u1", role="user", text="Maya, e amanhã?", timestamp=now),
        ToolItem(
            id="t1",
            tool="web_search",
            label="previsão são paulo",
            status="completed",
            timestamp=now,
        ),
        ToolItem(
            id="t2",
            tool="read_file",
            label="weather.txt",
            status="running",
            timestamp=now,
        ),
        TranscriptItem(
            id="a1",
            role="assistant",
            text="Amanhã o dia começa nublado.",
            timestamp=now,
        ),
        ClarifyItem(
            id="clarify-1",
            run_id="run-1",
            request_id="c1",
            question="Agendar lembrete?",
            choices=["sim", "não"],
            multi_select=False,
            execution_generation=1,
            timestamp=now,
        ),
        ApprovalItem(
            id="approval-1",
            run_id="run-1",
            request_id="ap1",
            command="rm -rf build/",
            description="Limpar antes do build",
            choices=["once", "deny"],
            execution_generation=1,
            timestamp=now,
        ),
    ]
    return state


def test_transcript_lines_include_tools_and_prompts() -> None:
    lines = transcript_lines(_state(), 80)
    text = "\n".join(line.plain for line in lines)

    assert "2 ferramentas" in text
    assert "Buscou previsão são paulo" in text
    assert "MAYA PERGUNTA" in text
    assert "APROVAÇÃO NECESSÁRIA" in text
    assert "rm -rf build/" in text


def test_orb_lines_have_requested_size_and_state_variation() -> None:
    listening = render_orb_lines("listening", 1.1, 30, 12)
    thinking = render_orb_lines("thinking", 1.1, 30, 12)
    speaking = render_orb_lines("speaking", 1.1, 30, 12)

    assert len(listening) == 12
    assert all(line.cell_len <= 30 for line in listening)
    assert [line.plain for line in listening] != [line.plain for line in thinking]
    assert [line.plain for line in speaking] != [line.plain for line in listening]


def test_plain_screen_renders_header_and_footer() -> None:
    output = plain_screen(_state(), width=100)
    assert "maya" in output
    assert "conversa" in output
    assert "Ctrl+C" in output


def _tool_state() -> TuiState:
    state = TuiState(orb="listening", connection="connected")
    now = time.time()
    state.entries = [
        ToolItem(
            id="t1",
            tool="web_search",
            label="clima são paulo",
            status="completed",
            timestamp=now,
            duration_ms=820,
            output="24 °C, céu limpo",
        )
    ]
    return state


def test_tool_details_are_hidden_until_toggled() -> None:
    state = _tool_state()
    closed = plain_screen(state)
    assert "saída:" not in closed

    state.toggle_details()
    opened = plain_screen(state)
    assert "comando: clima são paulo" in opened
    assert "saída:" in opened
    assert "24 °C, céu limpo" in opened
    assert "820 ms" in opened


def test_tasks_panel_lists_background_and_cron() -> None:
    from maya_agent.tui.tasks import CronJob

    state = TuiState(orb="listening", connection="connected", tasks_open=True)
    state.apply(
        {
            "type": "background",
            "active": 1,
            "items": [{"run_id": "run-abcdef123456", "text": "Pesquisando passagens"}],
        }
    )
    state.set_jobs(
        [
            CronJob(id="job-1", name="Resumo diário", schedule="0 8 * * *", enabled=True),
            CronJob(id="job-2", name="Backup", schedule="0 3 * * *", enabled=False),
        ]
    )
    state.bump()

    output = plain_screen(state, width=120)
    assert "Tarefas · 1 background · 2 cron" in output
    assert "Pesquisando passagens" in output
    assert "Resumo diário" in output
    assert "Backup" in output
    assert "pausada" in output


def test_health_banner_renders_problem() -> None:
    from maya_agent.tui.tasks import HealthStatus

    state = TuiState(orb="listening", connection="connected")
    state.set_health(HealthStatus(hermes="ok", livekit="down", docker="ok"))

    output = plain_screen(state)
    assert "LiveKit offline" in output


def test_transcript_scrolls_to_older_messages() -> None:
    state = TuiState(orb="listening", connection="connected")
    now = time.time()
    state.entries = [
        TranscriptItem(
            id=f"m{i}",
            role="assistant",
            text=f"mensagem {i}",
            timestamp=now,
        )
        for i in range(40)
    ]
    state.bump()

    bottom = plain_screen(state)
    assert "mensagem 39" in bottom

    state.scroll_top()
    top = plain_screen(state)
    assert "mensagem 0" in top
    assert "mensagem 39" not in top
    assert "conversa · +" in top


def test_mic_meter_reflects_input_levels() -> None:
    from rich.console import Console

    from maya_agent.tui.render import render_screen

    state = TuiState(orb="listening", connection="connected", mic_on=True)
    console = Console(width=100, height=30, record=True, force_terminal=False, color_system=None)
    levels = [index / 47 for index in range(48)]

    console.print(render_screen(state, time.monotonic(), console, levels))
    output = console.export_text()

    ramp = set("▁▂▃▄▅▆▇")
    assert len(ramp & set(output)) >= 3


def test_assistant_markdown_is_rendered() -> None:
    state = TuiState(orb="listening", connection="connected")
    state.entries = [
        TranscriptItem(
            id="markdown-1",
            role="assistant",
            text=(
                "## 1. O que importa\n\n"
                "Seu problema **não** foi a lâmpada.\n\n"
                "- item um\n"
                "- item dois\n\n"
                "Link: [Positivo](https://example.com/positivo)"
            ),
            timestamp=time.time(),
        )
    ]
    state.bump()

    output = plain_screen(state, width=110)

    assert "1. O que importa" in output
    assert "##" not in output
    assert "**" not in output
    assert "• item um" in output
    assert "Positivo (https://example.com/positivo)" in output


def test_help_overlay_lists_shortcuts() -> None:
    state = TuiState(orb="listening", connection="connected", help_open=True)

    output = plain_screen(state, width=120)

    assert "ajuda" in output
    assert "Conversa" in output
    assert "Ferramentas" in output
    assert "Tarefas" in output
    assert "Sistema" in output


def test_focused_tool_shows_details_without_global_toggle() -> None:
    state = _tool_state()
    assert state.details_open is False

    state.focus_tool(1)
    output = plain_screen(state, width=110)

    assert "▶" in output
    assert "comando: clima são paulo" in output
    assert "24 °C, céu limpo" in output


def test_window_title_tracks_phase_and_help() -> None:
    from maya_agent.tui.render import window_title

    state = TuiState(orb="listening", connection="connected")
    assert window_title(state, time.monotonic()) == "Maya — ouvindo"

    state.help_open = True
    assert window_title(state, time.monotonic()) == "Maya — ajuda"

    state.help_open = False
    state.connection = "disconnected"
    assert window_title(state, time.monotonic()) == "Maya — desconectada"


def test_thinking_orb_ripples_over_time() -> None:
    first = render_orb_lines("thinking", 0.0, 32, 14)
    second = render_orb_lines("thinking", 0.2, 32, 14)

    assert [line.plain for line in first] != [line.plain for line in second]
