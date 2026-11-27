from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Protocol

logger = logging.getLogger("maya.hotkeys")

MUTE_PHRASE = "Microfone pausado."
UNMUTE_PHRASE = "Pode falar."


class AudioInputControl(Protocol):
    @property
    def audio_enabled(self) -> bool: ...

    def set_audio_enabled(self, enable: bool) -> None: ...


class SessionControl(Protocol):
    input: AudioInputControl

    def say(self, text: str, **kwargs: Any) -> Any: ...


_session: SessionControl | None = None
_loop: asyncio.AbstractEventLoop | None = None
_desired_enabled: bool | None = None
_installed = False


def register(
    session: SessionControl,
    loop: asyncio.AbstractEventLoop | None = None,
) -> None:
    global _session, _loop, _desired_enabled
    _session = session
    _loop = loop
    _desired_enabled = None


def reset() -> None:
    global _session, _loop, _desired_enabled, _installed
    _session = None
    _loop = None
    _desired_enabled = None
    _installed = False


def key_name() -> str:
    return (os.environ.get("MAYA_MUTE_KEY") or "ctrl+g").strip().lower()


RESERVED_KEYS = frozenset({"ctrl+t", "ctrl+c"})


def key_code(name: str | None = None) -> str | None:
    from livekit.agents.cli.readchar import key

    normalized = (name or key_name()).strip().lower()
    if normalized in RESERVED_KEYS:
        return None
    if not normalized.startswith("ctrl+"):
        return None
    letter = normalized[5:]
    if len(letter) != 1 or not letter.isalpha():
        return None
    return getattr(key, f"CTRL_{letter.upper()}", None)


def toggle() -> None:
    global _desired_enabled
    session = _session
    loop = _loop
    if session is None or loop is None:
        logger.debug("mute shortcut ignored: session not ready")
        return
    try:
        current = (
            _desired_enabled
            if _desired_enabled is not None
            else session.input.audio_enabled
        )
    except Exception:
        logger.debug("mute shortcut failed to read input state", exc_info=True)
        return
    target = not current
    _desired_enabled = target
    loop.call_soon_threadsafe(_apply_toggle, session, target)


def _apply_toggle(session: SessionControl, enabled: bool) -> None:
    try:
        session.input.set_audio_enabled(enabled)
    except Exception:
        logger.debug("failed to toggle audio input", exc_info=True)
        return
    phrase = UNMUTE_PHRASE if enabled else MUTE_PHRASE
    try:
        session.say(phrase, add_to_chat_ctx=False, allow_interruptions=True)
    except Exception:
        logger.debug("failed to speak mute state", exc_info=True)
    logger.info("microphone %s", "enabled" if enabled else "muted")


def _wrap_readkey(original: Any, code: str) -> Any:
    def readkey_with_mute() -> str:
        ch = original()
        if ch == code:
            toggle()
            return ""
        return ch

    return readkey_with_mute


def install() -> None:
    global _installed
    if _installed:
        return
    configured = key_name()
    code = key_code(configured)
    if code is None:
        logger.warning(
            "MAYA_MUTE_KEY=%s is invalid or reserved; using ctrl+g",
            configured,
        )
        configured = "ctrl+g"
        code = "\x07"
    try:
        from livekit.agents.cli import _legacy
    except Exception:
        logger.debug("console hotkeys unavailable", exc_info=True)
        return
    _legacy.readkey = _wrap_readkey(_legacy.readkey, code)
    try:
        label = "Ctrl+" + configured.split("+", 1)[1].upper()
        if not any(existing.lower() == label.lower() for existing, _ in _legacy.AUDIO_SHORTCUTS):
            _legacy.AUDIO_SHORTCUTS.append((label, "mute microphone"))
    except Exception:
        logger.debug("could not add mute shortcut to console help", exc_info=True)
    _installed = True
    logger.info("mute shortcut: %s", configured)
