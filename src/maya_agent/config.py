from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PROJECT_ROOT = Path(__file__).resolve().parents[2]

LANGUAGE_NAMES = {
    "pt": "Brazilian Portuguese",
    "en": "English",
}


@dataclass(frozen=True, slots=True)
class MayaSettings:
    language: str
    prompt_path: Path
    timezone: str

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
class WebSearchSettings:
    enabled: bool
    api_key: str
    max_results: int
    timeout_seconds: float
    cache_ttl_minutes: int


@dataclass(frozen=True, slots=True)
class WebExtractSettings:
    enabled: bool
    max_urls: int
    max_chars: int
    timeout_seconds: float
    cache_ttl_minutes: int


@dataclass(frozen=True, slots=True)
class AppsSettings:
    enabled: bool
    launch_timeout_seconds: float


@dataclass(frozen=True, slots=True)
class AppSettings:
    maya: MayaSettings
    whisper: WhisperSettings
    hermes: HermesSettings
    elevenlabs: ElevenLabsSettings
    turn: TurnSettings
    web_search: WebSearchSettings
    web_extract: WebExtractSettings
    apps: AppsSettings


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

    return HermesSettings(
        base_url=base_url,
        api_key=_require(_env(env, "HERMES_API_KEY"), "HERMES_API_KEY"),
        model=_env(env, "HERMES_MODEL", "hermes-agent") or "hermes-agent",
        session_key=_env(env, "HERMES_SESSION_KEY", "maya-user") or "maya-user",
        max_retries=max_retries,
        timeout_seconds=timeout_seconds,
        approval_enabled=_env_bool(env, "HERMES_APPROVAL_ENABLED", True),
        approval_port=approval_port,
    )


def _load_elevenlabs_settings(env: Mapping[str, str]) -> ElevenLabsSettings:
    return ElevenLabsSettings(
        api_key=_require(_env(env, "ELEVENLABS_API_KEY"), "ELEVENLABS_API_KEY"),
        voice_id=_require(_env(env, "ELEVENLABS_VOICE_ID"), "ELEVENLABS_VOICE_ID"),
        model_id=_env(env, "ELEVENLABS_MODEL_ID", "eleven_flash_v2_5"),
    )


def _load_web_search_settings(env: Mapping[str, str]) -> WebSearchSettings:
    enabled = _env_bool(env, "WEB_SEARCH_ENABLED", False)
    max_results = _env_int(env, "WEB_SEARCH_MAX_RESULTS", 3)
    if not 1 <= max_results <= 10:
        raise ValueError("WEB_SEARCH_MAX_RESULTS must be between 1 and 10")

    timeout_seconds = _env_float(env, "WEB_SEARCH_TIMEOUT_SECONDS", 8.0)
    if not 2 <= timeout_seconds <= 30:
        raise ValueError("WEB_SEARCH_TIMEOUT_SECONDS must be between 2 and 30")

    cache_ttl_minutes = _env_int(env, "WEB_SEARCH_CACHE_TTL_MINUTES", 10)
    if not 0 <= cache_ttl_minutes <= 1440:
        raise ValueError("WEB_SEARCH_CACHE_TTL_MINUTES must be between 0 and 1440")

    return WebSearchSettings(
        enabled=enabled,
        api_key=_env(env, "TAVILY_API_KEY"),
        max_results=max_results,
        timeout_seconds=timeout_seconds,
        cache_ttl_minutes=cache_ttl_minutes,
    )


def _load_web_extract_settings(env: Mapping[str, str]) -> WebExtractSettings:
    enabled = _env_bool(env, "WEB_EXTRACT_ENABLED", True)
    max_urls = _env_int(env, "WEB_EXTRACT_MAX_URLS", 2)
    if not 1 <= max_urls <= 5:
        raise ValueError("WEB_EXTRACT_MAX_URLS must be between 1 and 5")

    max_chars = _env_int(env, "WEB_EXTRACT_MAX_CHARS", 6000)
    if not 500 <= max_chars <= 15000:
        raise ValueError("WEB_EXTRACT_MAX_CHARS must be between 500 and 15000")

    timeout_seconds = _env_float(env, "WEB_EXTRACT_TIMEOUT_SECONDS", 8.0)
    if not 2 <= timeout_seconds <= 30:
        raise ValueError("WEB_EXTRACT_TIMEOUT_SECONDS must be between 2 and 30")

    cache_ttl_minutes = _env_int(env, "WEB_EXTRACT_CACHE_TTL_MINUTES", 10)
    if not 0 <= cache_ttl_minutes <= 1440:
        raise ValueError("WEB_EXTRACT_CACHE_TTL_MINUTES must be between 0 and 1440")

    return WebExtractSettings(
        enabled=enabled,
        max_urls=max_urls,
        max_chars=max_chars,
        timeout_seconds=timeout_seconds,
        cache_ttl_minutes=cache_ttl_minutes,
    )


def _load_timezone(raw: str) -> str:
    try:
        ZoneInfo(raw)
    except ZoneInfoNotFoundError:
        raise ValueError(f"MAYA_TIMEZONE is not a valid IANA timezone: {raw}") from None
    return raw


def _load_apps_settings(env: Mapping[str, str]) -> AppsSettings:
    enabled = _env_bool(env, "APPS_ENABLED", False)
    launch_timeout_seconds = _env_float(env, "APPS_LAUNCH_TIMEOUT_SECONDS", 5.0)
    if not 1 <= launch_timeout_seconds <= 15:
        raise ValueError("APPS_LAUNCH_TIMEOUT_SECONDS must be between 1 and 15")

    return AppsSettings(
        enabled=enabled,
        launch_timeout_seconds=launch_timeout_seconds,
    )


def load_settings(env: Mapping[str, str] | None = None) -> AppSettings:
    source = os.environ if env is None else env
    language = _normalize_language(_env(source, "MAYA_LANGUAGE", "pt-BR") or "pt-BR")
    prompt_path = _resolve_prompt_path(
        _env(source, "MAYA_PROMPT_PATH", "prompts/maya.md") or "prompts/maya.md"
    )
    timezone = _load_timezone(
        _env(source, "MAYA_TIMEZONE", "America/Sao_Paulo") or "America/Sao_Paulo"
    )

    return AppSettings(
        maya=MayaSettings(language=language, prompt_path=prompt_path, timezone=timezone),
        whisper=_load_whisper_settings(source),
        hermes=_load_hermes_settings(source),
        elevenlabs=_load_elevenlabs_settings(source),
        turn=_load_turn_settings(source),
        web_search=_load_web_search_settings(source),
        web_extract=_load_web_extract_settings(source),
        apps=_load_apps_settings(source),
    )
