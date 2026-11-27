from __future__ import annotations

from typing import Any

import pytest

from maya_agent import hotkeys


class FakeInput:
    def __init__(self) -> None:
        self.audio_enabled = True
        self.calls: list[bool] = []

    def set_audio_enabled(self, enable: bool) -> None:
        self.audio_enabled = enable
        self.calls.append(enable)


class FakeSession:
    def __init__(self) -> None:
        self.input = FakeInput()
        self.spoken: list[tuple[str, dict[str, Any]]] = []

    def say(self, text: str, **kwargs: Any) -> None:
        self.spoken.append((text, kwargs))


class FakeLoop:
    def __init__(self) -> None:
        self.callbacks: list[tuple[Any, tuple[Any, ...]]] = []

    def call_soon_threadsafe(self, callback: Any, *args: Any) -> None:
        self.callbacks.append((callback, args))

    def run(self) -> None:
        callbacks = self.callbacks
        self.callbacks = []
        for callback, args in callbacks:
            callback(*args)


@pytest.fixture(autouse=True)
def _reset_hotkeys():
    hotkeys.reset()
    yield
    hotkeys.reset()


def test_key_code_maps_ctrl_letters() -> None:
    assert hotkeys.key_code("ctrl+g") == "\x07"
    assert hotkeys.key_code("ctrl+b") == "\x02"
    assert hotkeys.key_code("shift+g") is None
    assert hotkeys.key_code("ctrl+1") is None
    assert hotkeys.key_code("ctrl+t") is None
    assert hotkeys.key_code("ctrl+c") is None


def test_toggle_mutes_and_unmutes() -> None:
    session = FakeSession()
    loop = FakeLoop()
    hotkeys.register(session, loop)  # type: ignore[arg-type]

    hotkeys.toggle()
    loop.run()
    hotkeys.toggle()
    loop.run()

    assert session.input.calls == [False, True]
    assert session.spoken == [
        ("Microfone pausado.", {"add_to_chat_ctx": False, "allow_interruptions": True}),
        ("Pode falar.", {"add_to_chat_ctx": False, "allow_interruptions": True}),
    ]


def test_rapid_toggles_cancel_out() -> None:
    session = FakeSession()
    loop = FakeLoop()
    hotkeys.register(session, loop)  # type: ignore[arg-type]

    hotkeys.toggle()
    hotkeys.toggle()
    loop.run()

    assert session.input.calls == [False, True]
    assert session.input.audio_enabled is True


def test_toggle_without_session_is_ignored() -> None:
    hotkeys.toggle()
    assert hotkeys.key_name() == "ctrl+g"


def test_wrap_readkey_intercepts_mute_key(monkeypatch) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(hotkeys, "toggle", lambda: calls.append(True))
    wrapper = hotkeys._wrap_readkey(lambda: "\x07", "\x07")

    assert wrapper() == ""
    assert calls == [True]

    wrapper = hotkeys._wrap_readkey(lambda: "a", "\x07")
    assert wrapper() == "a"
