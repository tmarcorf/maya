from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

from .tasks import CronJob, HealthStatus, health_problem

OrbState = Literal[
    "idle",
    "waiting",
    "connecting",
    "listening",
    "thinking",
    "speaking",
    "muted",
    "error",
]
ConnectionState = Literal["connecting", "connected", "reconnecting", "disconnected"]
ToolStatus = Literal["running", "completed"]
PromptStatus = Literal["pending", "resolving", "resolved", "error"]

ORB_STATES: frozenset[str] = frozenset(
    {"idle", "waiting", "connecting", "listening", "thinking", "speaking", "muted", "error"}
)
MAX_ENTRIES = 300


def _now(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return time.time()
    return number if number > 0 else time.time()


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, str) and item.strip()]


@dataclass(slots=True)
class BackgroundTask:
    run_id: str
    text: str
    started_at: float | None = None


@dataclass(slots=True)
class TranscriptItem:
    id: str
    role: str
    text: str
    timestamp: float
    streaming: bool = False
    interrupted: bool = False
    kind: Literal["message"] = "message"


@dataclass(slots=True)
class ToolItem:
    id: str
    tool: str
    label: str | None
    status: ToolStatus
    timestamp: float
    duration_ms: int | None = None
    approximate: bool = False
    output: str | None = None
    error: bool = False
    kind: Literal["tool"] = "tool"


@dataclass(slots=True)
class ClarifyItem:
    id: str
    run_id: str
    request_id: str
    question: str
    choices: list[str]
    multi_select: bool
    execution_generation: int | None
    timestamp: float
    status: PromptStatus = "pending"
    answer: str | None = None
    error: str | None = None
    selected: list[str] = field(default_factory=list)
    kind: Literal["clarify"] = "clarify"


@dataclass(slots=True)
class ApprovalItem:
    id: str
    run_id: str
    request_id: str
    command: str
    description: str
    choices: list[str]
    execution_generation: int | None
    timestamp: float
    status: PromptStatus = "pending"
    choice: str | None = None
    error: str | None = None
    kind: Literal["approval"] = "approval"


Entry = TranscriptItem | ToolItem | ClarifyItem | ApprovalItem


@dataclass(slots=True)
class TuiState:
    orb: OrbState = "connecting"
    mic_on: bool = True
    user_speaking: bool = False
    connection: ConnectionState = "connecting"
    entries: list[Entry] = field(default_factory=list)
    error: str | None = None
    background_active: int = 0
    background_items: list[BackgroundTask] = field(default_factory=list)
    jobs: list[CronJob] = field(default_factory=list)
    jobs_loading: bool = False
    jobs_error: str | None = None
    job_busy: str | None = None
    selected_job: int = 0
    tasks_open: bool = False
    details_open: bool = False
    help_open: bool = False
    focused_tool: str | None = None
    scroll_offset: int = 0
    health: HealthStatus | None = None
    health_problem: str | None = None
    thinking_word: str = ""
    notice: str = ""
    notice_until: float = 0.0
    version: int = 0

    def bump(self) -> None:
        self.version += 1

    def _append(self, entry: Entry) -> None:
        self.entries.append(entry)
        if len(self.entries) > MAX_ENTRIES:
            del self.entries[: len(self.entries) - MAX_ENTRIES]
        self.bump()

    def _find(self, item_id: str) -> Entry | None:
        for entry in reversed(self.entries):
            if entry.id == item_id:
                return entry
        return None

    def set_connection(self, connection: ConnectionState) -> None:
        if connection == self.connection:
            return
        self.connection = connection
        if connection != "connected":
            self.orb = "connecting"
        self.bump()

    def set_jobs(self, jobs: list[CronJob]) -> None:
        self.jobs = jobs
        if self.selected_job >= len(jobs):
            self.selected_job = max(0, len(jobs) - 1)
        self.bump()

    def set_jobs_loading(self, loading: bool) -> None:
        if loading == self.jobs_loading:
            return
        self.jobs_loading = loading
        self.bump()

    def set_jobs_error(self, error: str | None) -> None:
        self.jobs_error = error
        self.bump()

    def set_job_busy(self, job_id: str | None) -> None:
        self.job_busy = job_id
        self.bump()

    def set_health(self, health: HealthStatus | None) -> None:
        self.health = health
        self.health_problem = health_problem(health)
        self.bump()

    def toggle_tasks(self) -> None:
        self.tasks_open = not self.tasks_open
        self.bump()

    def toggle_details(self) -> None:
        self.details_open = not self.details_open
        self.bump()

    def toggle_help(self) -> None:
        self.help_open = not self.help_open
        self.bump()

    def close_help(self) -> None:
        if not self.help_open:
            return
        self.help_open = False
        self.bump()

    def focus_tool(self, delta: int) -> None:
        tools = [entry for entry in self.entries if isinstance(entry, ToolItem)]
        if not tools:
            if self.focused_tool is not None:
                self.focused_tool = None
                self.bump()
            return
        ids = [tool.id for tool in tools]
        if self.focused_tool in ids:
            index = (ids.index(self.focused_tool) + delta) % len(ids)
        else:
            index = 0 if delta >= 0 else len(ids) - 1
        self.focused_tool = ids[index]
        self.bump()

    def focused_tool_item(self) -> ToolItem | None:
        for entry in self.entries:
            if isinstance(entry, ToolItem) and entry.id == self.focused_tool:
                return entry
        return None

    def move_job(self, delta: int) -> None:
        if not self.jobs:
            self.selected_job = 0
            return
        self.selected_job = (self.selected_job + delta) % len(self.jobs)
        self.bump()

    def scroll(self, delta: int) -> None:
        self.scroll_offset = max(0, self.scroll_offset + delta)
        self.bump()

    def scroll_top(self) -> None:
        self.scroll_offset = 1_000_000
        self.bump()

    def scroll_bottom(self) -> None:
        self.scroll_offset = 0
        self.bump()

    def set_notice(self, text: str, seconds: float = 2.5) -> None:
        self.notice = text
        self.notice_until = time.monotonic() + seconds
        self.bump()

    def set_thinking_word(self, word: str) -> None:
        if word == self.thinking_word:
            return
        self.thinking_word = word
        self.bump()

    def set_mic(self, enabled: bool) -> None:
        if enabled == self.mic_on:
            return
        self.mic_on = enabled
        if self.orb not in {"thinking", "speaking"}:
            self.orb = "listening" if enabled else "muted"
        self.bump()

    def pending_clarify(self) -> ClarifyItem | None:
        for entry in reversed(self.entries):
            if isinstance(entry, ClarifyItem) and entry.status in {"pending", "resolving"}:
                return entry
        return None

    def pending_approval(self) -> ApprovalItem | None:
        for entry in reversed(self.entries):
            if isinstance(entry, ApprovalItem) and entry.status in {"pending", "resolving"}:
                return entry
        return None

    def apply(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if not isinstance(kind, str):
            return
        handler = getattr(self, f"_on_{kind}", None)
        if handler is None:
            return
        handler(event)

    def _on_state(self, event: dict[str, Any]) -> None:
        state = event.get("state")
        if isinstance(state, str) and state in ORB_STATES:
            self.orb = state  # type: ignore[assignment]
        mic = event.get("mic")
        if isinstance(mic, bool):
            self.mic_on = mic
        self.bump()

    def _on_user_speaking(self, event: dict[str, Any]) -> None:
        self.user_speaking = bool(event.get("speaking"))
        self.bump()

    def _upsert_transcript(self, event: dict[str, Any], *, delta: bool) -> None:
        item_id = str(event.get("id") or f"msg-{time.time_ns()}")
        text = event.get("text")
        chunk = text if isinstance(text, str) else ""
        existing = self._find(item_id)
        if isinstance(existing, TranscriptItem):
            existing.text = (existing.text + chunk) if delta else chunk
            existing.streaming = event.get("streaming", existing.streaming)
            if "interrupted" in event:
                existing.interrupted = bool(event.get("interrupted"))
            self.bump()
            return
        role = str(event.get("role") or "assistant")
        self._append(
            TranscriptItem(
                id=item_id,
                role=role,
                text=chunk,
                timestamp=_now(event.get("timestamp")),
                streaming=bool(event.get("streaming", delta)),
                interrupted=bool(event.get("interrupted", False)),
            )
        )

    def _on_transcript(self, event: dict[str, Any]) -> None:
        self._upsert_transcript(event, delta=False)

    def _on_transcript_start(self, event: dict[str, Any]) -> None:
        item_id = str(event.get("id") or f"msg-{time.time_ns()}")
        if self._find(item_id) is not None:
            return
        self._append(
            TranscriptItem(
                id=item_id,
                role=str(event.get("role") or "assistant"),
                text="",
                timestamp=_now(event.get("timestamp")),
                streaming=True,
            )
        )

    def _on_transcript_delta(self, event: dict[str, Any]) -> None:
        self._upsert_transcript(event, delta=True)

    def _on_transcript_end(self, event: dict[str, Any]) -> None:
        item_id = str(event.get("id") or "")
        existing = self._find(item_id)
        if not isinstance(existing, TranscriptItem):
            self._upsert_transcript(event, delta=False)
            return
        text = event.get("text")
        if isinstance(text, str) and text:
            existing.text = text
        existing.streaming = False
        existing.interrupted = bool(event.get("interrupted", False))
        self.bump()

    def _on_tool(self, event: dict[str, Any]) -> None:
        tool_id = str(event.get("toolCallId") or event.get("tool") or time.time_ns())
        status: ToolStatus = "completed" if event.get("status") == "completed" else "running"
        existing = self._find(tool_id)
        if isinstance(existing, ToolItem):
            existing.tool = str(event.get("tool") or existing.tool)
            existing.label = _text(event.get("label")) or existing.label
            existing.status = status
            existing.duration_ms = event.get("duration_ms", existing.duration_ms)
            if "approximate" in event:
                existing.approximate = bool(event.get("approximate"))
            self.bump()
            return
        self._append(
            ToolItem(
                id=tool_id,
                tool=str(event.get("tool") or "tool"),
                label=_text(event.get("label")) or None,
                status=status,
                timestamp=_now(event.get("timestamp")),
                duration_ms=event.get("duration_ms"),
            )
        )

    def _on_tool_result(self, event: dict[str, Any]) -> None:
        tool_id = str(event.get("toolCallId") or "")
        if not tool_id:
            return
        existing = self._find(tool_id)
        if not isinstance(existing, ToolItem):
            self._on_tool({**event, "status": "completed"})
            existing = self._find(tool_id)
        if isinstance(existing, ToolItem):
            existing.output = _text(event.get("output")) or existing.output
            existing.error = bool(event.get("error"))
            existing.duration_ms = event.get("duration_ms", existing.duration_ms)
            existing.approximate = bool(event.get("approximate", False))
            existing.status = "completed"
            self.bump()

    def _on_tools_done(self, _event: dict[str, Any]) -> None:
        changed = False
        for entry in self.entries:
            if isinstance(entry, ToolItem) and entry.status == "running":
                entry.status = "completed"
                changed = True
        if changed:
            self.bump()

    def _on_clarify(self, event: dict[str, Any]) -> None:
        run_id = _text(event.get("run_id"))
        request_id = _text(event.get("request_id"))
        if not run_id or not request_id:
            return
        item_id = f"clarify-{request_id}"
        if self._find(item_id) is not None:
            return
        generation = event.get("execution_generation")
        self._append(
            ClarifyItem(
                id=item_id,
                run_id=run_id,
                request_id=request_id,
                question=_text(event.get("question")),
                choices=_string_list(event.get("choices")),
                multi_select=bool(event.get("multi_select")),
                execution_generation=generation if isinstance(generation, int) else None,
                timestamp=_now(event.get("timestamp")),
            )
        )

    def _on_clarify_done(self, event: dict[str, Any]) -> None:
        request_id = _text(event.get("request_id"))
        changed = False
        for entry in self.entries:
            if not isinstance(entry, ClarifyItem) or entry.status not in {"pending", "resolving"}:
                continue
            if request_id and entry.request_id != request_id:
                continue
            entry.status = "resolved"
            changed = True
        if changed:
            self.bump()

    def _on_approval(self, event: dict[str, Any]) -> None:
        run_id = _text(event.get("run_id"))
        request_id = _text(event.get("request_id"))
        if not run_id or not request_id:
            return
        item_id = f"approval-{request_id}"
        if self._find(item_id) is not None:
            return
        choices = _string_list(event.get("choices")) or ["once", "deny"]
        generation = event.get("execution_generation")
        self._append(
            ApprovalItem(
                id=item_id,
                run_id=run_id,
                request_id=request_id,
                command=_text(event.get("command")),
                description=_text(event.get("description")),
                choices=choices,
                execution_generation=generation if isinstance(generation, int) else None,
                timestamp=_now(event.get("timestamp")),
            )
        )

    def _on_error(self, event: dict[str, Any]) -> None:
        self.error = _text(event.get("message")) or "Erro inesperado."
        self.orb = "error"
        self.bump()

    def _on_run(self, event: dict[str, Any]) -> None:
        if event.get("status") == "active":
            self.error = None
            self.bump()

    def _on_background(self, event: dict[str, Any]) -> None:
        active = event.get("active")
        self.background_active = max(0, int(active)) if isinstance(active, int) else 0
        items: list[BackgroundTask] = []
        raw = event.get("items")
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict):
                    continue
                started = item.get("started_at")
                items.append(
                    BackgroundTask(
                        run_id=str(item.get("run_id") or ""),
                        text=_text(item.get("text")) or "Turno em background",
                        started_at=started if isinstance(started, (int, float)) else None,
                    )
                )
        self.background_items = items
        if self.background_active > 0:
            self.tasks_open = True
        self.bump()
