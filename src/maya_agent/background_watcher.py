from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import aiohttp

from .config import HermesSettings

logger = logging.getLogger("maya.background")

COMPLETION_DISPLAY_KINDS = frozenset({"async_delegation_complete", "process_complete", "hidden"})
DEFAULT_MESSAGE_LIMIT = 50
MAX_SPOKEN_CHARS = 900
MAX_SUMMARY_CHARS = 320
MAX_SEEN_MESSAGES = 500

MessagesFetcher = Callable[[], Awaitable[list[dict[str, Any]]]]

_TASK_HEADER = re.compile(r"TASK\s+\d+/\d+:\s*(?P<goal>.*?)\s*\(status=(?P<status>[^,)]+)")
_STATUS = re.compile(r"status=([A-Za-z_-]+)")
_DELEGATION_ID = re.compile(r"(deleg_[A-Za-z0-9]+)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL = re.compile(r"https?://\S+")
_PATH = re.compile(r"(?:/(?:home|Users|usr|var|tmp|opt|etc)/[^\s,;:]+|~/[^\s,;:]+)")
_MARKDOWN = re.compile(r"\*{2,}|_{2,}|`+|^#{1,6}\s*|>+|\|+", re.MULTILINE)
_WHITESPACE = re.compile(r"\s+")


FINAL_FINISH_REASONS = frozenset({"stop", "length", "error", "content_filter"})


@dataclass(slots=True)
class TrackedTask:
    delegation_id: str
    goals: tuple[str, ...]
    started_at: float

    @property
    def label(self) -> str:
        if not self.goals:
            return "Tarefa em segundo plano"
        if len(self.goals) == 1:
            return self.goals[0]
        return f"{len(self.goals)} tarefas: {self.goals[0]}"


@dataclass(slots=True)
class InterruptedTurn:
    since: float
    started_at: float
    run_id: str


@dataclass(slots=True)
class CompletionResult:
    delegation_id: str
    message_id: str
    display_kind: str
    text: str
    transcript: str
    content: str


def observe_background_tool_result(
    output: str,
) -> tuple[str, tuple[str, ...]] | None:
    """Parse a ``delegate_task`` tool result into ``(delegation_id, goals)``.

    Only detached dispatches are tracked; synchronous calls already return their
    result inside the current turn.
    """
    if not output:
        return None
    try:
        payload = json.loads(output)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    if str(payload.get("status") or "") != "dispatched":
        return None
    delegation_id = str(payload.get("delegation_id") or "").strip()
    if not delegation_id:
        return None
    raw_goals = payload.get("goals")
    goals = (
        tuple(str(goal).strip() for goal in raw_goals if str(goal).strip())
        if isinstance(raw_goals, list)
        else ()
    )
    return delegation_id, goals


def delegation_id_from_delivery(content: str) -> str | None:
    match = _DELEGATION_ID.search(content or "")
    return match.group(1) if match else None


def _clean_text(text: str) -> str:
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("", text)
    text = _PATH.sub("", text)
    text = _MARKDOWN.sub("", text)
    return _WHITESPACE.sub(" ", text).strip()


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:")
    return f"{cut}..."


def _task_sections(content: str) -> list[tuple[str, str, str]]:
    """Extract ``(goal, status, summary)`` from a delivery row.

    Hermes renders each completed task as a ``--- ... TASK i/N: goal (...) ---``
    header followed by the subagent's natural-language summary.
    """
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in (content or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("---"):
            header = stripped.strip("-").strip()
            match = _TASK_HEADER.search(header)
            status_match = _STATUS.search(header)
            if current is not None:
                sections.append(current)
            current = {
                "goal": _clean_text(match.group("goal")) if match else "",
                "status": (
                    match.group("status")
                    if match
                    else (status_match.group(1) if status_match else "")
                ),
                "lines": [],
            }
            continue
        if current is None:
            continue
        if stripped.startswith(("Full live transcript", "[INTERNAL NOTIFICATION")):
            continue
        current["lines"].append(line)
    if current is not None:
        sections.append(current)

    result: list[tuple[str, str, str]] = []
    for section in sections:
        result.append((section["goal"], section["status"], "\n".join(section["lines"]).strip()))
    return result


def _coerce_json(raw: str) -> Any:
    if not raw or raw[0] not in "[{":
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        try:
            return json.JSONDecoder().raw_decode(raw)[0]
        except json.JSONDecodeError:
            return None


def _humanize_json(value: Any) -> str:
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            spoken = _humanize_json(item)
            if spoken:
                parts.append(f"{key}: {spoken}")
        return "; ".join(parts)
    if isinstance(value, list):
        return ", ".join(part for part in (_humanize_json(item) for item in value) if part)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "sim" if value else "não"
    return str(value)


def _summary_text(raw: str) -> str:
    parsed = _coerce_json(raw)
    if parsed is not None:
        humanized = _clean_text(_humanize_json(parsed))
        if humanized:
            return humanized
    return _clean_text(raw)


def spoken_summary(content: str, display_kind: str, goals: tuple[str, ...] = ()) -> str:
    """Build a short, TTS-friendly announcement from a delivery row."""
    if display_kind == "process_complete":
        clean = _clean_text(content or "")
        return _truncate("Um processo em segundo plano terminou. " + clean, MAX_SPOKEN_CHARS)

    sections = _task_sections(content)
    usable = [section for section in sections if section[0] or section[2]]
    if not usable:
        clean = _clean_text(content or "")
        if not clean:
            return "Uma tarefa em segundo plano terminou."
        return _truncate(f"Uma tarefa em segundo plano terminou. {clean}", MAX_SPOKEN_CHARS)

    parts: list[str] = []
    for index, (goal, status, raw_summary) in enumerate(usable):
        task_goal = goal or (goals[index] if index < len(goals) else "Tarefa em segundo plano")
        task_goal = task_goal.strip().rstrip(".:;,")
        failed = status.lower() in {
            "failed",
            "error",
            "cancelled",
            "interrupted",
            "timeout",
            "stalled",
        }
        if failed:
            detail = _summary_text(raw_summary) or "não foi concluída"
            parts.append(f"{task_goal}: falhou. {_truncate(detail, MAX_SUMMARY_CHARS)}")
            continue
        detail = (
            _truncate(_summary_text(raw_summary), MAX_SUMMARY_CHARS) if raw_summary else "concluída"
        )
        parts.append(f"{task_goal}: {detail}")

    if len(parts) == 1:
        spoken = f"Terminou a tarefa em segundo plano. {parts[0]}"
    else:
        spoken = f"Terminaram {len(parts)} tarefas em segundo plano. " + " ".join(parts)
    return _truncate(spoken, MAX_SPOKEN_CHARS)


def display_summary(content: str, display_kind: str, goals: tuple[str, ...] = ()) -> str:
    """Build the full result shown in the UI, preserving links and formatting."""
    if not content or not content.strip():
        return ""
    if display_kind == "process_complete":
        return content.strip()

    sections = _task_sections(content)
    usable = [section for section in sections if section[0] or section[2]]
    if not usable:
        return content.strip()

    parts: list[str] = []
    for index, (goal, status, raw_summary) in enumerate(usable):
        task_goal = goal or (goals[index] if index < len(goals) else "Tarefa em segundo plano")
        task_goal = task_goal.strip().rstrip(".:;,")
        failed = status.lower() in {
            "failed",
            "error",
            "cancelled",
            "interrupted",
            "timeout",
            "stalled",
        }
        detail = raw_summary.strip()
        if not detail:
            detail = "não foi concluída" if failed else "concluída"
        heading = f"• {task_goal}" + (" (falhou)" if failed else "")
        parts.append(f"{heading}\n{detail}")
    return "\n\n".join(parts)


def _message_order(message: dict[str, Any]) -> tuple[float, float]:
    timestamp = message.get("timestamp")
    raw_id = message.get("id")
    try:
        ordered_at = float(timestamp) if isinstance(timestamp, (int, float)) else 0.0
    except (TypeError, ValueError):
        ordered_at = 0.0
    try:
        ordered_id = float(raw_id) if isinstance(raw_id, (int, float)) else float(str(raw_id))
    except (TypeError, ValueError):
        ordered_id = 0.0
    return ordered_at, ordered_id


def spoken_turn_summary(content: str) -> str:
    """Speak the final assistant message of a turn whose live stream was lost."""
    clean = _clean_text(content or "")
    if not clean:
        return "A tarefa em segundo plano terminou."
    return _truncate(clean, MAX_SPOKEN_CHARS)


class BackgroundCompletionWatcher:
    """Polls the Hermes session transcript for detached task completions.

    Hermes deliberately does not run a model wake turn for stateless API
    sessions: when a background ``delegate_task`` unit finishes it appends a
    delivery row to the session transcript for the client to consume. Maya is
    that client, so it tracks detached dispatches and polls for their rows.
    """

    def __init__(
        self,
        settings: HermesSettings,
        *,
        session_id: str,
        emit: Callable[[str, Any], None],
        on_tasks_changed: Callable[[], None] | None = None,
        fetch: MessagesFetcher | None = None,
        poll_seconds: float | None = None,
        max_wait_seconds: float | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._settings = settings
        self._session_id = session_id
        self._emit = emit
        self._on_tasks_changed = on_tasks_changed
        self._fetch = fetch
        self._poll_seconds = (
            settings.background_poll_seconds if poll_seconds is None else poll_seconds
        )
        self._max_wait = (
            max_wait_seconds
            if max_wait_seconds is not None
            else settings.background_max_wait_seconds
        )
        self._clock = clock
        self._tasks: dict[str, TrackedTask] = {}
        self._turns: dict[str, InterruptedTurn] = {}
        self._seen: collections.OrderedDict[str, None] = collections.OrderedDict()
        self._loop_task: asyncio.Task[None] | None = None
        self._closed = False

    @property
    def active(self) -> int:
        return len(self._tasks)

    @property
    def _has_work(self) -> bool:
        return bool(self._tasks or self._turns)

    def background_items(self) -> list[dict[str, Any]]:
        items = [
            {
                "run_id": task.delegation_id,
                "text": task.label,
                "started_at": task.started_at,
                "background": True,
            }
            for task in self._tasks.values()
        ]
        items.extend(
            {
                "run_id": turn.run_id or key,
                "text": "Turno em background",
                "started_at": turn.started_at,
                "background": True,
            }
            for key, turn in self._turns.items()
        )
        return items

    def observe_tool_result(self, tool: str, output: str) -> None:
        if self._closed:
            return
        parsed = observe_background_tool_result(output)
        if parsed is None:
            return
        delegation_id, goals = parsed
        if delegation_id in self._tasks:
            return
        self._tasks[delegation_id] = TrackedTask(
            delegation_id=delegation_id,
            goals=goals,
            started_at=self._clock(),
        )
        logger.info(
            "tracking delegated background task %s (%d goals)",
            delegation_id,
            len(goals),
        )
        self._notify_tasks()
        self._ensure_loop()

    def watch_interrupted_turn(self, since: float, *, run_id: str = "") -> None:
        """Follow a turn whose live SSE stream was lost until its final row lands.

        Hermes keeps an interrupted turn running server-side. The eventual
        assistant message is in the transcript with ``finish_reason='stop'``;
        Maya speaks it instead of losing it with the dead stream.
        """
        if self._closed:
            return
        key = f"turn-{since:.3f}"
        if key in self._turns:
            return
        now = self._clock()
        self._turns[key] = InterruptedTurn(
            since=max(0.0, since),
            started_at=now,
            run_id=run_id,
        )
        self._notify_tasks()
        self._ensure_loop()

    def cancel_interrupted_turns(self) -> None:
        """A new foreground turn supersedes recovery of earlier ones."""
        if self._turns:
            self._turns.clear()
            self._notify_tasks()

    async def aclose(self) -> None:
        self._closed = True
        task = self._loop_task
        self._loop_task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        self._turns.clear()
        self._notify_tasks()

    def _ensure_loop(self) -> None:
        if self._closed or self._loop_task is not None or not self._has_work:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.debug("no running loop to start background watcher")
            return
        self._loop_task = loop.create_task(
            self._run(),
            name="maya-hermes-background-watch",
        )
        self._loop_task.add_done_callback(self._loop_done)

    def _loop_done(self, task: asyncio.Task[None]) -> None:
        if self._loop_task is task:
            self._loop_task = None
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.warning("background completion watcher failed", exc_info=error)

    async def _run(self) -> None:
        first = True
        while not self._closed and self._has_work:
            if not first and self._poll_seconds > 0:
                await asyncio.sleep(self._poll_seconds)
            first = False
            if self._closed or not self._has_work:
                break
            try:
                messages = await self._fetch_messages()
            except (aiohttp.ClientError, TimeoutError, ValueError):
                logger.debug("background completion poll failed", exc_info=True)
                messages = []
            self._accept(messages)
            self._expire()
            if not self._has_work:
                break
        self._notify_tasks()

    async def reconcile(self) -> None:
        if self._closed:
            return
        try:
            messages = await self._fetch_messages()
        except (aiohttp.ClientError, TimeoutError, ValueError):
            logger.debug("background reconciliation fetch failed", exc_info=True)
            return
        if self._closed:
            return
        self._discover(messages)
        if self._has_work:
            self._ensure_loop()

    def _discover(self, messages: list[dict[str, Any]]) -> None:
        messages = sorted(messages, key=_message_order)
        completed: set[str] = set()
        for message in messages:
            if not isinstance(message, dict):
                continue
            if str(message.get("display_kind") or "") not in COMPLETION_DISPLAY_KINDS:
                continue
            content = message.get("content")
            if not isinstance(content, str):
                continue
            delegation_id = delegation_id_from_delivery(content)
            if delegation_id:
                completed.add(delegation_id)

        results: dict[str, str] = {}
        for message in messages:
            if not isinstance(message, dict) or message.get("role") != "tool":
                continue
            call_id = str(message.get("tool_call_id") or "")
            content = message.get("content")
            if call_id and isinstance(content, str):
                results[call_id] = content

        now = self._clock()
        changed = False
        for message in messages:
            if not isinstance(message, dict) or message.get("role") != "assistant":
                continue
            calls = message.get("tool_calls")
            if not isinstance(calls, list):
                continue
            for call in calls:
                if not isinstance(call, dict):
                    continue
                call_id = str(call.get("id") or call.get("call_id") or "")
                if not call_id:
                    continue
                parsed = observe_background_tool_result(results.get(call_id, ""))
                if parsed is None:
                    continue
                delegation_id, goals = parsed
                if delegation_id in completed or delegation_id in self._tasks:
                    continue
                started_at = _message_order(message)[0] or now
                if now - started_at > self._max_wait:
                    continue
                self._tasks[delegation_id] = TrackedTask(
                    delegation_id=delegation_id,
                    goals=goals,
                    started_at=started_at,
                )
                logger.info(
                    "reconciled delegated background task %s (%d goals)",
                    delegation_id,
                    len(goals),
                )
                changed = True
        if changed:
            self._notify_tasks()
            self._ensure_loop()

    def _accept(self, messages: list[dict[str, Any]]) -> None:
        messages = sorted(messages, key=_message_order)
        self._discover(messages)
        results: list[CompletionResult] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            display_kind = str(message.get("display_kind") or "")
            if display_kind not in COMPLETION_DISPLAY_KINDS:
                continue
            message_id = str(message.get("id") or "").strip()
            if not message_id or message_id in self._seen:
                continue
            content = message.get("content")
            if not isinstance(content, str) or not content.strip():
                continue
            self._remember(message_id)
            delegation_id = delegation_id_from_delivery(content)
            task = self._tasks.get(delegation_id) if delegation_id else None
            if task is None:
                continue
            self._tasks.pop(task.delegation_id, None)
            results.append(
                CompletionResult(
                    delegation_id=task.delegation_id,
                    message_id=message_id,
                    display_kind=display_kind,
                    text=spoken_summary(content, display_kind, task.goals),
                    transcript=display_summary(content, display_kind, task.goals),
                    content=content,
                )
            )

        if self._turns:
            min_since = min(turn.since for turn in self._turns.values())
            for message in messages:
                if not isinstance(message, dict) or message.get("role") != "assistant":
                    continue
                if str(message.get("finish_reason") or "") not in FINAL_FINISH_REASONS:
                    continue
                message_id = str(message.get("id") or "").strip()
                if not message_id or message_id in self._seen:
                    continue
                content = message.get("content")
                if not isinstance(content, str) or not content.strip():
                    continue
                timestamp = message.get("timestamp")
                if not isinstance(timestamp, (int, float)):
                    continue
                if timestamp < min_since:
                    self._remember(message_id)
                    continue
                match_key = next(
                    (
                        key
                        for key, turn in sorted(self._turns.items(), key=lambda item: item[1].since)
                        if turn.since <= timestamp
                    ),
                    None,
                )
                if match_key is None:
                    continue
                self._turns.pop(match_key, None)
                self._remember(message_id)
                results.append(
                    CompletionResult(
                        delegation_id="",
                        message_id=message_id,
                        display_kind="turn_complete",
                        text=spoken_turn_summary(content),
                        transcript=content.strip(),
                        content=content,
                    )
                )

        if not results:
            return
        self._notify_tasks()
        self._emit(
            "background_result",
            {
                "id": f"background-{results[0].message_id}",
                "count": len(results),
                "text": " ".join(result.text for result in results),
                "transcript": "\n\n".join(
                    result.transcript for result in results if result.transcript
                )
                or " ".join(result.text for result in results),
                "results": [
                    {
                        "delegation_id": result.delegation_id,
                        "message_id": result.message_id,
                        "display_kind": result.display_kind,
                        "text": result.text,
                        "transcript": result.transcript,
                        "content": result.content,
                    }
                    for result in results
                ],
            },
        )

    def _remember(self, message_id: str) -> None:
        self._seen[message_id] = None
        while len(self._seen) > MAX_SEEN_MESSAGES:
            self._seen.popitem(last=False)

    def _expire(self) -> None:
        now = self._clock()
        expired = [
            delegation_id
            for delegation_id, task in self._tasks.items()
            if now - task.started_at > self._max_wait
        ]
        for delegation_id in expired:
            logger.warning(
                "background delegation %s produced no delivery row within %.0fs",
                delegation_id,
                self._max_wait,
            )
            self._tasks.pop(delegation_id, None)
        if expired:
            self._notify_tasks()

        stale_turns = [
            key for key, turn in self._turns.items() if now - turn.started_at > self._max_wait
        ]
        for key in stale_turns:
            logger.warning(
                "interrupted turn produced no final assistant row within %.0fs",
                self._max_wait,
            )
            self._turns.pop(key, None)
        if stale_turns:
            self._notify_tasks()

    def _notify_tasks(self) -> None:
        if self._on_tasks_changed is not None:
            self._on_tasks_changed()

    async def _fetch_messages(self) -> list[dict[str, Any]]:
        if self._fetch is not None:
            return await self._fetch()
        base = self._settings.base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        url = f"{base}/api/sessions/{quote(self._session_id, safe='')}/messages"
        timeout = aiohttp.ClientTimeout(total=5.0)
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(
                url,
                headers={"Authorization": f"Bearer {self._settings.api_key}"},
                params={"limit": str(DEFAULT_MESSAGE_LIMIT), "order": "latest"},
            ) as response,
        ):
            if response.status != 200:
                return []
            payload = await response.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            return []
        return [message for message in data if isinstance(message, dict)]
