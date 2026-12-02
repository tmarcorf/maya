from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .constants import DEFAULT_ROOM

PROJECT_ROOT = Path(__file__).resolve().parents[2]

LANGUAGE_NAMES = {
    "pt": "Brazilian Portuguese",
    "en": "English",
}


@dataclass(frozen=True, slots=True)
class MayaSettings:
    language: str
    prompt_path: Path

    @property
    def language_code(self) -> str:
        return self.language.split("-")[0].lower()

    @property
    def language_name(self) -> str:
        return LANGUAGE_NAMES.get(self.language_code, self.language)


@dataclass(frozen=True, slots=True)
class WhisperSettings:
    model: str
    device: str
    compute_type: str
    beam_size: int
    vad_filter: bool
    hotwords: str


@dataclass(frozen=True, slots=True)
class HermesSettings:
    base_url: str
    api_key: str
    model: str
    session_key: str
    max_retries: int
    timeout_seconds: float
    approval_enabled: bool
    approval_port: int
    stream_idle_timeout_seconds: float = 60.0
    max_background_turns: int = 3
    approval_ttl_seconds: float = 300.0
    background_watch_enabled: bool = True
    background_poll_seconds: float = 2.0
    background_max_wait_seconds: float = 3600.0


@dataclass(frozen=True, slots=True)
class ElevenLabsSettings:
    api_key: str
    voice_id: str
    model_id: str


@dataclass(frozen=True, slots=True)
class TurnSettings:
    detector_version: str
    endpointing_mode: str
    min_endpointing_delay: float
    max_endpointing_delay: float
    min_interruption_duration: float


@dataclass(frozen=True, slots=True)
class LiveKitSettings:
    url: str
    api_key: str
    api_secret: str
    room: str
    token_ttl_seconds: int


@dataclass(frozen=True, slots=True)
class UISettings:
    host: str
    port: int


@dataclass(frozen=True, slots=True)
class TuiSettings:
    identity: str
    conversation: str


@dataclass(frozen=True, slots=True)
class AppSettings:
    maya: MayaSettings
    whisper: WhisperSettings
    hermes: HermesSettings
    elevenlabs: ElevenLabsSettings
    turn: TurnSettings
    livekit: LiveKitSettings
    ui: UISettings
    tui: TuiSettings


def _env(env: Mapping[str, str], name: str, default: str = "") -> str:
    return (env.get(name) or default).strip()


def _env_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _env(env, name)
    return float(raw) if raw else default


def _env_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = _env(env, name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None


def _env_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = _env(env, name)
    if not raw:
        return default
    normalized = raw.lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean")


def _require(value: str, name: str) -> str:
    if not value:
        raise ValueError(f"{name} is required")
    return value


def _normalize_language(value: str) -> str:
    parts = value.replace("_", "-").split("-")
    if len(parts) == 1:
        return parts[0].lower()
    return f"{parts[0].lower()}-{parts[1].upper()}"


def _resolve_prompt_path(raw: str) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def _load_turn_settings(env: Mapping[str, str]) -> TurnSettings:
    detector_version = _env(env, "TURN_DETECTOR_VERSION", "v1-mini")
    if detector_version not in {"v1", "v1-mini"}:
        raise ValueError("TURN_DETECTOR_VERSION must be 'v1' or 'v1-mini'")

    endpointing_mode = _env(env, "ENDPOINTING_MODE", "fixed").lower()
    if endpointing_mode not in {"fixed", "dynamic"}:
        raise ValueError("ENDPOINTING_MODE must be 'fixed' or 'dynamic'")

    min_endpointing_delay = _env_float(env, "MIN_ENDPOINTING_DELAY", 0.3)
    max_endpointing_delay = _env_float(env, "MAX_ENDPOINTING_DELAY", 2.5)
    if min_endpointing_delay < 0 or max_endpointing_delay <= min_endpointing_delay:
        raise ValueError(
            "Endpointing delays must satisfy 0 <= MIN_ENDPOINTING_DELAY < MAX_ENDPOINTING_DELAY"
        )

    min_interruption_duration = _env_float(env, "MIN_INTERRUPTION_DURATION", 0.4)
    if min_interruption_duration < 0:
        raise ValueError("MIN_INTERRUPTION_DURATION must be >= 0")

    return TurnSettings(
        detector_version=detector_version,
        endpointing_mode=endpointing_mode,
        min_endpointing_delay=min_endpointing_delay,
        max_endpointing_delay=max_endpointing_delay,
        min_interruption_duration=min_interruption_duration,
    )


def _load_whisper_settings(env: Mapping[str, str]) -> WhisperSettings:
    device = _env(env, "WHISPER_DEVICE", "auto").lower()
    if device not in {"auto", "cpu", "cuda"}:
        raise ValueError("WHISPER_DEVICE must be 'auto', 'cpu' or 'cuda'")

    beam_size = _env_int(env, "WHISPER_BEAM_SIZE", 5)
    if not 1 <= beam_size <= 10:
        raise ValueError("WHISPER_BEAM_SIZE must be between 1 and 10")

    return WhisperSettings(
        model=_env(env, "WHISPER_MODEL", "large-v3"),
        device=device,
        compute_type=_env(env, "WHISPER_COMPUTE_TYPE", "default").lower(),
        beam_size=beam_size,
        vad_filter=_env_bool(env, "WHISPER_VAD_FILTER", True),
        hotwords=_env(env, "WHISPER_HOTWORDS", ""),
    )


def _load_hermes_settings(env: Mapping[str, str]) -> HermesSettings:
    base_url = (
        _env(env, "HERMES_BASE_URL", "http://127.0.0.1:8642/p/maya-voice/v1")
        or "http://127.0.0.1:8642/p/maya-voice/v1"
    ).rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("HERMES_BASE_URL must start with http:// or https://")

    max_retries = _env_int(env, "HERMES_MAX_RETRIES", 1)
    if not 0 <= max_retries <= 3:
        raise ValueError("HERMES_MAX_RETRIES must be between 0 and 3")

    timeout_seconds = _env_float(env, "HERMES_TIMEOUT_SECONDS", 180.0)
    if not 5 <= timeout_seconds <= 600:
        raise ValueError("HERMES_TIMEOUT_SECONDS must be between 5 and 600")

    approval_port = _env_int(env, "HERMES_APPROVAL_PORT", 8765)
    if not 0 <= approval_port <= 65535:
        raise ValueError("HERMES_APPROVAL_PORT must be between 0 and 65535")

    stream_idle_timeout_seconds = _env_float(env, "HERMES_STREAM_IDLE_TIMEOUT_SECONDS", 60.0)
    if not 5 <= stream_idle_timeout_seconds <= 600:
        raise ValueError("HERMES_STREAM_IDLE_TIMEOUT_SECONDS must be between 5 and 600")

    max_background_turns = _env_int(env, "HERMES_MAX_BACKGROUND_TURNS", 3)
    if not 1 <= max_background_turns <= 10:
        raise ValueError("HERMES_MAX_BACKGROUND_TURNS must be between 1 and 10")

    approval_ttl_seconds = _env_float(env, "HERMES_APPROVAL_TTL_SECONDS", 300.0)
    if not 10 <= approval_ttl_seconds <= 3600:
        raise ValueError("HERMES_APPROVAL_TTL_SECONDS must be between 10 and 3600")

    background_poll_seconds = _env_float(env, "HERMES_BACKGROUND_POLL_SECONDS", 2.0)
    if not 0.25 <= background_poll_seconds <= 30:
        raise ValueError("HERMES_BACKGROUND_POLL_SECONDS must be between 0.25 and 30")

    background_max_wait_seconds = _env_float(
        env, "HERMES_BACKGROUND_MAX_WAIT_SECONDS", 3600.0
    )
    if not 30 <= background_max_wait_seconds <= 21600:
        raise ValueError(
            "HERMES_BACKGROUND_MAX_WAIT_SECONDS must be between 30 and 21600"
        )

    return HermesSettings(
        base_url=base_url,
        api_key=_require(_env(env, "HERMES_API_KEY"), "HERMES_API_KEY"),
        model=_env(env, "HERMES_MODEL", "hermes-agent") or "hermes-agent",
        session_key=_env(env, "HERMES_SESSION_KEY", "maya-user") or "maya-user",
        max_retries=max_retries,
        timeout_seconds=timeout_seconds,
        approval_enabled=_env_bool(env, "HERMES_APPROVAL_ENABLED", True),
        approval_port=approval_port,
        stream_idle_timeout_seconds=stream_idle_timeout_seconds,
        max_background_turns=max_background_turns,
        approval_ttl_seconds=approval_ttl_seconds,
        background_watch_enabled=_env_bool(env, "HERMES_BACKGROUND_WATCH", True),
        background_poll_seconds=background_poll_seconds,
        background_max_wait_seconds=background_max_wait_seconds,
    )


def _load_elevenlabs_settings(env: Mapping[str, str]) -> ElevenLabsSettings:
    return ElevenLabsSettings(
        api_key=_require(_env(env, "ELEVENLABS_API_KEY"), "ELEVENLABS_API_KEY"),
        voice_id=_require(_env(env, "ELEVENLABS_VOICE_ID"), "ELEVENLABS_VOICE_ID"),
        model_id=_env(env, "ELEVENLABS_MODEL_ID", "eleven_flash_v2_5"),
    )


def _load_livekit_settings(env: Mapping[str, str]) -> LiveKitSettings:
    token_ttl_seconds = _env_int(env, "MAYA_TOKEN_TTL_SECONDS", 3600)
    if not 60 <= token_ttl_seconds <= 86400:
        raise ValueError("MAYA_TOKEN_TTL_SECONDS must be between 60 and 86400")

    return LiveKitSettings(
        url=_env(env, "LIVEKIT_URL", "ws://127.0.0.1:7880") or "ws://127.0.0.1:7880",
        api_key=_env(env, "LIVEKIT_API_KEY", "devkey") or "devkey",
        api_secret=_env(env, "LIVEKIT_API_SECRET", "secret") or "secret",
        room=_env(env, "MAYA_ROOM", DEFAULT_ROOM) or DEFAULT_ROOM,
        token_ttl_seconds=token_ttl_seconds,
    )


def _load_ui_settings(env: Mapping[str, str]) -> UISettings:
    port = _env_int(env, "MAYA_UI_PORT", 8787)
    if not 1 <= port <= 65535:
        raise ValueError("MAYA_UI_PORT must be between 1 and 65535")

    return UISettings(
        host=_env(env, "MAYA_UI_HOST", "127.0.0.1") or "127.0.0.1",
        port=port,
    )


def _load_tui_settings(env: Mapping[str, str]) -> TuiSettings:
    return TuiSettings(
        identity=_env(env, "MAYA_TUI_IDENTITY", "maya-tui") or "maya-tui",
        conversation=_env(env, "MAYA_TUI_CONVERSATION", ""),
    )


def load_settings(env: Mapping[str, str] | None = None) -> AppSettings:
    source = os.environ if env is None else env
    language = _normalize_language(_env(source, "MAYA_LANGUAGE", "pt-BR") or "pt-BR")
    prompt_path = _resolve_prompt_path(
        _env(source, "MAYA_PROMPT_PATH", "prompts/maya.md") or "prompts/maya.md"
    )

    return AppSettings(
        maya=MayaSettings(language=language, prompt_path=prompt_path),
        whisper=_load_whisper_settings(source),
        hermes=_load_hermes_settings(source),
        elevenlabs=_load_elevenlabs_settings(source),
        turn=_load_turn_settings(source),
        livekit=_load_livekit_settings(source),
        ui=_load_ui_settings(source),
        tui=_load_tui_settings(source),
    )
