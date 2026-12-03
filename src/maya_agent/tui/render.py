from __future__ import annotations

import io
import re
import textwrap
import time

from rich.align import Align
from rich.console import Console, Group, RenderableType
from rich.layout import Layout
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .model import (
    ApprovalItem,
    ClarifyItem,
    Entry,
    ToolItem,
    TranscriptItem,
    TuiState,
)
from .orb import PHASE_HINTS, PHASE_LABELS, render_orb_lines
from .tasks import tasks_summary
from .toolmeta import tool_meta, tool_title

ACCENT = "#5eead4"
INFO = "#60a5fa"
WARN = "#fbbf24"
DANGER = "#f87171"
SUCCESS = "#4ade80"
PURPLE = "#c4b5fd"
PINK = "#f9a8d4"
TEXT = "#e6edf3"
SEC = "#b2bac5"
MUTED = "#8b95a3"
DIM = "#67707d"
BORDER = "#2a2a2f"
SURFACE = "#141416"

ORB_STATE_COLOR = {
    "idle": "#7dd3fc",
    "waiting": "#60a5fa",
    "connecting": "#94a3b8",
    "listening": ACCENT,
    "thinking": WARN,
    "speaking": PURPLE,
    "muted": "#94a3b8",
    "error": DANGER,
}

APPROVAL_LABELS = {
    "once": "Aprovar uma vez",
    "session": "Aprovar nesta sessão",
    "always": "Aprovar sempre",
    "deny": "Negar",
}
APPROVAL_KEYS = {"once": "y", "session": "s", "always": "a", "deny": "n"}
_MD_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_MARKDOWN_CACHE: dict[tuple[str, str, int], list[Text]] = {}

CLARIFY_STATUS = {
    "pending": "aguardando",
    "resolving": "enviando…",
    "resolved": "respondida",
    "error": "erro",
}
THINKING_WORDS = (
    "Pensando",
    "Refletindo",
    "Cogitando",
    "Maquinando",
    "Ruminando",
    "Arquitetando",
    "Borbulhando ideias",
    "Tecendo a resposta",
    "Consultando os arquivos",
    "Organizando os pensamentos",
    "Cruzando informações",
    "Destilando a resposta",
    "Procurando o fio da meada",
    "Juntando as peças",
    "Pesando as opções",
    "Lapidando a ideia",
    "Costurando os fatos",
    "Montando o quebra-cabeça",
)


def _clock(timestamp: float) -> str:
    try:
        return time.strftime("%H:%M", time.localtime(timestamp))
    except (OverflowError, OSError, ValueError):
        return "--:--"


def _cut(text: str, width: int) -> str:
    if len(text) <= width:
        return text
    return text[: max(0, width - 1)] + "…"


def _wrap(text: str, width: int, style: str = TEXT) -> list[Text]:
    width = max(8, width)
    chunks: list[str] = []
    for paragraph in text.splitlines() or [""]:
        chunks.extend(textwrap.wrap(paragraph, width=width) or [""])
    return [Text(chunk, style=style) for chunk in chunks]


def _blank() -> Text:
    return Text("")


def _expand_links(text: str) -> str:
    return _MD_LINK.sub(lambda match: f"{match.group(1)} ({match.group(2)})", text)


def _markdown_lines(text: str, width: int, key: str) -> list[Text]:
    width = max(8, width)
    cache_key = (key, text, width)
    cached = _MARKDOWN_CACHE.get(cache_key)
    if cached is not None:
        return cached

    console = Console(
        width=width,
        file=io.StringIO(),
        force_terminal=True,
        color_system="truecolor",
    )
    renderable = Markdown(_expand_links(text))
    rendered = console.render_lines(renderable, console.options.update(width=width), pad=False)
    lines: list[Text] = []
    for segments in rendered:
        line = Text()
        for segment in segments:
            line.append(segment.text, style=segment.style)
        lines.append(line)
    while lines and lines[-1].cell_len == 0:
        lines.pop()
    if not lines:
        lines = [Text("")]

    if len(_MARKDOWN_CACHE) > 64:
        _MARKDOWN_CACHE.clear()
    _MARKDOWN_CACHE[cache_key] = lines
    return lines


def _background(line: Text, width: int) -> Text:
    if line.cell_len < width:
        line.append(" " * (width - line.cell_len))
    line.style = f"on {SURFACE}"
    return line


def _levels_for_width(values: list[float], count: int) -> list[float]:
    if count <= 0:
        return []
    if not values:
        return [0.0] * count
    if len(values) == 1:
        return [values[0]] * count
    last = len(values) - 1
    resampled: list[float] = []
    for index in range(count):
        position = index * last / (count - 1) if count > 1 else 0.0
        low = int(position)
        high = min(last, low + 1)
        fraction = position - low
        resampled.append(values[low] * (1 - fraction) + values[high] * fraction)
    return resampled


def _phase_label(state: TuiState, now: float) -> str:
    if state.orb == "thinking":
        if state.thinking_word:
            return f"{state.thinking_word}…"
        index = int(now / 2.5) % len(THINKING_WORDS)
        return f"{THINKING_WORDS[index]}…"
    return PHASE_LABELS.get(state.orb, state.orb)


def _output_lines(output: str, width: int, max_lines: int = 8) -> list[str]:
    wrapped: list[str] = []
    for line in output.replace("\r", "").splitlines():
        wrapped.extend(textwrap.wrap(line, width=width) or [""])
    if len(wrapped) > max_lines:
        extra = len(wrapped) - max_lines
        wrapped = [*wrapped[:max_lines], f"… (+{extra} linhas)"]
    return wrapped


def _tool_status(tool: ToolItem) -> tuple[str, str]:
    if tool.status == "running":
        return "executando", WARN
    if tool.error:
        return "falhou", DANGER
    if tool.duration_ms:
        prefix = "~" if tool.approximate else ""
        return f"{prefix}{tool.duration_ms} ms", SUCCESS
    return "concluída", SUCCESS


def _tool_row(
    tool: ToolItem,
    width: int,
    *,
    grouped: bool,
    details_open: bool,
    focused: bool = False,
) -> list[Text]:
    meta = tool_meta(tool.tool)
    title = tool_title(tool.tool, tool.label)
    status, status_style = _tool_status(tool)
    prefix = "▶ " if focused else ("│ " if grouped else "◆ ")
    tool_name = tool.tool
    reserve = len(status) + 3
    available = max(8, width - len(prefix) - len(meta.icon) - 2 - reserve - len(tool_name))
    title = _cut(title, available)

    row = Text()
    row.append(prefix, style=BORDER)
    row.append(f"{meta.icon} ", style=INFO if focused else PURPLE)
    row.append(
        title,
        style=f"bold {ACCENT}" if focused else (DANGER if tool.error else SEC),
    )
    if tool_name:
        row.append(" · ", style=BORDER)
        row.append(tool_name, style=DIM)
    row.append(" " * max(1, width - row.cell_len - len(status)), style="")
    row.append(status, style=status_style)
    lines = [row]

    show_details = details_open or tool.error or focused
    if not show_details:
        return lines

    indent = "│   " if grouped else "  "
    detail_width = max(10, width - len(indent) - 2)
    if tool.label:
        label = Text()
        label.append(f"{indent}comando: ", style=DIM)
        label.append(tool.label, style=SEC)
        lines.append(label)
    if tool.output:
        lines.append(Text(f"{indent}saída:", style=DIM))
        for chunk in _output_lines(tool.output, detail_width):
            lines.append(Text(f"{indent}  {chunk}", style=DANGER if tool.error else MUTED))
    elif tool.error:
        lines.append(Text(f"{indent}sem saída detalhada", style=DIM))
    return lines


def _tool_group_lines(
    tools: list[ToolItem],
    width: int,
    details_open: bool,
    focused_id: str | None = None,
) -> list[Text]:
    width = max(20, width)
    if len(tools) == 1:
        return _tool_row(
            tools[0],
            width,
            grouped=False,
            details_open=details_open,
            focused=tools[0].id == focused_id,
        )

    running = sum(1 for tool in tools if tool.status == "running")
    failed = sum(1 for tool in tools if tool.error)
    unique = len({tool.tool for tool in tools})
    if running:
        status = f"{running} em execução"
    elif failed:
        status = f"{failed} com erro"
    else:
        status = "concluídas"
    calls = f"{len(tools)} chamadas"
    tools_label = f"{unique} ferramenta" + ("s" if unique != 1 else "")
    hint = "[d] ocultar" if details_open else "[d] detalhes"

    head = Text()
    head.append("┌ ", style=BORDER)
    head.append(f"{calls} · {tools_label} · {status}", style=MUTED)
    head.append(" ", style="")
    head.append(hint + " ", style=DIM)
    head.append("─" * max(0, width - head.cell_len - 1), style=BORDER)

    lines = [head]
    for tool in tools:
        lines.extend(
            _tool_row(
                tool,
                width,
                grouped=True,
                details_open=details_open,
                focused=tool.id == focused_id,
            )
        )
    lines.append(Text("└" + "─" * max(0, width - 1), style=BORDER))
    return lines


def _clarify_lines(item: ClarifyItem, width: int) -> list[Text]:
    lines: list[Text] = []
    head = Text()
    head.append("◇  MAYA PERGUNTA", style=f"bold {INFO}")
    head.append(f"  · {CLARIFY_STATUS.get(item.status, item.status)}", style=DIM)
    lines.append(head)
    if item.question:
        lines.extend(_wrap(item.question, width, TEXT))
    if item.status in {"pending", "resolving"}:
        if item.choices:
            for index, choice in enumerate(item.choices[:9], start=1):
                mark = "●" if choice in item.selected else " "
                style = INFO if choice in item.selected else SEC
                lines.append(Text(f"  [{index}] {choice} {mark}", style=style))
        lines.append(Text("  digite um número, r para texto livre, 0 para pular", style=DIM))
    elif item.status == "resolved":
        answer = item.answer if item.answer is not None else "(pulado)"
        lines.extend(_wrap(f"Resposta: {answer}", width, MUTED))
    if item.error:
        lines.append(Text(f"Erro: {item.error}", style=DANGER))
    return lines


def _approval_lines(item: ApprovalItem, width: int) -> list[Text]:
    lines: list[Text] = []
    head = Text()
    head.append("⚠  APROVAÇÃO NECESSÁRIA", style=f"bold {WARN}")
    head.append(f"  · {CLARIFY_STATUS.get(item.status, item.status)}", style=DIM)
    lines.append(head)
    if item.command:
        lines.append(Text(f"$ {item.command}", style=PINK))
    if item.description:
        lines.extend(_wrap(item.description, width, SEC))
    if item.status in {"pending", "resolving"}:
        parts = []
        for choice in item.choices:
            key = APPROVAL_KEYS.get(choice, choice[:1])
            parts.append(f"[{key}] {APPROVAL_LABELS.get(choice, choice)}")
        lines.append(Text("  " + "   ".join(parts), style=SEC))
    elif item.status == "resolved":
        label = APPROVAL_LABELS.get(item.choice or "", item.choice or "")
        lines.append(Text(f"Decisão: {label}", style=MUTED))
    if item.error:
        lines.append(Text(f"Erro: {item.error}", style=DANGER))
    return lines


def _message_head(item: TranscriptItem) -> Text:
    if item.role == "user":
        head = Text()
        head.append("> VOCÊ", style=f"bold {INFO}")
        head.append(f" · {_clock(item.timestamp)}", style=DIM)
        return head
    head = Text()
    head.append("◆ MAYA", style=f"bold {ACCENT}")
    head.append(f" · {_clock(item.timestamp)}", style=DIM)
    if item.streaming:
        head.append(" · digitando", style=DIM)
    if item.interrupted:
        head.append(" · interrompida", style=WARN)
    return head


_TRANSCRIPT_CACHE: dict[tuple[int, int, int, bool, str | None], tuple[TuiState, list[Text]]] = {}


def _cached_transcript(state: TuiState, width: int) -> list[Text]:
    key = (id(state), state.version, width, state.details_open, state.focused_tool)
    cached = _TRANSCRIPT_CACHE.get(key)
    if cached is not None and cached[0] is state:
        return cached[1]
    lines = transcript_lines(state, width)
    _TRANSCRIPT_CACHE.clear()
    _TRANSCRIPT_CACHE[key] = (state, lines)
    return lines


def transcript_lines(state: TuiState, width: int) -> list[Text]:
    lines: list[Text] = []
    index = 0
    entries = state.entries
    while index < len(entries):
        entry = entries[index]
        if isinstance(entry, ToolItem):
            group: list[ToolItem] = []
            while index < len(entries) and isinstance(entries[index], ToolItem):
                group.append(entries[index])
                index += 1
            lines.extend(_tool_group_lines(group, width, state.details_open, state.focused_tool))
            lines.append(_blank())
            continue
        lines.extend(_render_entry(entry, width))
        lines.append(_blank())
        index += 1
    while lines and lines[-1].cell_len == 0:
        lines.pop()
    return lines


def _render_entry(entry: Entry, width: int) -> list[Text]:
    if isinstance(entry, TranscriptItem):
        head = _message_head(entry)
        if entry.role == "assistant" and not entry.streaming and entry.text.strip():
            return [head, *_markdown_lines(entry.text, width, entry.id)]
        body_style = SEC if entry.role == "user" else TEXT
        text = f"{entry.text}▍" if entry.streaming else entry.text
        return [head, *_wrap(text, width, body_style)]
    if isinstance(entry, ClarifyItem):
        return _clarify_lines(entry, width)
    if isinstance(entry, ApprovalItem):
        return _approval_lines(entry, width)
    return []


def _tasks_lines(state: TuiState, width: int) -> list[Text]:
    lines: list[Text] = []
    summary = tasks_summary(state.background_active, len(state.jobs))
    head = Text()
    head.append("Tarefas", style=f"bold {SEC}")
    head.append(f" · {summary}", style=DIM)
    head.append("   [t] fechar", style=DIM)
    lines.append(head)

    bg_head = Text()
    bg_head.append("Background", style=f"bold {WARN if state.background_active else MUTED}")
    if state.background_active:
        bg_head.append(f"  ({state.background_active})", style=WARN)
    lines.append(bg_head)
    if state.background_items:
        for item in state.background_items:
            suffix = item.run_id[-8:] if item.run_id else "em execução"
            row = Text()
            row.append("  • ", style=WARN)
            row.append(_cut(item.text, max(10, width - 18)), style=SEC)
            row.append(f"  {suffix}", style=DIM)
            lines.append(row)
    else:
        lines.append(Text("  Nenhuma tarefa em background.", style=DIM))

    cron_head = Text()
    cron_head.append("Cron jobs", style=f"bold {MUTED}")
    if state.jobs_loading:
        cron_head.append("  atualizando…", style=DIM)
    cron_head.append("   [R] atualizar", style=DIM)
    lines.append(cron_head)
    if state.jobs_error:
        lines.append(Text("  " + _cut(state.jobs_error, max(10, width - 4)), style=DANGER))
    if not state.jobs and not state.jobs_loading:
        lines.append(Text("  Nenhum cron job cadastrado.", style=DIM))
    for index, job in enumerate(state.jobs):
        selected = index == state.selected_job
        row = Text()
        row.append("  ▸ " if selected else "    ", style=INFO if selected else BORDER)
        row.append(_cut(job.name, max(8, width - 46)), style=TEXT if selected else SEC)
        row.append("  ", style="")
        row.append(_cut(job.schedule, 18), style=DIM)
        row.append("  ", style="")
        row.append("ativa" if job.enabled else "pausada", style=SUCCESS if job.enabled else WARN)
        if state.job_busy == job.id:
            row.append(" · enviando…", style=WARN)
        lines.append(row)
    if state.jobs:
        lines.append(Text("  [j/k] selecionar · [p] pausar/retomar · [r] rodar agora", style=DIM))
    return lines


def _health_banner(state: TuiState, width: int) -> Text | None:
    if not state.health_problem:
        return None
    line = Text()
    line.append(" ⚠ ", style=f"bold {DANGER}")
    line.append(_cut(state.health_problem, max(10, width - 4)), style=WARN)
    return _background(line, width)


def _sidebar(
    state: TuiState,
    now: float,
    width: int,
    body_height: int,
    mic_levels: float | list[float],
) -> Layout:
    phase = state.orb
    color = ORB_STATE_COLOR.get(phase, ACCENT)
    available = max(8, body_height - 3)
    panel_budget = max(0, available - 6)
    session_height = min(6, panel_budget)
    panel_budget -= session_height
    mic_height = min(5, panel_budget)
    panel_budget -= mic_height
    keys_height = min(8, panel_budget)
    orb_height = max(4, min(18, available - session_height - mic_height - keys_height))
    orb_width = max(12, width)

    orb_lines = render_orb_lines(phase, now, orb_width, orb_height)
    orb_group = Group(*orb_lines)
    phase_line = Align.center(Text(_phase_label(state, now), style=f"bold {color}"))
    hint = Align.center(Text(PHASE_HINTS.get(phase, ""), style=DIM))

    session = Table.grid(padding=(0, 1))
    session.add_column(style=MUTED, no_wrap=True)
    session.add_column(style=SEC, justify="right", no_wrap=True)
    session.add_row("perfil", "maya-voice")
    session.add_row("stt", "whisper large-v3")
    session.add_row("tts", "elevenlabs")
    session.add_row("conexão", state.connection)
    session.add_row("tarefas", tasks_summary(state.background_active, len(state.jobs)))

    meter_count = max(6, width - 4)
    meter = Text(justify="left", no_wrap=True)
    ramp = "▁▂▃▄▅▆▇█"
    source = [float(mic_levels)] if isinstance(mic_levels, (int, float)) else list(mic_levels)
    values = _levels_for_width(source, meter_count)
    for value in values:
        if not state.mic_on:
            meter.append(" ", style=color)
            continue
        index = max(1, min(len(ramp) - 1, int(value * (len(ramp) - 1) + 0.5)))
        style = DANGER if value >= 0.88 else WARN if value >= 0.68 else color
        meter.append(ramp[index], style=style)

    mic_state = Text("● ativo", style=SUCCESS) if state.mic_on else Text("● pausado", style=WARN)

    keys = Table.grid(padding=(0, 1))
    keys.add_column(style=MUTED)
    keys.add_column(justify="right", style=SEC)
    keys.add_row("Microfone", "m")
    keys.add_row("Tarefas", "t")
    keys.add_row("Detalhes de tools", "d")
    keys.add_row("Nova conversa", "n")
    keys.add_row("Histórico", "PgUp/PgDn")
    keys.add_row("Sair", "Ctrl+C")

    children = [Layout(Group(orb_group, phase_line, hint), name="orb")]
    if session_height:
        children.append(
            Layout(
                Panel(session, title="sessão", border_style=BORDER, padding=(0, 1)),
                size=session_height,
            )
        )
    if mic_height:
        children.append(
            Layout(
                Panel(
                    Group(mic_state, meter),
                    title="microfone",
                    border_style=BORDER,
                    padding=(0, 1),
                ),
                size=mic_height,
            )
        )
    if keys_height:
        children.append(
            Layout(
                Panel(keys, title="atalhos", border_style=BORDER, padding=(0, 1)),
                size=keys_height,
            )
        )
    side = Layout()
    side.split_column(*children)
    return side


def _header(state: TuiState, now: float, width: int) -> Text:
    phase = state.orb
    color = ORB_STATE_COLOR.get(phase, ACCENT)
    line = Text()
    line.append(" maya", style=f"bold {color}")
    line.append(" — voice · ", style=DIM)
    line.append(_phase_label(state, now), style=color)
    return _background(line, width)


def _footer(state: TuiState, now: float, width: int, input_mode: str, buffer: str) -> Group:
    prompt = Text()
    if input_mode == "clarify":
        prompt.append(" > resposta: ", style=ACCENT)
        prompt.append(buffer, style=TEXT)
        prompt.append("▍", style=ACCENT)
    elif state.notice and now < state.notice_until:
        prompt.append(" > ", style=ACCENT)
        prompt.append(state.notice, style=SUCCESS)
    else:
        prompt.append(" > ", style=ACCENT)
        prompt.append("Pressione e fale, ou responda um cartão acima.", style=DIM)

    status = Text()
    phase = state.orb
    color = ORB_STATE_COLOR.get(phase, ACCENT)
    status.append(" ● ", style=color)
    status.append(_phase_label(state, now), style=color)
    status.append("  │  mic ", style=BORDER)
    status.append("on" if state.mic_on else "off", style=SEC)
    if state.background_active:
        status.append("  │  background ", style=BORDER)
        status.append(str(state.background_active), style=WARN)
    if state.error:
        status.append("  │  ", style=BORDER)
        status.append(_cut(state.error, 48), style=DANGER)
    hints = "? ajuda · t tarefas · d detalhes · [ ] tools · m mic · Ctrl+C sair "
    if width < 100:
        hints = "? ajuda · t tarefas · d detalhes "
    status.append(" " * max(1, width - status.cell_len - len(hints)), style="")
    status.append(hints, style=DIM)

    return Group(_background(prompt, width), _background(status, width))


def _help_column(rows: list[tuple[str, str]]) -> Table:
    table = Table.grid(padding=(0, 1))
    table.add_column(style=ACCENT, no_wrap=True, width=13)
    table.add_column(style=SEC)
    for key, description in rows:
        if key == "§":
            table.add_row(Text(description, style=f"bold {INFO}"), Text(""))
        else:
            table.add_row(key, description)
    return table


def _help_table() -> Table:
    left = _help_column(
        [
            ("§", "Conversa"),
            ("m", "pausar/ativar microfone"),
            ("Esc", "interromper a Maya"),
            ("Y", "copiar última resposta"),
            ("PgUp/PgDn", "rolar transcript"),
            ("Home/End", "topo / fim"),
            ("n", "nova conversa"),
            ("c", "reconectar"),
            ("§", "Ferramentas"),
            ("d", "detalhes de todas"),
            ("[ ]", "focar ferramenta"),
            ("y", "copiar saída da ferramenta"),
        ]
    )
    right = _help_column(
        [
            ("§", "Tarefas"),
            ("t", "abrir/fechar painel"),
            ("j/k", "selecionar cron"),
            ("p", "pausar/retomar"),
            ("r", "rodar agora"),
            ("R", "atualizar jobs"),
            ("§", "Clarify"),
            ("1-9", "escolher opção"),
            ("0", "pular"),
            ("r", "responder por texto"),
            ("Enter", "confirmar multi"),
            ("§", "Aprovação"),
            ("y/s/a/n", "uma vez/sessão/sempre/negar"),
            ("§", "Sistema"),
            ("H", "atualizar health"),
            ("?", "esta ajuda"),
            ("Ctrl+C", "sair"),
        ]
    )
    outer = Table.grid(padding=(0, 3), expand=True)
    outer.add_column(ratio=1)
    outer.add_column(ratio=1)
    outer.add_row(left, right)
    return outer


def window_title(state: TuiState, now: float) -> str:
    if state.help_open:
        return "Maya — ajuda"
    if state.connection == "connected":
        return f"Maya — {_phase_label(state, now).rstrip('…')}"
    labels = {
        "connecting": "conectando",
        "reconnecting": "reconectando",
        "disconnected": "desconectada",
    }
    return f"Maya — {labels.get(state.connection, state.connection)}"


def render_screen(
    state: TuiState,
    now: float,
    console: Console,
    mic_levels: float | list[float],
    input_mode: str = "normal",
    buffer: str = "",
) -> RenderableType:
    size = console.size
    width, height = size.width, size.height
    if width < 50 or height < 16:
        return Text(
            "Terminal muito pequeno. Redimensione para pelo menos 50x16.",
            style=WARN,
        )

    side_width = max(30, min(42, width // 3))
    banner = _health_banner(state, width)
    body_height = max(8, height - 3 - (1 if banner is not None else 0))

    layout = Layout()
    children: list[Layout] = [_header_layout(state, now, width)]
    if banner is not None:
        children.append(Layout(banner, size=1))
    children.append(Layout(name="body"))
    children.append(Layout(_footer(state, now, width, input_mode, buffer), size=2))
    layout.split_column(*children)

    main_width = max(20, width - side_width - 4)
    if state.help_open:
        help_panel = Panel(
            _help_table(),
            title="ajuda · ?/Esc fecha",
            title_align="left",
            border_style=BORDER,
            padding=(0, 1),
        )
        layout["body"].split_row(
            Layout(
                _sidebar(state, now, side_width, body_height, mic_levels),
                size=side_width,
            ),
            Layout(help_panel),
        )
        return layout

    tasks_height = 0
    if state.tasks_open and body_height >= 14:
        tasks_height = min(14, max(6, body_height // 2))
    visible = max(4, body_height - 2 - tasks_height)

    lines = _cached_transcript(state, main_width)
    total = len(lines)
    max_offset = max(0, total - visible)
    offset = min(state.scroll_offset, max_offset)
    end = max(0, total - offset)
    start = max(0, end - visible)
    shown = lines[start:end]
    if not shown:
        shown = [
            Text(
                "A conversa aparece aqui. Fale com a Maya — ou aguarde a saudação.",
                style=DIM,
            )
        ]
    title = "conversa" + (f" · +{offset} linhas" if offset else "")
    transcript_panel = Panel(
        Group(*shown),
        border_style=BORDER,
        padding=(0, 1),
        title=title,
        title_align="left",
    )

    main_layout = Layout()
    if tasks_height:
        main_layout.split_column(
            Layout(transcript_panel),
            Layout(
                Panel(
                    Group(*_tasks_lines(state, main_width)),
                    border_style=BORDER,
                    padding=(0, 1),
                    title="tarefas",
                    title_align="left",
                ),
                size=tasks_height,
            ),
        )
    else:
        main_layout.update(transcript_panel)

    layout["body"].split_row(
        Layout(_sidebar(state, now, side_width, body_height, mic_levels), size=side_width),
        main_layout,
    )
    return layout


def _header_layout(state: TuiState, now: float, width: int) -> Layout:
    return Layout(_header(state, now, width), size=1)


def plain_screen(state: TuiState, width: int = 100) -> str:
    console = Console(width=width, record=True, force_terminal=False)
    console.print(render_screen(state, time.monotonic(), console, 0.0))
    return console.export_text()
