from __future__ import annotations

import json
from typing import Any

from .model import Entry, ToolItem, TranscriptItem

_HIDDEN_USER_KINDS = {"async_delegation_complete", "process_complete", "hidden"}
_GREETING = "Inicie a conversa."
_LABEL_KEYS = ("command", "query", "path", "url", "name", "title", "pattern")


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                value = part.get("text") or part.get("content")
                if isinstance(value, str):
                    parts.append(value)
        return " ".join(parts)
    if isinstance(content, dict):
        value = content.get("text") or content.get("content")
        if isinstance(value, str):
            return value
    return ""


def _parse_arguments(arguments: Any) -> Any:
    if isinstance(arguments, str):
        try:
            return json.loads(arguments)
        except json.JSONDecodeError:
            return arguments
    return arguments


def tool_label(arguments: Any) -> str | None:
    parsed = _parse_arguments(arguments)
    if isinstance(parsed, str):
        return parsed.strip() or None
    if isinstance(parsed, dict):
        for key in _LABEL_KEYS:
            candidate = parsed.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        try:
            return json.dumps(parsed, ensure_ascii=False)
        except (TypeError, ValueError):
            return None
    return None


def extract_tool_result(content: Any) -> tuple[str | None, bool]:
    raw = _extract_text(content).strip()
    if not raw:
        return None, False
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:4000], False
    if isinstance(parsed, dict):
        output = parsed.get("output")
        if not isinstance(output, str):
            output = parsed.get("error") if isinstance(parsed.get("error"), str) else ""
        exit_code = parsed.get("exit_code")
        failed = bool(parsed.get("error")) or (isinstance(exit_code, int) and exit_code != 0)
        trimmed = output.strip()
        return (trimmed[:4000] if trimmed else None), failed
    return raw[:4000], False


def _timestamp(value: Any, fallback: float) -> float:
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return fallback


def parse_history(rows: Any) -> list[Entry]:
    if not isinstance(rows, list):
        return []
    messages = [row for row in rows if isinstance(row, dict)]
    tool_results: dict[str, dict[str, Any]] = {}
    for row in messages:
        if row.get("role") == "tool":
            call_id = row.get("tool_call_id")
            if isinstance(call_id, str) and call_id:
                tool_results[call_id] = row

    entries: list[Entry] = []
    for index, row in enumerate(messages):
        role = row.get("role")
        if role not in {"user", "assistant"}:
            continue
        if role == "user" and row.get("display_kind") in _HIDDEN_USER_KINDS:
            continue
        text = _extract_text(row.get("content")).strip()
        if role == "user" and text == _GREETING:
            continue
        fallback = float(index)
        at = _timestamp(row.get("timestamp"), fallback)
        if text:
            entries.append(
                TranscriptItem(
                    id=f"history-{row.get('id', index)}",
                    role=role,
                    text=text,
                    timestamp=at,
                )
            )
        if role != "assistant" or not isinstance(row.get("tool_calls"), list):
            continue
        for call_index, call in enumerate(row["tool_calls"]):
            if not isinstance(call, dict):
                continue
            function = call.get("function")
            function = function if isinstance(function, dict) else {}
            call_id = str(call.get("id") or call.get("call_id") or f"{index}-{call_index}")
            result = tool_results.get(call_id)
            output, failed = extract_tool_result(result.get("content")) if result else (None, False)
            result_at = result.get("timestamp") if result else None
            duration_ms = None
            has_times = isinstance(row.get("timestamp"), (int, float)) and isinstance(
                result_at, (int, float)
            )
            if has_times:
                duration_ms = max(0, round((float(result_at) - float(row["timestamp"])) * 1000))
            entries.append(
                ToolItem(
                    id=f"history-tool-{call_id}",
                    tool=str(function.get("name") or "tool"),
                    label=tool_label(function.get("arguments")),
                    status="completed",
                    timestamp=_timestamp(result_at, at + (call_index + 1) * 0.01),
                    duration_ms=duration_ms,
                    approximate=duration_ms is not None,
                    output=output,
                    error=failed,
                )
            )
    return entries
