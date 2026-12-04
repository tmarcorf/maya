from __future__ import annotations

import re

_SENTENCE_END = re.compile(r"(?<=[.!?…])(?:[\"'\u201d\u2019)\]]*)\s+|\n+")
_FENCED_CODE = re.compile(r"```.*?```", re.DOTALL)
_MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_MARKDOWN_REFERENCE = re.compile(r"\[([^\]]+)\]\[[^\]]*\]")
_AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^>]+)>", re.IGNORECASE)
_BARE_URL = re.compile(r"\b(?:https?://|ftp://|www\.)\S+", re.IGNORECASE)
_MEDIA_TAG = re.compile(r"\bMEDIA:\s*\S+", re.IGNORECASE)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_HTML_TAG = re.compile(r"<[^>]+>")
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_TABLE_SEPARATOR = re.compile(
    r"(?m)^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$"
)
_HEADING = re.compile(r"(?m)^\s{0,3}#{1,6}\s*")
_QUOTE = re.compile(r"(?m)^\s{0,3}>\s?")
_BULLET = re.compile(r"(?m)^\s{0,3}[-*+]\s+")
_NUMBERED = re.compile(r"(?m)^\s{0,3}\d+[.)]\s+")
_HORIZONTAL_RULE = re.compile(r"(?m)^\s*[-*_]{3,}\s*$")
_EMPHASIS = re.compile(r"\*\*|__|~~|\*|_")
_CONTROL = re.compile(
    r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u200b-\u200d\u2060\ufeff]"
)
_SYMBOLS = re.compile(r"[\U0001f000-\U0001faff\u2600-\u27bf\ufe0f]")
_SAFE_INLINE_CODE = re.compile(r"^[\w\u00c0-\u024f.+#-]{1,40}$")
_UNIX_PATH = re.compile(r"(?<!\w)(?:~?/[\w.@%+\-]+(?:/[\w.@%+\-]+)+)")
_LONG_TOKEN = re.compile(
    r"\b(?=[A-Za-z0-9_-]{24,}\b)(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]+\b"
)


def _inline_code(match: re.Match[str]) -> str:
    inner = match.group(1).strip()
    return inner if _SAFE_INLINE_CODE.fullmatch(inner) else " "


def _drop_url(match: re.Match[str]) -> str:
    raw = match.group(0)
    trailing = ""
    while raw and raw[-1] in ".,;:!?":
        trailing = raw[-1] + trailing
        raw = raw[:-1]
    return trailing or " "


def _path_name(match: re.Match[str]) -> str:
    name = match.group(0).rstrip("/").rsplit("/", 1)[-1]
    name = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name)
    return f" {name} " if name else " "


def sanitize_speech(text: str) -> str:
    """Turn assistant markdown/links/code into clean, speakable text."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _FENCED_CODE.sub(" ", text)
    text = _MARKDOWN_IMAGE.sub(" ", text)
    text = _MARKDOWN_LINK.sub(r"\1", text)
    text = _MARKDOWN_REFERENCE.sub(r"\1", text)
    text = _AUTOLINK.sub(" ", text)
    text = _BARE_URL.sub(_drop_url, text)
    text = _MEDIA_TAG.sub(" ", text)
    text = _EMAIL.sub(" ", text)
    text = _HTML_TAG.sub(" ", text)
    text = _INLINE_CODE.sub(_inline_code, text)
    text = text.replace("```", " ")
    text = _TABLE_SEPARATOR.sub(" ", text)
    text = text.replace("|", " ")
    text = _HEADING.sub("", text)
    text = _QUOTE.sub("", text)
    text = _BULLET.sub("", text)
    text = _NUMBERED.sub("", text)
    text = _HORIZONTAL_RULE.sub(" ", text)
    text = _EMPHASIS.sub("", text)
    text = _CONTROL.sub("", text)
    text = _SYMBOLS.sub("", text)
    text = _LONG_TOKEN.sub(" ", text)
    text = _UNIX_PATH.sub(_path_name, text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return text.strip()


_URL_STARTS = ("http://", "https://", "ftp://", "www.")


def _unstable_start(text: str) -> int:
    """Return the earliest index that might still grow into a URL/link/code token."""
    if text.count("`") % 2 == 1:
        return text.rfind("`")

    last_open = text.rfind("[")
    if last_open != -1:
        close = text.find("]", last_open)
        if close == -1:
            return last_open
        paren = text.find("](", close)
        if paren != -1 and text.find(")", paren + 2) == -1:
            return last_open

    last_angle = text.rfind("<")
    if last_angle != -1 and text.find(">", last_angle) == -1:
        tail = text[last_angle + 1 :].lower()
        if tail and (
            any(scheme.startswith(tail) or tail.startswith(scheme) for scheme in _URL_STARTS)
            or tail[0].isalpha()
            or tail[0] == "/"
        ):
            return last_angle

    match = re.search(r"(\S+)$", text)
    if match is not None:
        token = match.group(1)
        lowered = token.lower()
        if any(scheme.startswith(lowered) for scheme in _URL_STARTS):
            return match.start(1)
        if any(lowered.startswith(scheme) for scheme in _URL_STARTS):
            return match.start(1)
        if token.startswith(("/", "~/")):
            return match.start(1)
        if token.startswith("!") and "[" not in token:
            return match.start(1)

    return len(text)


def _preserve_edges(cleaned: str, raw: str) -> str:
    if not cleaned:
        return ""
    if raw[:1].isspace():
        cleaned = " " + cleaned
    if raw[-1:].isspace():
        cleaned = cleaned + " "
    return cleaned


class StreamingSpeechSanitizer:
    """Emit clean text as it streams, holding only incomplete risky tokens."""

    def __init__(self) -> None:
        self._buffer = ""
        self._in_fence = False

    def feed(self, text: str) -> str:
        if not text:
            return ""
        if self._in_fence:
            closing = text.find("```")
            if closing == -1:
                return ""
            self._in_fence = False
            text = text[closing + 3 :]

        self._buffer += text
        self._buffer = _FENCED_CODE.sub(" ", self._buffer)
        opening = self._buffer.find("```")
        if opening != -1:
            before = self._buffer[:opening]
            self._buffer = ""
            self._in_fence = True
            return _preserve_edges(sanitize_speech(before), before)

        cut = _unstable_start(self._buffer)
        safe = self._buffer[:cut]
        self._buffer = self._buffer[cut:]
        return _preserve_edges(sanitize_speech(safe), safe)

    def flush(self) -> str:
        if self._in_fence:
            self._in_fence = False
            self._buffer = ""
            return ""
        segment = self._buffer
        self._buffer = ""
        cleaned = sanitize_speech(segment)
        if not re.search(r"\w", cleaned):
            return ""
        return _preserve_edges(cleaned, segment)
