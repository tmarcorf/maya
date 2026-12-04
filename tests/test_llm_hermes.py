from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterable
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from livekit.agents import APIConnectionError, APIConnectOptions, llm
from livekit.agents.llm.chat_context import Instructions

from maya_agent.background_watcher import BackgroundCompletionWatcher
from maya_agent.config import HermesSettings
from maya_agent.llm_hermes import (
    HermesLLM,
    HermesRequest,
    build_hermes_messages,
    iter_sse_lines,
)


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


def test_build_hermes_messages_keeps_only_last_user_turn() -> None:
    ctx = llm.ChatContext()
    ctx.add_message(role="system", content="Formato de voz.")
    ctx.add_message(role="user", content="primeira fala")
    ctx.add_message(role="assistant", content="resposta antiga")
    ctx.add_message(role="user", content="fala atual")

    messages = build_hermes_messages(ctx, "fallback")

    assert messages == [
        {"role": "system", "content": "Formato de voz."},
        {"role": "user", "content": "fala atual"},
    ]


def test_build_request_sets_session_headers() -> None:
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")

    request = hermes.build_request(ctx)

    assert request.url == "http://127.0.0.1:8642/p/maya-voice/v1/chat/completions"
    assert request.headers["X-Hermes-Session-Id"] == "room-1"
    assert request.headers["X-Hermes-Session-Key"] == "maya-user"
    assert request.payload["stream"] is True


def test_build_request_uses_session_key_override() -> None:
    hermes = HermesLLM(
        _settings(),
        session_id="room-1",
        voice_instruction="voz",
        session_key="alice",
    )
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")

    request = hermes.build_request(ctx)

    assert request.headers["X-Hermes-Session-Key"] == "alice"


async def test_stream_timeout_has_no_total_deadline(monkeypatch) -> None:
    from maya_agent import llm_hermes

    captured: dict = {}

    class FakeTimeout:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    class FakeResponse:
        status = 200
        content = ()

        async def __aenter__(self) -> FakeResponse:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

    class FakeSession:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

        def post(self, *args: object, **kwargs: object) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(llm_hermes.aiohttp, "ClientTimeout", FakeTimeout)
    monkeypatch.setattr(llm_hermes.aiohttp, "ClientSession", FakeSession)
    request = HermesRequest(url="http://hermes", headers={}, payload={})

    async with llm_hermes.aiohttp_stream(request, 180.0) as content:
        assert content == ()

    assert captured == {"total": None, "connect": 10.0, "sock_read": 180.0}


async def test_iter_sse_lines_handles_coalesced_and_split_chunks() -> None:
    async def chunks() -> AsyncIterable[bytes]:
        yield b'data: {"a":1}\n\ndata: {"b"'
        yield b":2}\n\n"

    lines = [line async for line in iter_sse_lines(chunks())]

    assert lines == [b'data: {"a":1}\n', b"\n", b'data: {"b":2}\n', b"\n"]


async def test_stream_parses_multiple_events_in_one_chunk() -> None:
    @asynccontextmanager
    async def coalesced_stream(request: HermesRequest, timeout: float) -> AsyncIterable[bytes]:
        async def chunk_iter() -> AsyncIterable[bytes]:
            yield (
                b'data: {"id":"chatcmpl-1","choices":[{"index":0,"delta":{"content":"a"}}]}\n'
                b"\n"
                b'data: {"id":"chatcmpl-1","choices":[{"index":0,"delta":{"content":"b"}}]}\n'
                b"\n"
            )

        yield chunk_iter()

    hermes = HermesLLM(
        _settings(),
        session_id="room-1",
        voice_instruction="voz",
        stream=coalesced_stream,
    )
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")
    stream = hermes.chat(
        chat_ctx=ctx,
        tools=[],
        conn_options=APIConnectOptions(max_retry=0),
    )

    chunks = [chunk async for chunk in stream]
    content = "".join(
        chunk.delta.content
        for chunk in chunks
        if chunk.delta is not None and chunk.delta.content
    )

    assert content == "ab"


async def test_stream_forwards_content_progress_and_approval() -> None:
    requests: list[HermesRequest] = []

    @asynccontextmanager
    async def fake_stream(request: HermesRequest, timeout: float) -> AsyncIterable[bytes]:
        requests.append(request)
        lines = [
            b"event: hermes.tool.progress\n",
            b'data: {"tool":"terminal","label":"Running ls","status":"running"}\n',
            b"\n",
            b"event: approval.request\n",
            b'data: {"run_id":"run-1","request_id":"req-1","choices":["once","deny"]}\n',
            b"\n",
            b'data: {"id":"chatcmpl-1","choices":[{"index":0,'
            b'"delta":{"role":"assistant","content":"Ol\xc3\xa1"}}]}\n',
            b"\n",
            b'data: {"id":"chatcmpl-1","choices":[{"index":0,"delta":{"content":" mundo"}}]}\n',
            b"\n",
            b'data: {"id":"chatcmpl-1","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],'
            b'"usage":{"prompt_tokens":10,"completion_tokens":2,"total_tokens":12}}\n',
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]

        async def line_iter() -> AsyncIterable[bytes]:
            for line in lines:
                yield line

        yield line_iter()

    hermes = HermesLLM(
        _settings(),
        session_id="room-1",
        voice_instruction="voz",
        stream=fake_stream,
    )
    progress: list[dict] = []
    approvals: list[dict] = []
    content_events: list[dict] = []
    content_done: list[dict] = []
    hermes.on("progress", progress.append)
    hermes.on("approval", approvals.append)
    hermes.on("content", content_events.append)
    hermes.on("content_done", content_done.append)

    ctx = llm.ChatContext()
    ctx.add_message(role="system", content="Formato de voz.")
    ctx.add_message(role="user", content="primeira fala")
    ctx.add_message(role="assistant", content="resposta antiga")
    ctx.add_message(role="user", content="fala atual")

    stream = hermes.chat(
        chat_ctx=ctx,
        tools=[],
        conn_options=APIConnectOptions(max_retry=0),
    )
    chunks = [chunk async for chunk in stream]

    content = "".join(
        chunk.delta.content
        for chunk in chunks
        if chunk.delta is not None and chunk.delta.content
    )
    assert content == "Olá mundo"
    assert chunks[-1].usage is not None
    assert chunks[-1].usage.total_tokens == 12
    assert stream._retry_on_chunk_sent is False
    assert progress and progress[0]["tool"] == "terminal"
    assert approvals == [{"run_id": "run-1", "request_id": "req-1", "choices": ["once", "deny"]}]
    assert "".join(event["text"] for event in content_events) == "Olá mundo"
    assert content_done
    assert requests[0].payload["messages"] == [
        {"role": "system", "content": "Formato de voz."},
        {"role": "user", "content": "fala atual"},
    ]


async def test_stream_continues_after_interruption() -> None:
    completed = asyncio.Event()

    @asynccontextmanager
    async def slow_stream(request: HermesRequest, timeout: float) -> AsyncIterable[bytes]:
        async def line_iter() -> AsyncIterable[bytes]:
            yield b'data: {"id":"chatcmpl-1","choices":[{"index":0,"delta":{"content":"a"}}]}\n'
            yield b"\n"
            await asyncio.sleep(0.05)
            yield b'data: {"id":"chatcmpl-1","choices":[{"index":0,"delta":{"content":"b"}}]}\n'
            yield b"\n"
            completed.set()

        yield line_iter()

    hermes = HermesLLM(
        _settings(),
        session_id="room-1",
        voice_instruction="voz",
        stream=slow_stream,
    )
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")
    stream = hermes.chat(
        chat_ctx=ctx,
        tools=[],
        conn_options=APIConnectOptions(max_retry=0),
    )

    first = await anext(stream)
    assert first.delta is not None
    assert first.delta.content == "a"

    await stream.aclose()
    await asyncio.wait_for(completed.wait(), timeout=1.0)
    await asyncio.sleep(0)
    await hermes.aclose()


async def test_cancel_active_run_posts_stop_and_skips_background(monkeypatch) -> None:
    from maya_agent import llm_hermes

    posted: list[tuple[str, dict[str, str]]] = []

    class FakeResponse:
        status = 200

        async def __aenter__(self) -> FakeResponse:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

    class FakeSession:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

        def post(self, url: str, **kwargs: object) -> FakeResponse:
            posted.append((url, kwargs.get("headers", {})))
            return FakeResponse()

    monkeypatch.setattr(llm_hermes.aiohttp, "ClientSession", FakeSession)

    @asynccontextmanager
    async def slow_stream(request: HermesRequest, timeout: float) -> AsyncIterable[bytes]:
        async def line_iter() -> AsyncIterable[bytes]:
            yield b'data: {"id":"chatcmpl-1","choices":[{"index":0,"delta":{"content":"a"}}]}\n'
            yield b"\n"
            await asyncio.sleep(60)

        yield line_iter()

    hermes = HermesLLM(
        _settings(),
        session_id="room-1",
        voice_instruction="voz",
        stream=slow_stream,
    )
    background: list[dict] = []
    cancelled: list[dict] = []
    hermes.on("background", background.append)
    hermes.on("cancelled", cancelled.append)
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")
    stream = hermes.chat(
        chat_ctx=ctx,
        tools=[],
        conn_options=APIConnectOptions(max_retry=0),
    )

    await anext(stream)
    assert hermes.active_run_id == "chatcmpl-1"

    stop = hermes.cancel_active_run()
    assert stop is not None
    assert await stop is True
    assert posted == [
        (
            "http://127.0.0.1:8642/p/maya-voice/v1/runs/chatcmpl-1/stop",
            {
                "Authorization": "Bearer hermes-key",
                "X-Hermes-Session-Id": "room-1",
                "X-Hermes-Session-Key": "maya-user",
            },
        )
    ]

    await stream.aclose()
    await asyncio.sleep(0)
    await hermes.aclose()

    assert hermes.active_run_id is None
    assert cancelled == [{"stopped": True}]
    assert not any(event.get("items") for event in background)


async def test_final_transcript_capture_emits_image_rows(monkeypatch) -> None:
    from maya_agent import llm_hermes

    monkeypatch.setattr(llm_hermes, "FINAL_TRANSCRIPT_DELAY_SECONDS", 0)
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    messages = [
        {
            "id": 1,
            "role": "assistant",
            "timestamp": 995.0,
            "finish_reason": "stop",
            "content": "MEDIA:/old/gato.jpg",
        },
        {
            "id": 2,
            "role": "assistant",
            "timestamp": 1002.0,
            "finish_reason": "stop",
            "content": "Prontas.\nMEDIA:/tmp/gatos/gato1.jpg",
        },
        {
            "id": 3,
            "role": "assistant",
            "timestamp": 1003.0,
            "finish_reason": "stop",
            "content": "Sem imagem.",
        },
    ]

    async def fake_fetch() -> list[dict]:
        return messages

    monkeypatch.setattr(hermes, "_fetch_recent_messages", fake_fetch)
    events: list[dict] = []
    hermes.on("final_transcript", events.append)

    await hermes._capture_final_transcript_text(1000.0)

    assert events == [
        {
            "text": "Prontas.\nMEDIA:/tmp/gatos/gato1.jpg",
            "since": 1000.0,
        }
    ]


def test_background_process_is_tracked_and_removed() -> None:
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    events: list[dict] = []
    hermes.on("background", events.append)

    hermes.observe_tool_output(
        "terminal",
        json.dumps(
            {
                "output": "Background process started",
                "session_id": "proc_abc123",
                "pid": 123,
            }
        ),
        label="python3 foo.py",
    )

    snapshot = hermes.background_snapshot()
    assert snapshot["active"] == 1
    assert snapshot["items"][0]["run_id"] == "proc_abc123"
    assert snapshot["items"][0]["text"] == "python3 foo.py"

    hermes.observe_tool_output(
        "process_manage",
        json.dumps({"status": "exited", "command": "python3 foo.py"}),
        label="Process Manage wait proc_abc...",
        session_id="proc_abc123",
    )

    assert hermes.background_snapshot() == {"active": 0, "items": []}


def test_process_history_tracks_and_retires_background_processes() -> None:
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    start = [
        {
            "role": "assistant",
            "timestamp": 1.0,
            "tool_calls": [
                {
                    "id": "call-1",
                    "function": {
                        "name": "tool_call",
                        "arguments": json.dumps(
                            {
                                "calls": [
                                    {
                                        "name": "terminal",
                                        "arguments": {
                                            "background": True,
                                            "command": "python3 foo.py",
                                        },
                                    }
                                ]
                            }
                        ),
                    },
                }
            ],
        },
        {
            "role": "tool",
            "tool_name": "terminal",
            "tool_call_id": "call-1",
            "timestamp": 2.0,
            "content": json.dumps(
                {
                    "output": "Background process started",
                    "session_id": "proc_abc123",
                    "pid": 123,
                }
            ),
        },
    ]

    hermes._apply_process_history(start)
    snapshot = hermes.background_snapshot()
    assert snapshot["active"] == 1
    assert snapshot["items"][0]["text"] == "python3 foo.py"

    finished = [
        *start,
        {
            "role": "assistant",
            "timestamp": 3.0,
            "tool_calls": [
                {
                    "id": "call-2",
                    "function": {
                        "name": "tool_call",
                        "arguments": json.dumps(
                            {
                                "calls": [
                                    {
                                        "name": "process_manage",
                                        "arguments": {
                                            "action": "wait",
                                            "session_id": "proc_abc123",
                                        },
                                    }
                                ]
                            }
                        ),
                    },
                }
            ],
        },
        {
            "role": "tool",
            "tool_name": "process_manage",
            "tool_call_id": "call-2",
            "timestamp": 4.0,
            "content": json.dumps({"status": "exited", "command": "python3 foo.py"}),
        },
    ]

    hermes._apply_process_history(finished)
    assert hermes.background_snapshot() == {"active": 0, "items": []}


def test_build_hermes_messages_uses_greeting_instructions() -> None:
    ctx = llm.ChatContext([Instructions("Cumprimente o usuário.")])

    messages = build_hermes_messages(ctx, "voz")

    assert messages == [
        {"role": "system", "content": "voz"},
        {"role": "user", "content": "Cumprimente o usuário."},
    ]


async def test_stream_sanitizes_links_for_tts_but_keeps_raw_ui() -> None:
    raw_text = "Veja [o site](https://example.com) ou https://example.com/foo."

    @asynccontextmanager
    async def fake_stream(request: HermesRequest, timeout: float) -> AsyncIterable[bytes]:
        chunk = {
            "id": "chatcmpl-1",
            "choices": [{"index": 0, "delta": {"content": raw_text}}],
        }
        lines = [
            f"data: {json.dumps(chunk)}\n".encode(),
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]

        async def line_iter() -> AsyncIterable[bytes]:
            for line in lines:
                yield line

        yield line_iter()

    hermes = HermesLLM(
        _settings(),
        session_id="room-1",
        voice_instruction="voz",
        stream=fake_stream,
    )
    raw_events: list[dict] = []
    hermes.on("content", raw_events.append)
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")
    stream = hermes.chat(
        chat_ctx=ctx,
        tools=[],
        conn_options=APIConnectOptions(max_retry=0),
    )
    chunks = [chunk async for chunk in stream]
    spoken = "".join(
        chunk.delta.content
        for chunk in chunks
        if chunk.delta is not None and chunk.delta.content
    )

    assert "".join(event["text"] for event in raw_events) == raw_text
    assert spoken.strip() == "Veja o site ou"
    assert "http" not in spoken


async def test_progress_after_content_is_ignored() -> None:
    @asynccontextmanager
    async def fake_stream(request: HermesRequest, timeout: float) -> AsyncIterable[bytes]:
        lines = [
            b'data: {"id":"chatcmpl-1","choices":[{"index":0,"delta":{"content":"Ol\xc3\xa1"}}]}\n',
            b"\n",
            b"event: hermes.tool.progress\n",
            b'data: {"tool":"terminal","label":"Running ls","status":"running"}\n',
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]

        async def line_iter() -> AsyncIterable[bytes]:
            for line in lines:
                yield line

        yield line_iter()

    hermes = HermesLLM(
        _settings(),
        session_id="room-1",
        voice_instruction="voz",
        stream=fake_stream,
    )
    progress: list[dict] = []
    started: list[dict] = []
    hermes.on("progress", progress.append)
    hermes.on("tool_started", started.append)
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")
    stream = hermes.chat(
        chat_ctx=ctx,
        tools=[],
        conn_options=APIConnectOptions(max_retry=0),
    )
    chunks = [chunk async for chunk in stream]
    text = "".join(
        chunk.delta.content
        for chunk in chunks
        if chunk.delta is not None and chunk.delta.content
    )

    assert text == "Olá"
    assert progress == []
    assert started and started[0]["tool"] == "terminal"


async def test_tool_completion_emits_progress_done(monkeypatch) -> None:
    monkeypatch.setattr(HermesLLM, "_start_tool_output_fetch", lambda *args, **kwargs: None)

    @asynccontextmanager
    async def fake_stream(request: HermesRequest, timeout: float) -> AsyncIterable[bytes]:
        lines = [
            b"event: hermes.tool.progress\n",
            b'data: {"tool":"terminal","toolCallId":"call-1","status":"running"}\n',
            b"\n",
            b"event: hermes.tool.progress\n",
            b'data: {"tool":"terminal","toolCallId":"call-1","status":"completed"}\n',
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]

        async def line_iter() -> AsyncIterable[bytes]:
            for line in lines:
                yield line

        yield line_iter()

    hermes = HermesLLM(
        _settings(),
        session_id="room-1",
        voice_instruction="voz",
        stream=fake_stream,
    )
    progress: list[dict] = []
    done: list[dict] = []
    started: list[dict] = []
    completed: list[dict] = []
    hermes.on("progress", progress.append)
    hermes.on("progress_done", done.append)
    hermes.on("tool_started", started.append)
    hermes.on("tool_completed", completed.append)
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")
    stream = hermes.chat(
        chat_ctx=ctx,
        tools=[],
        conn_options=APIConnectOptions(max_retry=0),
    )
    _ = [chunk async for chunk in stream]

    assert len(progress) == 1
    assert done == [{}]
    assert started[0]["toolCallId"] == "call-1"
    assert completed[0]["toolCallId"] == "call-1"
    assert isinstance(completed[0]["duration_ms"], int)


def test_tool_output_is_read_from_session_message() -> None:
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")

    result = hermes._tool_output_from_message(
        {
            "role": "tool",
            "tool_call_id": "call-1",
            "content": '{"output": "hello", "exit_code": 0, "error": null}',
        },
        "call-1",
        "terminal",
    )

    assert result == {
        "toolCallId": "call-1",
        "tool": "terminal",
        "output": "hello",
        "error": False,
    }


def test_tool_output_marks_nonzero_exit_as_error() -> None:
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")

    result = hermes._tool_output_from_message(
        {
            "role": "tool",
            "tool_call_id": "call-2",
            "content": '{"output": "boom", "exit_code": 1, "error": null}',
        },
        "call-2",
        "terminal",
    )

    assert result is not None
    assert result["error"] is True


async def test_clarify_poll_emits_prompt_and_done(monkeypatch) -> None:
    from maya_agent import llm_hermes

    monkeypatch.setattr(llm_hermes, "CLARIFY_POLL_SECONDS", 0.01)
    monkeypatch.setattr(llm_hermes, "CLARIFY_TIMEOUT_SECONDS", 0.2)
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    hermes._chunk_id = "chatcmpl-1"
    calls = 0

    async def fake_controls(run_id: str) -> list[dict]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return [
                {
                    "kind": "clarify",
                    "prompt_id": "question-1",
                    "execution_generation": 4,
                    "question": "O que fazer?",
                    "choices": ["Avisar"],
                }
            ]
        return []

    monkeypatch.setattr(hermes, "_fetch_pending_controls", fake_controls)
    prompts: list[dict] = []
    done: list[dict] = []
    hermes.on("clarify", prompts.append)
    hermes.on("clarify_done", done.append)

    await hermes._poll_clarify("chatcmpl-1")

    assert prompts[0]["prompt_id"] == "question-1"
    assert prompts[0]["run_id"] == "chatcmpl-1"
    assert done == [{"request_id": "question-1"}]
    await hermes.aclose()


async def test_clarify_poll_emits_multiple_questions(monkeypatch) -> None:
    from maya_agent import llm_hermes

    monkeypatch.setattr(llm_hermes, "CLARIFY_POLL_SECONDS", 0.01)
    monkeypatch.setattr(llm_hermes, "CLARIFY_TIMEOUT_SECONDS", 0.2)
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    hermes._chunk_id = "chatcmpl-1"
    calls = 0

    async def fake_controls(run_id: str) -> list[dict]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return [
                {"kind": "clarify", "prompt_id": "q1", "execution_generation": 1},
                {"kind": "clarify", "prompt_id": "q2", "execution_generation": 1},
            ]
        return []

    monkeypatch.setattr(hermes, "_fetch_pending_controls", fake_controls)
    prompts: list[dict] = []
    done: list[dict] = []
    hermes.on("clarify", prompts.append)
    hermes.on("clarify_done", done.append)

    await hermes._poll_clarify("chatcmpl-1")

    assert {prompt["prompt_id"] for prompt in prompts} == {"q1", "q2"}
    assert {event["request_id"] for event in done} == {"q1", "q2"}
    await hermes.aclose()


async def test_background_turn_count_events() -> None:
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    events: list[dict] = []
    hermes.on("background", events.append)
    task = asyncio.create_task(asyncio.sleep(60))

    hermes.track_background(task)
    hermes.mark_background(task, {"run_id": "run-1", "text": "oi"})
    assert events[-1]["active"] == 1
    assert events[-1]["items"][0]["text"] == "oi"

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    assert events[-1] == {"active": 0, "items": []}

    await hermes.aclose()


async def test_idle_stream_is_aborted_after_partial_content() -> None:
    @asynccontextmanager
    async def stalling_stream(request: HermesRequest, timeout: float) -> AsyncIterable[bytes]:
        async def line_iter() -> AsyncIterable[bytes]:
            yield b'data: {"id":"chatcmpl-1","choices":[{"index":0,"delta":{"content":"a"}}]}\n'
            yield b"\n"
            await asyncio.sleep(5)

        yield line_iter()

    hermes = HermesLLM(
        replace(_settings(), stream_idle_timeout_seconds=0.05),
        session_id="room-1",
        voice_instruction="voz",
        stream=stalling_stream,
    )
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")
    stream = hermes.chat(
        chat_ctx=ctx,
        tools=[],
        conn_options=APIConnectOptions(max_retry=1),
    )

    chunks: list[llm.ChatChunk] = []
    with pytest.raises(APIConnectionError):
        async for chunk in stream:
            chunks.append(chunk)

    assert any(chunk.delta is not None and chunk.delta.content == "a" for chunk in chunks)
    await hermes.aclose()


def test_background_event_includes_detached_delegations() -> None:
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    events: list[dict] = []
    hermes.on("background", events.append)

    hermes.observe_tool_output(
        "delegate_task",
        '{"status":"dispatched","delegation_id":"deleg_abc123","goals":["a"]}',
    )

    assert events[-1]["active"] == 1
    assert events[-1]["items"][0]["run_id"] == "deleg_abc123"


async def test_fetch_tool_output_tracks_delegate_dispatch(monkeypatch) -> None:
    from maya_agent import llm_hermes

    dispatch = (
        '{"status":"dispatched","delegation_id":"deleg_abc123",'
        '"goals":["Calcule 11*11."]}'
    )

    class FakeResponse:
        status = 200

        async def json(self) -> dict:
            return {
                "data": [
                    {
                        "role": "tool",
                        "tool_call_id": "call-1",
                        "content": dispatch,
                    }
                ]
            }

    class FakeGet:
        async def __aenter__(self) -> FakeResponse:
            return FakeResponse()

        async def __aexit__(self, *args: object) -> bool:
            return False

    class FakeSession:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

        def get(self, *args: object, **kwargs: object) -> FakeGet:
            return FakeGet()

    monkeypatch.setattr(llm_hermes.aiohttp, "ClientSession", FakeSession)
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    calls: list[tuple[str, str]] = []
    hermes._background_watcher = SimpleNamespace(
        observe_tool_result=lambda tool, output: calls.append((tool, output)),
        background_items=lambda: [],
    )

    await hermes._fetch_tool_output("call-1", "delegate_task")

    assert calls == [("delegate_task", dispatch)]


def test_tool_output_is_forwarded_to_background_watcher() -> None:
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    calls: list[tuple[str, str]] = []
    hermes._background_watcher = SimpleNamespace(
        observe_tool_result=lambda tool, output: calls.append((tool, output)),
        background_items=lambda: [],
    )

    hermes.observe_tool_output("delegate_task", '{"status":"dispatched"}')

    assert calls == [("delegate_task", '{"status":"dispatched"}')]


async def test_stream_recovers_turn_after_idle_timeout(monkeypatch) -> None:
    messages = [
        {
            "id": 20,
            "role": "assistant",
            "content": "Resposta final",
            "timestamp": 1001.0,
            "finish_reason": "stop",
        }
    ]

    async def fetch() -> list[dict]:
        return list(messages)

    emitted: list[tuple[str, dict]] = []
    watcher = BackgroundCompletionWatcher(
        _settings(),
        session_id="room-1",
        emit=lambda event, payload: emitted.append((event, payload)),
        fetch=fetch,
        poll_seconds=0.01,
    )
    hermes = HermesLLM(_settings(), session_id="room-1", voice_instruction="voz")
    hermes._background_watcher = watcher
    ctx = llm.ChatContext()
    ctx.add_message(role="user", content="oi")
    stream = hermes.chat(
        chat_ctx=ctx,
        tools=[],
        conn_options=APIConnectOptions(max_retry=0),
    )

    async def failing_run_stream(request: HermesRequest) -> None:
        stream._saw_server_event = True
        stream._last_activity_at = 1000.0
        raise APIConnectionError("Hermes stream idle for 60s", retryable=False)

    monkeypatch.setattr(stream, "_run_stream", failing_run_stream)

    with pytest.raises(APIConnectionError):
        await stream._run()
    for _ in range(100):
        if emitted:
            break
        await asyncio.sleep(0.01)

    assert emitted and emitted[0][0] == "background_result"
    assert emitted[0][1]["text"] == "Resposta final"
    await hermes.aclose()


async def test_background_turns_are_capped() -> None:
    hermes = HermesLLM(
        replace(_settings(), max_background_turns=1),
        session_id="room-1",
        voice_instruction="voz",
    )
    first = asyncio.create_task(asyncio.sleep(60))
    second = asyncio.create_task(asyncio.sleep(60))

    hermes.track_background(first)
    hermes.track_background(second)

    with pytest.raises(asyncio.CancelledError):
        await first
    await asyncio.sleep(0)

    assert hermes.active_background_turns == 1
    await hermes.aclose()
