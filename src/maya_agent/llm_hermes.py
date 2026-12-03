from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Any

import aiohttp
from livekit.agents import APIConnectionError, APIConnectOptions, APIStatusError, llm
from livekit.agents.llm.chat_context import Instructions
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

from .background_watcher import BackgroundCompletionWatcher
from .config import HermesSettings

logger = logging.getLogger("maya.hermes")

PROGRESS_THROTTLE_SECONDS = 10.0
CLARIFY_POLL_SECONDS = 0.5
CLARIFY_TIMEOUT_SECONDS = 120.0


@dataclass(frozen=True, slots=True)
class HermesRequest:
    url: str
    headers: dict[str, str]
    payload: dict[str, Any]


StreamTransport = Callable[
    [HermesRequest, float],
    AbstractAsyncContextManager[AsyncIterable[bytes]],
]


@asynccontextmanager
async def aiohttp_stream(
    request: HermesRequest,
    timeout: float,
) -> AsyncIterator[AsyncIterable[bytes]]:
    # A turn may legitimately run for minutes while Hermes executes tools. The
    # per-event idle timeout in ``_consume`` is the liveness guard; a total
    # request timeout would cut a healthy long stream (keepalives included).
    timeout_config = aiohttp.ClientTimeout(
        total=None,
        connect=10.0,
        sock_read=timeout,
    )
    try:
        async with aiohttp.ClientSession(timeout=timeout_config) as session, session.post(
            request.url,
            json=request.payload,
            headers=request.headers,
        ) as response:
            if response.status != 200:
                body = await response.text()
                raise APIStatusError(
                    f"Hermes API error {response.status}: {body[:500]}",
                    status_code=response.status,
                    body=body,
                    retryable=response.status in {408, 409, 425, 429, 500, 502, 503, 504},
                )
            yield response.content
    except (APIStatusError, APIConnectionError):
        raise
    except TimeoutError as exc:
        raise APIConnectionError(f"Hermes request timed out: {exc}", retryable=False) from exc
    except (aiohttp.ClientError, ConnectionError) as exc:
        raise APIConnectionError(f"Hermes connection failed: {exc}") from exc


async def iter_sse_lines(chunks: AsyncIterable[bytes]) -> AsyncIterator[bytes]:
    buffer = b""
    async for chunk in chunks:
        buffer += chunk
        while (newline := buffer.find(b"\n")) != -1:
            line, buffer = buffer[: newline + 1], buffer[newline + 1 :]
            yield line
    if buffer:
        yield buffer


def build_hermes_messages(
    chat_ctx: llm.ChatContext,
    voice_instruction: str,
) -> list[dict[str, str]]:
    system_parts: list[str] = []
    instruction_parts: list[str] = []
    last_user_text: str | None = None

    for item in chat_ctx.items:
        if isinstance(item, llm.ChatMessage):
            text = item.raw_text_content
            if not text:
                continue
            if item.role in ("system", "developer"):
                system_parts.append(text)
            elif item.role == "user":
                last_user_text = text
        elif isinstance(item, Instructions):
            rendered = item.render()
            if rendered:
                instruction_parts.append(rendered)

    if not system_parts and voice_instruction:
        system_parts.append(voice_instruction)

    if last_user_text is None:
        last_user_text = "\n".join(instruction_parts) or "Inicie a conversa."
    elif instruction_parts:
        system_parts.extend(instruction_parts)

    messages = [{"role": "system", "content": part} for part in system_parts]
    messages.append({"role": "user", "content": last_user_text})
    return messages


class HermesLLM(llm.LLM):
    def __init__(
        self,
        settings: HermesSettings,
        *,
        session_id: str,
        voice_instruction: str,
        stream: StreamTransport | None = None,
        session_key: str | None = None,
    ) -> None:
        super().__init__()
        self._settings = settings
        self._session_id = session_id
        self._session_key = session_key or settings.session_key
        self._voice_instruction = voice_instruction
        self._stream = stream or aiohttp_stream
        self._background_tasks: dict[asyncio.Task[None], dict[str, Any]] = {}
        self._active_stream: Any = None
        self._max_background_turns = settings.max_background_turns
        self._clarify_task: asyncio.Task[None] | None = None
        self._tool_output_tasks: set[asyncio.Task[None]] = set()
        self._background_watcher: BackgroundCompletionWatcher | None = (
            BackgroundCompletionWatcher(
                settings,
                session_id=session_id,
                emit=self.emit,
                on_tasks_changed=self._emit_background,
            )
            if settings.background_watch_enabled
            else None
        )

    async def aclose(self) -> None:
        if self._clarify_task is not None and not self._clarify_task.done():
            self._clarify_task.cancel()
        self._clarify_task = None
        for task in tuple(self._tool_output_tasks):
            task.cancel()
        self._tool_output_tasks.clear()
        for task in tuple(self._background_tasks):
            task.cancel()
        self._background_tasks.clear()
        if self._background_watcher is not None:
            await self._background_watcher.aclose()
        self.emit("background", {"active": 0, "items": []})
        await super().aclose()

    @property
    def active_background_turns(self) -> int:
        return len(self._background_tasks)

    def track_background(self, task: asyncio.Task[None]) -> None:
        removed_background = False
        while len(self._background_tasks) >= self._max_background_turns:
            oldest = next(iter(self._background_tasks))
            logger.warning(
                "cancelling oldest Hermes background turn; limit=%d",
                self._max_background_turns,
            )
            info = self._background_tasks.pop(oldest, None)
            removed_background = removed_background or bool(info and info.get("background"))
            oldest.cancel()

        self._background_tasks[task] = {}
        logger.debug(
            "tracking Hermes background turn (%d active)",
            len(self._background_tasks),
        )
        if removed_background:
            self._emit_background()

        def _done(done: asyncio.Task[None]) -> None:
            info = self._background_tasks.pop(done, None)
            if info and info.get("background"):
                self._emit_background()
            if done.cancelled():
                return
            error = done.exception()
            if error is not None:
                logger.warning("Hermes background turn failed", exc_info=error)

        task.add_done_callback(_done)

    def mark_background(self, task: asyncio.Task[None], info: dict[str, Any]) -> None:
        if task not in self._background_tasks:
            return
        self._background_tasks[task] = {**info, "background": True}
        self._emit_background()

    def _emit_background(self) -> None:
        items = [
            info
            for info in self._background_tasks.values()
            if info.get("background")
        ]
        watcher = getattr(self, "_background_watcher", None)
        if watcher is not None:
            items = [*items, *watcher.background_items()]
        merged: dict[Any, dict[str, Any]] = {}
        for item in items:
            merged.setdefault(item.get("run_id") or id(item), item)
        items = list(merged.values())
        self.emit("background", {"active": len(items), "items": items})

    def observe_tool_output(self, tool: str, output: str) -> None:
        watcher = self._background_watcher
        if watcher is not None:
            watcher.observe_tool_result(tool, output)

    def watch_interrupted_turn(self, since: float, *, run_id: str = "") -> None:
        watcher = self._background_watcher
        if watcher is not None:
            watcher.watch_interrupted_turn(since, run_id=run_id)

    def cancel_interrupted_turn_watch(self) -> None:
        watcher = self._background_watcher
        if watcher is not None:
            watcher.cancel_interrupted_turns()

    @property
    def active_run_id(self) -> str | None:
        stream = self._active_stream
        return stream.run_id if stream is not None else None

    def cancel_active_run(self) -> Awaitable[bool] | None:
        """Mark the current turn as cancelled and return the stop request, if any."""
        stream = self._active_stream
        if stream is None:
            return None
        run_id = stream.request_stop()
        if not run_id:
            return None
        return self._stop_run(run_id)

    async def _stop_run(self, run_id: str) -> bool:
        url = f"{self._settings.base_url.rstrip('/')}/runs/{run_id}/stop"
        timeout = aiohttp.ClientTimeout(total=5.0)
        try:
            async with (
                aiohttp.ClientSession(timeout=timeout) as session,
                session.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {self._settings.api_key}",
                        "X-Hermes-Session-Id": self._session_id,
                        "X-Hermes-Session-Key": self._session_key,
                    },
                ) as response,
            ):
                if response.status >= 400:
                    logger.warning(
                        "Hermes stop failed for run %s: HTTP %s",
                        run_id,
                        response.status,
                    )
                    return False
                return True
        except (aiohttp.ClientError, TimeoutError) as exc:
            logger.warning("Hermes stop failed for run %s: %s", run_id, exc)
            return False

    @property
    def model(self) -> str:
        return self._settings.model

    @property
    def provider(self) -> str:
        return "hermes"

    @property
    def session_id(self) -> str:
        return self._session_id

    def _start_clarify_poll(self, run_id: str) -> None:
        self._cancel_clarify_poll()
        self._clarify_task = asyncio.create_task(
            self._poll_clarify(run_id),
            name="maya-hermes-clarify",
        )

    def _cancel_clarify_poll(self, *, notify: bool = False) -> None:
        task = self._clarify_task
        if task is not None and not task.done():
            task.cancel()
            if notify:
                self.emit("clarify_done", {"request_id": None})
        self._clarify_task = None

    async def _fetch_pending_controls(self, run_id: str) -> list[dict[str, Any]]:
        url = f"{self._settings.base_url}/runs/{run_id}"
        timeout = aiohttp.ClientTimeout(total=3.0)
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(
                url,
                headers={
                    "Authorization": f"Bearer {self._settings.api_key}",
                    "X-Hermes-Session-Id": self._session_id,
                    "X-Hermes-Session-Key": self._session_key,
                },
            ) as response,
        ):
            if response.status != 200:
                return []
            payload = await response.json()
        controls = payload.get("pending_controls") if isinstance(payload, dict) else None
        return controls if isinstance(controls, list) else []

    async def _poll_clarify(self, run_id: str) -> None:
        if not run_id or run_id == "hermes":
            return
        deadline = time.monotonic() + CLARIFY_TIMEOUT_SECONDS
        emitted: set[str] = set()
        while time.monotonic() < deadline:
            try:
                controls = await self._fetch_pending_controls(run_id)
            except (aiohttp.ClientError, TimeoutError, ValueError):
                controls = []
            prompts = [
                control
                for control in controls
                if isinstance(control, dict) and control.get("kind") == "clarify"
            ]
            current = {
                str(prompt.get("prompt_id") or "")
                for prompt in prompts
                if prompt.get("prompt_id")
            }
            for prompt in prompts:
                prompt_id = str(prompt.get("prompt_id") or "")
                if prompt_id and prompt_id not in emitted:
                    emitted.add(prompt_id)
                    self.emit("clarify", {**prompt, "run_id": run_id})
            for request_id in emitted - current:
                emitted.discard(request_id)
                self.emit("clarify_done", {"request_id": request_id})
            await asyncio.sleep(CLARIFY_POLL_SECONDS)

    def _start_tool_output_fetch(self, tool_call_id: str, tool: str) -> None:
        if not tool_call_id or tool == "clarify":
            return
        task = asyncio.create_task(
            self._fetch_tool_output(tool_call_id, tool),
            name="maya-hermes-tool-output",
        )
        self._tool_output_tasks.add(task)
        task.add_done_callback(self._tool_output_tasks.discard)

    def _tool_output_from_message(
        self,
        item: dict[str, Any],
        tool_call_id: str,
        tool: str,
    ) -> dict[str, Any] | None:
        if str(item.get("tool_call_id") or "") != tool_call_id:
            return None
        content = item.get("content")
        text = (
            content
            if isinstance(content, str)
            else json.dumps(content, ensure_ascii=False, default=str)
        ).strip()
        if not text:
            return None
        output = text
        error = False
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            raw_output = parsed.get("output")
            if isinstance(raw_output, str):
                output = raw_output
            elif raw_output is not None:
                output = json.dumps(raw_output, ensure_ascii=False, default=str)
            exit_code = parsed.get("exit_code")
            error = bool(parsed.get("error")) or (
                isinstance(exit_code, int) and exit_code != 0
            )
        return {
            "toolCallId": tool_call_id,
            "tool": tool,
            "output": output[:4000],
            "error": error,
        }

    async def _fetch_tool_output(self, tool_call_id: str, tool: str) -> None:
        base = self._settings.base_url.rstrip("/")
        api_base = base[:-3] if base.endswith("/v1") else base
        url = f"{api_base}/api/sessions/{self._session_id}/messages"
        timeout = aiohttp.ClientTimeout(total=5.0)
        for _ in range(3):
            try:
                async with (
                    aiohttp.ClientSession(timeout=timeout) as session,
                    session.get(
                        url,
                        headers={"Authorization": f"Bearer {self._settings.api_key}"},
                        params={"limit": "30"},
                    ) as response,
                ):
                    if response.status == 200:
                        payload = await response.json()
                        data = payload.get("data") if isinstance(payload, dict) else None
                        if isinstance(data, list):
                            for item in data:
                                if not isinstance(item, dict):
                                    continue
                                result = self._tool_output_from_message(
                                    item, tool_call_id, tool
                                )
                                if result is not None:
                                    self.emit("tool_result", result)
                                    raw_content = item.get("content")
                                    self.observe_tool_output(
                                        tool,
                                        raw_content
                                        if isinstance(raw_content, str)
                                        else result.get("output", ""),
                                    )
                                    return
            except (aiohttp.ClientError, TimeoutError, ValueError):
                logger.debug("tool output fetch failed for %s", tool_call_id, exc_info=True)
            await asyncio.sleep(0.3)

    def build_request(self, chat_ctx: llm.ChatContext) -> HermesRequest:
        messages = build_hermes_messages(chat_ctx, self._voice_instruction)
        return HermesRequest(
            url=f"{self._settings.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self._settings.api_key}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "X-Hermes-Session-Id": self._session_id,
                "X-Hermes-Session-Key": self._session_key,
            },
            payload={
                "model": self._settings.model,
                "messages": messages,
                "stream": True,
            },
        )

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        **kwargs: Any,
    ) -> llm.LLMStream:
        max_retries = min(conn_options.max_retry, self._settings.max_retries)
        if max_retries != conn_options.max_retry:
            conn_options = APIConnectOptions(
                max_retry=max_retries,
                retry_interval=conn_options.retry_interval,
                timeout=conn_options.timeout,
                liveness_timeout=conn_options.liveness_timeout,
            )
        stream = HermesLLMStream(
            self,
            chat_ctx=chat_ctx,
            tools=tools or [],
            conn_options=conn_options,
        )
        self._active_stream = stream
        return stream


class HermesLLMStream(llm.LLMStream):
    def __init__(
        self,
        llm_instance: HermesLLM,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        conn_options: APIConnectOptions,
    ) -> None:
        super().__init__(llm_instance, chat_ctx=chat_ctx, tools=tools, conn_options=conn_options)
        self._hermes = llm_instance
        self._chunk_id = "hermes"
        self._final_usage: llm.CompletionUsage | None = None
        self._last_progress_at = 0.0
        self._content_started = False
        self._cancelled = False
        self._stop_requested = False
        self._running_tools: set[str] = set()
        self._tool_started: dict[str, float] = {}
        self._tool_labels: dict[str, str] = {}
        self._tool_emoji: dict[str, str] = {}
        self._turn_started_at = time.time()
        self._last_activity_at = self._turn_started_at
        self._finish_reason: str | None = None
        self._saw_server_event = False
        self._idle_timeout = llm_instance._settings.stream_idle_timeout_seconds

    @property
    def run_id(self) -> str | None:
        return self._chunk_id if self._chunk_id not in {"", "hermes"} else None

    def request_stop(self) -> str | None:
        self._stop_requested = True
        return self.run_id

    async def _run(self) -> None:
        self._hermes.cancel_interrupted_turn_watch()
        request = self._hermes.build_request(self._chat_ctx)
        task = asyncio.create_task(
            self._run_stream(request),
            name="maya-hermes-llm-stream",
        )
        self._hermes.track_background(task)
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            self._cancelled = True
            self._hermes._cancel_clarify_poll()
            if self._stop_requested:
                logger.info("Maya turn stopped at the user's request")
            else:
                self._hermes.mark_background(
                    task,
                    {
                        "run_id": self._chunk_id,
                        "started_at": self._turn_started_at,
                        "text": self._last_user_text(),
                    },
                )
                self._recover_lost_turn()
                logger.info("Maya turn interrupted; Hermes continues in the background")
            self._hermes.emit("cancelled", {"stopped": self._stop_requested})
            raise
        except APIConnectionError:
            if self._finish_reason is None:
                self._recover_lost_turn()
            raise
        finally:
            if self._hermes._active_stream is self:
                self._hermes._active_stream = None

    def _recover_lost_turn(self) -> None:
        if not self._saw_server_event or self._finish_reason is not None:
            return
        since = max(0.0, self._last_activity_at - 5.0)
        self._hermes.watch_interrupted_turn(since, run_id=self._chunk_id)

    def _last_user_text(self) -> str | None:
        for item in reversed(self._chat_ctx.items):
            if isinstance(item, llm.ChatMessage) and item.role == "user":
                text = item.raw_text_content
                if text and text.strip():
                    return text.strip()
        return None

    async def _run_stream(self, request: HermesRequest) -> None:
        async with self._hermes._stream(
            request,
            self._hermes._settings.timeout_seconds,
        ) as lines:
            await self._consume(iter_sse_lines(lines))
        self._hermes._cancel_clarify_poll(notify=True)
        if not self._cancelled:
            self._hermes.emit("content_done", {"id": self._chunk_id})
        if self._final_usage is not None:
            self._send(llm.ChatChunk(id=self._chunk_id, usage=self._final_usage))

    async def _consume(self, lines: AsyncIterable[bytes]) -> None:
        event = "message"
        data_lines: list[str] = []
        iterator = lines.__aiter__()
        while True:
            try:
                async with asyncio.timeout(self._idle_timeout):
                    raw_line = await anext(iterator)
            except StopAsyncIteration:
                break
            except TimeoutError as exc:
                raise APIConnectionError(
                    f"Hermes stream idle for {self._idle_timeout:.0f}s",
                    retryable=not self._event_ch.output_sent,
                ) from exc

            self._last_activity_at = time.time()
            line = raw_line.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif line == "":
                if data_lines:
                    self._dispatch(event, "\n".join(data_lines))
                event = "message"
                data_lines = []
        if data_lines:
            self._dispatch(event, "\n".join(data_lines))

    def _dispatch(self, event: str, data: str) -> None:
        if data == "[DONE]":
            return
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            logger.debug("ignoring non-JSON Hermes SSE event: %s", data[:200])
            return
        if not isinstance(payload, dict):
            return
        self._saw_server_event = True

        if event == "hermes.tool.progress":
            self._on_tool_progress(payload)
        elif event == "approval.request":
            self._on_approval(payload)
        elif event == "hermes.status":
            logger.debug("Hermes status: %s", payload.get("text") or payload.get("kind"))
        else:
            self._on_chunk(payload)

    def _on_chunk(self, payload: dict[str, Any]) -> None:
        chunk_id = payload.get("id")
        if isinstance(chunk_id, str) and chunk_id:
            self._chunk_id = chunk_id

        choices = payload.get("choices")
        if isinstance(choices, list) and choices:
            choice = choices[0] if isinstance(choices[0], dict) else {}
            finish_reason = choice.get("finish_reason")
            if isinstance(finish_reason, str) and finish_reason:
                self._finish_reason = finish_reason
            delta = choice.get("delta")
            if isinstance(delta, dict):
                content = delta.get("content")
                if isinstance(content, str) and content:
                    if not self._content_started:
                        content = content.lstrip()
                        if not content:
                            return
                        self._content_started = True
                        if not self._cancelled:
                            self._hermes.emit("content_started", {})
                    if not self._cancelled:
                        self._hermes.emit(
                            "content",
                            {"id": self._chunk_id, "text": content},
                        )
                    self._send(
                        llm.ChatChunk(
                            id=self._chunk_id,
                            delta=llm.ChoiceDelta(role="assistant", content=content),
                        )
                    )

        usage = payload.get("usage")
        if isinstance(usage, dict):
            self._final_usage = llm.CompletionUsage(
                completion_tokens=int(usage.get("completion_tokens") or 0),
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                total_tokens=int(usage.get("total_tokens") or 0),
            )

    def _on_tool_progress(self, payload: dict[str, Any]) -> None:
        status = payload.get("status")
        tool_id = str(payload.get("toolCallId") or payload.get("tool") or "tool")
        if status == "completed":
            if payload.get("tool") == "clarify":
                self._hermes._cancel_clarify_poll(notify=True)
            started_at = self._tool_started.pop(tool_id, None)
            label = self._tool_labels.pop(tool_id, payload.get("label"))
            emoji = self._tool_emoji.pop(tool_id, payload.get("emoji"))
            self._running_tools.discard(tool_id)
            if started_at is not None:
                self._hermes.emit(
                    "tool_completed",
                    {
                        **payload,
                        "toolCallId": tool_id,
                        "label": label,
                        "emoji": emoji,
                        "timestamp": time.time(),
                        "duration_ms": round((time.monotonic() - started_at) * 1000),
                    },
                )
                tool_name = payload.get("tool")
                self._hermes._start_tool_output_fetch(
                    tool_id,
                    tool_name if isinstance(tool_name, str) else "",
                )
            if not self._running_tools:
                self._hermes.emit("progress_done", {})
            return
        if status != "running":
            return
        is_new = tool_id not in self._tool_started
        self._running_tools.add(tool_id)
        self._tool_started.setdefault(tool_id, time.monotonic())
        label = payload.get("label")
        if isinstance(label, str) and label:
            self._tool_labels[tool_id] = label
        emoji = payload.get("emoji")
        if isinstance(emoji, str) and emoji:
            self._tool_emoji[tool_id] = emoji
        if is_new and not self._cancelled:
            self._hermes.emit(
                "tool_started",
                {
                    **payload,
                    "toolCallId": tool_id,
                    "label": label,
                    "emoji": emoji,
                    "timestamp": time.time(),
                },
            )
            if payload.get("tool") == "clarify":
                self._hermes._start_clarify_poll(self._chunk_id)
        if self._cancelled or self._content_started:
            return
        now = time.monotonic()
        if now - self._last_progress_at < PROGRESS_THROTTLE_SECONDS:
            return
        self._last_progress_at = now
        payload = {**payload, "timestamp": time.time()}
        self._hermes.emit("progress", payload)

    def _on_approval(self, payload: dict[str, Any]) -> None:
        if self._cancelled:
            payload = {**payload, "silent": True}
        self._hermes.emit("approval", payload)

    def _send(self, chunk: llm.ChatChunk) -> None:
        try:
            self._event_ch.send_nowait(chunk)
        except Exception:
            logger.debug("Hermes stream consumer is gone; dropping chunk")
            return
        self._retry_on_chunk_sent = False


def build_hermes_llm(
    settings: HermesSettings,
    *,
    session_id: str,
    voice_instruction: str,
    stream: StreamTransport | None = None,
    session_key: str | None = None,
) -> llm.LLM:
    return HermesLLM(
        settings,
        session_id=session_id,
        voice_instruction=voice_instruction,
        stream=stream,
        session_key=session_key,
    )
