from __future__ import annotations

from pathlib import Path

from livekit import api

from maya_agent.config import load_settings
from maya_agent.ui_server import (
    conversation_room,
    hermes_api_base,
    hermes_media_roots,
    hermes_run_approval_url,
    hermes_run_clarify_url,
    livekit_http_url,
    mint_token,
    normalize_conversation_id,
    normalize_identity,
    resolve_media_path,
)


def _settings():
    return load_settings(
        {
            "HERMES_API_KEY": "hermes-key",
            "ELEVENLABS_API_KEY": "elevenlabs-key",
            "ELEVENLABS_VOICE_ID": "voice-id",
            "LIVEKIT_API_SECRET": "test-secret-with-at-least-thirty-two-bytes",
        }
    )


def test_normalize_identity_keeps_safe_characters() -> None:
    assert normalize_identity("  João da Silva!! ") == "Jo-o-da-Silva"
    assert normalize_identity("") == "maya-user"
    assert normalize_identity(None) == "maya-user"


def test_conversation_id_is_sanitized_or_generated() -> None:
    assert normalize_conversation_id("abc-123") == "abc-123"
    generated = normalize_conversation_id("not valid!")
    assert len(generated) == 12
    assert generated.isalnum()


def test_conversation_room_and_backend_urls() -> None:
    settings = _settings()

    assert conversation_room(settings, "abc-123") == "maya-ui-abc-123"
    assert livekit_http_url("ws://127.0.0.1:7880") == "http://127.0.0.1:7880"
    assert livekit_http_url("wss://livekit.example") == "https://livekit.example"
    assert hermes_api_base(settings) == "http://127.0.0.1:8642/p/maya-voice"
    assert (
        hermes_run_approval_url(settings, "run-1")
        == "http://127.0.0.1:8642/p/maya-voice/v1/runs/run-1/approval"
    )
    assert (
        hermes_run_clarify_url(settings, "run-1")
        == "http://127.0.0.1:8642/p/maya-voice/v1/runs/run-1/clarify"
    )


def test_mint_token_grants_room_and_publish_permissions() -> None:
    settings = _settings()
    token = mint_token(settings, "alice")

    claims = api.TokenVerifier(
        settings.livekit.api_key,
        settings.livekit.api_secret,
    ).verify(token)

    assert claims.identity == "alice"
    assert claims.name == "alice"
    assert claims.video.room_join is True
    assert claims.video.room == settings.livekit.room
    assert claims.video.can_publish is True
    assert claims.video.can_subscribe is True
    assert claims.video.can_publish_data is True
    assert claims.room_config is None


def test_mint_token_accepts_a_custom_room() -> None:
    settings = _settings()
    token = mint_token(settings, "alice", room="maya-ui-test")

    claims = api.TokenVerifier(
        settings.livekit.api_key,
        settings.livekit.api_secret,
    ).verify(token)

    assert claims.video.room == "maya-ui-test"


def test_media_roots_include_profile_media_directories(tmp_path: Path) -> None:
    settings = _settings()

    roots = hermes_media_roots(settings, hermes_home=tmp_path)

    assert tmp_path.resolve() / "profiles" / "maya-voice" / "cache" in roots
    assert tmp_path.resolve() / "cache" in roots


def test_resolve_media_path_allows_profile_cache_images(tmp_path: Path) -> None:
    settings = _settings()
    image = tmp_path / "profiles" / "maya-voice" / "cache" / "images" / "shot.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"png")

    assert resolve_media_path(settings, str(image), hermes_home=tmp_path) == image.resolve()


def test_resolve_media_path_rejects_paths_outside_media_roots(tmp_path: Path) -> None:
    settings = _settings()
    secret = tmp_path / "secrets" / "shot.png"
    secret.parent.mkdir(parents=True)
    secret.write_bytes(b"png")

    assert resolve_media_path(settings, str(secret), hermes_home=tmp_path) is None


def test_resolve_media_path_rejects_unsupported_files(tmp_path: Path) -> None:
    settings = _settings()
    text = tmp_path / "profiles" / "maya-voice" / "cache" / "notes.txt"
    text.parent.mkdir(parents=True)
    text.write_text("not an image")

    assert resolve_media_path(settings, str(text), hermes_home=tmp_path) is None
