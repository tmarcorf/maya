from __future__ import annotations

from livekit import api

from maya_agent.config import load_settings
from maya_agent.constants import AGENT_NAME
from maya_agent.ui_server import mint_token, normalize_identity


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


def test_mint_token_grants_room_and_dispatches_agent() -> None:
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
    assert claims.room_config.agents[0].agent_name == AGENT_NAME


def test_mint_token_accepts_a_custom_room() -> None:
    settings = _settings()
    token = mint_token(settings, "alice", room="maya-ui-test")

    claims = api.TokenVerifier(
        settings.livekit.api_key,
        settings.livekit.api_secret,
    ).verify(token)

    assert claims.video.room == "maya-ui-test"
