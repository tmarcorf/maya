from __future__ import annotations

from types import SimpleNamespace

from livekit.agents import AgentServer

from maya_agent.agent import build_server, prewarm


def test_build_server_returns_agent_server() -> None:
    assert isinstance(build_server(), AgentServer)


def test_prewarm_loads_vad_and_whisper(monkeypatch) -> None:
    prewarmed: list[bool] = []

    class FakeSTT:
        def prewarm(self) -> None:
            prewarmed.append(True)

    monkeypatch.setattr("maya_agent.agent.silero.VAD.load", lambda: "vad")
    monkeypatch.setattr(
        "maya_agent.agent.load_settings",
        lambda env: SimpleNamespace(
            whisper=SimpleNamespace(model="large-v3"),
            maya=SimpleNamespace(language_code="pt"),
        ),
    )
    monkeypatch.setattr(
        "maya_agent.agent.build_whisper_stt",
        lambda whisper, language: FakeSTT(),
    )
    proc = SimpleNamespace(userdata={})

    prewarm(proc)

    assert proc.userdata["vad"] == "vad"
    assert prewarmed == [True]
