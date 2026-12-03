from __future__ import annotations

from maya_agent.tui.history import parse_history, tool_label
from maya_agent.tui.model import ToolItem, TranscriptItem


def test_parse_history_messages_and_tools() -> None:
    rows = [
        {"id": 1, "role": "user", "content": "qual o tempo?", "timestamp": 100.0},
        {
            "id": 2,
            "role": "assistant",
            "content": [{"text": "Deixa eu ver."}],
            "timestamp": 101.0,
            "tool_calls": [
                {
                    "id": "call-1",
                    "function": {
                        "name": "web_search",
                        "arguments": '{"query": "tempo são paulo"}',
                    },
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call-1",
            "content": '{"output": "24 °C e limpo", "exit_code": 0}',
            "timestamp": 102.0,
        },
    ]

    entries = parse_history(rows)

    assert len(entries) == 3
    assert isinstance(entries[0], TranscriptItem)
    assert entries[0].role == "user"
    assert entries[0].text == "qual o tempo?"

    tool = entries[2]
    assert isinstance(tool, ToolItem)
    assert tool.tool == "web_search"
    assert tool.label == "tempo são paulo"
    assert tool.output == "24 °C e limpo"
    assert tool.status == "completed"
    assert tool.duration_ms == 1000


def test_parse_history_skips_hidden_and_greeting_rows() -> None:
    rows = [
        {"role": "user", "content": "Inicie a conversa."},
        {"role": "user", "content": "ignorado", "display_kind": "hidden"},
        {"role": "assistant", "content": "Olá!"},
    ]

    entries = parse_history(rows)

    assert len(entries) == 1
    assert isinstance(entries[0], TranscriptItem)
    assert entries[0].text == "Olá!"


def test_parse_history_handles_invalid_payload() -> None:
    assert parse_history(None) == []
    assert parse_history({"data": []}) == []


def test_tool_label_falls_back_to_raw_arguments() -> None:
    assert tool_label('{"path": "a.txt"}') == "a.txt"
    assert tool_label("texto livre") == "texto livre"
    assert tool_label(None) is None
