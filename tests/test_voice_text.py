from __future__ import annotations

from maya_agent.voice_text import StreamingSpeechSanitizer, sanitize_speech


def test_sanitize_speech_removes_urls_and_keeps_link_text() -> None:
    text = "[Documentação](https://example.com) e https://example.com/foo."

    assert sanitize_speech(text) == "Documentação e."


def test_sanitize_speech_strips_markdown_formatting() -> None:
    text = "**Importante:** use `python3` agora.\n- primeiro\n- segundo"

    assert sanitize_speech(text) == "Importante: use python3 agora.\nprimeiro\nsegundo"


def test_sanitize_speech_removes_code_and_unsafe_inline_code() -> None:
    assert sanitize_speech("```python\nprint('x')\n```") == ""
    assert sanitize_speech("Use `rm -rf /` agora.") == "Use agora."


def test_sanitize_speech_removes_media_tags() -> None:
    text = "Prontas. MEDIA:/home/user/cache/gato1.jpg MEDIA:/tmp/gato2.jpg"

    assert sanitize_speech(text) == "Prontas."


def test_sanitize_speech_reduces_paths_to_file_names() -> None:
    text = "Salvei em /home/user/arquivo/teste.md e terminei."

    assert sanitize_speech(text) == "Salvei em teste e terminei."


def test_streaming_sanitizer_holds_partial_urls_until_complete() -> None:
    sanitizer = StreamingSpeechSanitizer()

    assert sanitizer.feed("Veja https://exa").strip() == "Veja"
    assert sanitizer.feed("mple.com agora. Tudo bem?").strip() == "agora. Tudo bem?"
    assert sanitizer.flush() == ""


def test_streaming_sanitizer_drops_fenced_code_across_chunks() -> None:
    sanitizer = StreamingSpeechSanitizer()

    assert sanitizer.feed("```python") == ""
    assert sanitizer.feed("\nprint('x')\n```") == ""
    assert sanitizer.feed("\nDepois.").strip() == "Depois."
    assert sanitizer.flush() == ""
