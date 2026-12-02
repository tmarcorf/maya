from __future__ import annotations

import pytest

from maya_agent.config import PROJECT_ROOT, load_settings

BASE_ENV = {
    "HERMES_API_KEY": "hermes-key",
    "ELEVENLABS_API_KEY": "elevenlabs-key",
    "ELEVENLABS_VOICE_ID": "voice-id",
}


def test_defaults() -> None:
    settings = load_settings(BASE_ENV)

    assert settings.maya.language == "pt-BR"
    assert settings.maya.language_code == "pt"
    assert settings.maya.language_name == "Brazilian Portuguese"
    assert settings.maya.prompt_path == PROJECT_ROOT / "prompts" / "maya.md"
    assert settings.whisper.model == "large-v3"
    assert settings.whisper.device == "auto"
    assert settings.whisper.compute_type == "default"
    assert settings.whisper.beam_size == 5
    assert settings.whisper.vad_filter is True
    assert settings.whisper.hotwords == ""
    assert settings.hermes.base_url == "http://127.0.0.1:8642/p/maya-voice/v1"
    assert settings.hermes.model == "hermes-agent"
    assert settings.hermes.session_key == "maya-user"
    assert settings.hermes.max_retries == 1
    assert settings.hermes.timeout_seconds == 180.0
    assert settings.hermes.approval_enabled is True
    assert settings.hermes.approval_port == 8765
    assert settings.hermes.stream_idle_timeout_seconds == 60.0
    assert settings.hermes.max_background_turns == 3
    assert settings.hermes.approval_ttl_seconds == 300.0
    assert settings.hermes.background_watch_enabled is True
    assert settings.hermes.background_poll_seconds == 2.0
    assert settings.hermes.background_max_wait_seconds == 3600.0
    assert settings.elevenlabs.model_id == "eleven_flash_v2_5"
    assert settings.turn.detector_version == "v1-mini"
    assert settings.turn.endpointing_mode == "fixed"
    assert settings.turn.min_endpointing_delay == 0.3
    assert settings.turn.max_endpointing_delay == 2.5
    assert settings.livekit.url == "ws://127.0.0.1:7880"
    assert settings.livekit.api_key == "devkey"
    assert settings.livekit.api_secret == "secret"
    assert settings.livekit.room == "maya-ui"
    assert settings.livekit.token_ttl_seconds == 3600
    assert settings.ui.host == "127.0.0.1"
    assert settings.ui.port == 8787
    assert settings.tui.identity == "maya-tui"
    assert settings.tui.conversation == ""


def test_livekit_and_ui_can_be_overridden() -> None:
    settings = load_settings(
        {
            **BASE_ENV,
            "LIVEKIT_URL": "wss://livekit.example",
            "LIVEKIT_API_KEY": "key",
            "LIVEKIT_API_SECRET": "secret-value",
            "MAYA_ROOM": "sala-1",
            "MAYA_TOKEN_TTL_SECONDS": "600",
            "MAYA_UI_HOST": "0.0.0.0",
            "MAYA_UI_PORT": "9000",
            "MAYA_TUI_IDENTITY": "terminal-user",
            "MAYA_TUI_CONVERSATION": "sala-tui",
        }
    )

    assert settings.livekit.url == "wss://livekit.example"
    assert settings.livekit.room == "sala-1"
    assert settings.livekit.token_ttl_seconds == 600
    assert settings.ui.host == "0.0.0.0"
    assert settings.ui.port == 9000
    assert settings.tui.identity == "terminal-user"
    assert settings.tui.conversation == "sala-tui"


def test_ui_values_are_validated() -> None:
    with pytest.raises(ValueError, match="MAYA_UI_PORT"):
        load_settings({**BASE_ENV, "MAYA_UI_PORT": "0"})
    with pytest.raises(ValueError, match="MAYA_TOKEN_TTL_SECONDS"):
        load_settings({**BASE_ENV, "MAYA_TOKEN_TTL_SECONDS": "5"})


def test_language_is_normalized() -> None:
    settings = load_settings({**BASE_ENV, "MAYA_LANGUAGE": "pt_br"})

    assert settings.maya.language == "pt-BR"
    assert settings.maya.language_code == "pt"


def test_relative_prompt_path_is_resolved_from_project_root() -> None:
    settings = load_settings({**BASE_ENV, "MAYA_PROMPT_PATH": "custom/prompt.md"})

    assert settings.maya.prompt_path == PROJECT_ROOT / "custom" / "prompt.md"


def test_absolute_prompt_path_is_preserved(tmp_path) -> None:
    prompt_path = tmp_path / "prompt.md"
    settings = load_settings({**BASE_ENV, "MAYA_PROMPT_PATH": str(prompt_path)})

    assert settings.maya.prompt_path == prompt_path


def test_hermes_key_is_required() -> None:
    with pytest.raises(ValueError, match="HERMES_API_KEY"):
        load_settings({**BASE_ENV, "HERMES_API_KEY": ""})


def test_hermes_base_url_is_validated() -> None:
    with pytest.raises(ValueError, match="HERMES_BASE_URL"):
        load_settings({**BASE_ENV, "HERMES_BASE_URL": "127.0.0.1:8642"})


def test_hermes_retries_are_validated() -> None:
    with pytest.raises(ValueError, match="HERMES_MAX_RETRIES"):
        load_settings({**BASE_ENV, "HERMES_MAX_RETRIES": "4"})


def test_hermes_timeout_is_validated() -> None:
    with pytest.raises(ValueError, match="HERMES_TIMEOUT_SECONDS"):
        load_settings({**BASE_ENV, "HERMES_TIMEOUT_SECONDS": "1"})


def test_hermes_approval_port_is_validated() -> None:
    with pytest.raises(ValueError, match="HERMES_APPROVAL_PORT"):
        load_settings({**BASE_ENV, "HERMES_APPROVAL_PORT": "70000"})


def test_hermes_stream_idle_timeout_is_validated() -> None:
    with pytest.raises(ValueError, match="HERMES_STREAM_IDLE_TIMEOUT_SECONDS"):
        load_settings({**BASE_ENV, "HERMES_STREAM_IDLE_TIMEOUT_SECONDS": "1"})


def test_hermes_background_turn_limit_is_validated() -> None:
    with pytest.raises(ValueError, match="HERMES_MAX_BACKGROUND_TURNS"):
        load_settings({**BASE_ENV, "HERMES_MAX_BACKGROUND_TURNS": "0"})


def test_hermes_approval_ttl_is_validated() -> None:
    with pytest.raises(ValueError, match="HERMES_APPROVAL_TTL_SECONDS"):
        load_settings({**BASE_ENV, "HERMES_APPROVAL_TTL_SECONDS": "5"})


def test_hermes_background_watch_can_be_disabled() -> None:
    settings = load_settings({**BASE_ENV, "HERMES_BACKGROUND_WATCH": "false"})

    assert settings.hermes.background_watch_enabled is False


def test_hermes_background_poll_is_validated() -> None:
    with pytest.raises(ValueError, match="HERMES_BACKGROUND_POLL_SECONDS"):
        load_settings({**BASE_ENV, "HERMES_BACKGROUND_POLL_SECONDS": "0.1"})


def test_hermes_background_max_wait_is_validated() -> None:
    with pytest.raises(ValueError, match="HERMES_BACKGROUND_MAX_WAIT_SECONDS"):
        load_settings({**BASE_ENV, "HERMES_BACKGROUND_MAX_WAIT_SECONDS": "10"})


def test_elevenlabs_key_is_required() -> None:
    with pytest.raises(ValueError, match="ELEVENLABS_API_KEY"):
        load_settings({**BASE_ENV, "ELEVENLABS_API_KEY": ""})


def test_elevenlabs_voice_is_required() -> None:
    with pytest.raises(ValueError, match="ELEVENLABS_VOICE_ID"):
        load_settings({**BASE_ENV, "ELEVENLABS_VOICE_ID": ""})


def test_endpointing_target_must_be_greater_than_minimum() -> None:
    with pytest.raises(ValueError, match="Endpointing delays"):
        load_settings(
            {
                **BASE_ENV,
                "MIN_ENDPOINTING_DELAY": "2.0",
                "MAX_ENDPOINTING_DELAY": "1.0",
            }
        )


def test_whisper_device_is_validated() -> None:
    with pytest.raises(ValueError, match="WHISPER_DEVICE"):
        load_settings({**BASE_ENV, "WHISPER_DEVICE": "gpu"})


def test_turn_detector_version_is_validated() -> None:
    with pytest.raises(ValueError, match="TURN_DETECTOR_VERSION"):
        load_settings({**BASE_ENV, "TURN_DETECTOR_VERSION": "v2"})


def test_whisper_beam_size_is_validated() -> None:
    with pytest.raises(ValueError, match="WHISPER_BEAM_SIZE"):
        load_settings({**BASE_ENV, "WHISPER_BEAM_SIZE": "11"})


def test_whisper_vad_filter_is_validated() -> None:
    with pytest.raises(ValueError, match="WHISPER_VAD_FILTER"):
        load_settings({**BASE_ENV, "WHISPER_VAD_FILTER": "sometimes"})


def test_whisper_hotwords_are_loaded() -> None:
    settings = load_settings({**BASE_ENV, "WHISPER_HOTWORDS": "Maya, Hermes"})

    assert settings.whisper.hotwords == "Maya, Hermes"
