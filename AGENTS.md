# Maya

Maya is the realtime voice layer for the Hermes Agent. The stack is fixed:
faster-whisper `large-v3` (local STT, free), LiveKit turn-taking/VAD, ElevenLabs (TTS), and the
Hermes API Server as the LLM/tool runner. Hermes owns the transcript, memory,
tools, skills, and cron; Maya owns only audio I/O and the voice turn loop.
DeepSeek is configured inside the Hermes profile, not inside Maya. Do not add
provider selectors or factories until a second adapter for the same capability
exists.

## Commands

```bash
uv sync
uv run python -m livekit.agents download-files
./run.sh console
./run.sh dev
./run.sh ui
./run.sh tui
./run.sh desktop
cd frontend && npm install && npm run dev
uv run pytest
uvx ruff check .
./scripts/install-command.sh   # installs ~/.local/bin/maya
```

`run.sh` sets `LD_LIBRARY_PATH` from the pip-installed NVIDIA wheels before
starting Python. Use it for anything that loads faster-whisper on CUDA.

## Layout

- `src/maya_agent/config.py`: immutable settings grouped by capability.
  `load_settings(env)` is pure; `.env` loading happens in `agent.main()`.
- `src/maya_agent/agent.py`: composition root only. Creates `AgentServer`,
  registers prewarm and the RTC session, and sends the greeting.
- `src/maya_agent/session.py`: builds `Agent`, `AgentSession`, and turn
  handling from settings. Wires `HermesLLM` progress/approval events.
- `src/maya_agent/llm_hermes.py`: the only LLM adapter. Streams SSE from the
  Hermes API server, sends only the latest user turn, sets
  `X-Hermes-Session-Id`/`X-Hermes-Session-Key`, polls the run status for
  `clarify` prompts that the SSE stream does not forward, and reads the session
  transcript for live tool output after each tool completes. After a turn it
  also reads the persisted final assistant row: Hermes strips `MEDIA:` tags from
  the display stream, so the stored row is what carries image references to the
  UI.
- `src/maya_agent/background_watcher.py`: tracks detached
  `delegate_task(background=true)` dispatches and polls the Hermes session
  transcript for their `async_delegation_complete` delivery rows, then speaks a
  short summary out of band. It also follows a foreground turn whose SSE stream
  was lost (idle timeout or interrupt) until its final assistant row
  (`finish_reason=stop`) lands. Hermes intentionally runs no model wake turn for
  stateless API sessions, so the client owns this step. `llm_hermes.py` also
  tracks `terminal(background=true)` processes from tool results (including the
  `process_manage` exit/status rows) for the tasks panel, and reconciles recent
  transcript rows on connect.
- `src/maya_agent/approvals.py`: local approval page and `notify-send` fallback
  for `approval.request` events. Posts decisions to
  `/v1/runs/{run_id}/approval`. Resolution requires a per-process token and a
  same-origin POST; stale requests expire via `HERMES_APPROVAL_TTL_SECONDS`.
- `src/maya_agent/stt_whisper.py`: `WhisperSTT` protocol adapter plus
  `FasterWhisperTranscriber` (model cache, CUDA fallback, inference lock,
  beam search, VAD filter, hotwords). The model is prewarmed during process
  setup so the first turn does not pay the load cost.
- `src/maya_agent/tts_elevenlabs.py`: ElevenLabs adapter.
- `src/maya_agent/voice_text.py`: streaming sanitizer that strips URLs, links,
  markdown, code, paths, IDs and other text that sounds bad aloud before the
  chunks reach TTS. Raw text is still sent to the UI transcript.
- `src/maya_agent/instructions.py`: voice prompt loading and language directive.
- `src/maya_agent/hotkeys.py`: console mute shortcut. Patches the legacy
  LiveKit `readkey` loop and toggles `session.input.set_audio_enabled(...)`.
- `src/maya_agent/latency.py`: structured turn latency logging from session and
  LLM events.
- `src/maya_agent/ui_bridge.py`: publishes ephemeral state, streamed assistant
  text, inline tool, approval and clarify events to the local web UI over a
  LiveKit data channel and participant attributes. Replays pending clarify
  prompts when a participant connects and handles `set_mic` from the browser.
- `src/maya_agent/tui/`: terminal client (orb, transcript, expandable tool
  details, clarify, approvals, background tasks, cron jobs, health banner).
  It joins LiveKit as a client, consumes the same `UIBridge` data-channel
  events as the web UI, publishes microphone audio and plays the agent track
  through `sounddevice`, and posts clarify/approval/job decisions straight to
  Hermes.
- `src/maya_agent/ui_server.py`: local-only `aiohttp` server that mints LiveKit
  tokens, dispatches the `maya` agent, serves the built frontend, proxies Hermes
  history/approvals, serves image files under the Hermes profile `images`,
  `screenshots`, and `cache` roots, and exposes a health endpoint. Never expose
  the Hermes or ElevenLabs keys to the browser.
- `src/maya_agent/desktop.py`: native window launcher (pywebview/Qt). Starts
  Docker Desktop if the daemon is down, brings up the LiveKit container with
  `docker compose up -d`, runs the UI server and agent worker, and stops the Maya
  processes when the window closes (Docker/LiveKit stay up). It is a packaging
  test, not a standalone bundle.
- `frontend/`: React + Vite local UI (orb, transcript, inline tools/approvals).
- `packaging/` and `scripts/install-desktop.sh`: icon and desktop-entry install.
- `prompts/maya.md`: ephemeral voice-format and problem-solving contract,
  resolved through `MAYA_PROMPT_PATH`. The persona lives in the Hermes
  profile's `SOUL.md`.

## Hermes profile

- Profile id: `maya-voice`. The default Hermes profile already has the display
  name "Maya", so the voice profile uses a distinct id.
- API endpoint: `http://127.0.0.1:8642/p/maya-voice/v1`.
- `API_SERVER_ENABLED=true` and a per-profile `API_SERVER_KEY` in
  `~/.hermes/profiles/maya-voice/.env`.
- `platform_toolsets.api_server` lists every Hermes toolset except `stt`/`tts`
  (Maya owns audio); `terminal.backend` is `local`; `agent.reasoning_effort` is
  `"none"` for latency.
- Hermes STT/TTS are disabled (`stt.enabled: false`, `voice.auto_tts: false`).
- Market/stocks use the official `finance/stocks` skill. Weather uses web search
  unless the optional `weather` plugin is enabled (it needs Rust).
- Restart after profile changes: `hermes gateway restart`.

## Invariants

- Do not fork Hermes. Configure the profile and upgrade with `hermes update`.
- Maya sends only the **latest** user utterance plus a fixed per-room
  `X-Hermes-Session-Id` and a per-user `X-Hermes-Session-Key`. Do not resend the
  LiveKit chat history; Hermes loads its own transcript from `state.db`.
- Hermes owns tools, memory, skills, and the transcript. Maya registers no
  local function tools.
- There is no direct DeepSeek (or other provider) LLM adapter in Maya. The only
  LLM path is `HermesLLM`.
- Tool progress is spoken out of band with
  `session.say(..., add_to_chat_ctx=False)`; it must not enter the transcript.
- Detached `delegate_task` results arrive as transcript delivery rows, not as a
  model turn. Maya must keep the `delegation_id` and poll
  `GET /api/sessions/{id}/messages` while the unit runs. Under
  `gateway.multiplex_profiles`, the default profile needs a
  `gateway.profile_routes` entry (`platform: api_server`, `profile:
  maya-voice`) or Hermes holds the completion in `pending` forever.
- `Ctrl+G` (configurable via `MAYA_MUTE_KEY`) toggles the console microphone by
  calling `session.input.set_audio_enabled(...)`. The confirmation speech also
  stays out of the chat context.
- STT defaults to `large-v3` on CUDA/float16 with `beam_size=5`, VAD filtering,
  and optional `WHISPER_HOTWORDS`. It is local and free. `large-v3-turbo` is the
  faster alternative; do not switch to a cloud STT without a deliberate decision.
- Dangerous commands stay approval-gated. Hermes Desktop is the primary approval
  surface; `approvals.py` is the headless fallback. Never disable approvals for
  unattended voice runs.
- Interrupted turns keep running in Hermes in the background, capped by
  `HERMES_MAX_BACKGROUND_TURNS`; the oldest is cancelled beyond the cap. An
  explicit cancel (Esc in the local UI/TUI) marks the turn as stopped, posts
  `POST /v1/runs/{id}/stop`, and interrupts the local stream, so the turn does
  not become a background task. A silent SSE stream is aborted after
  `HERMES_STREAM_IDLE_TIMEOUT_SECONDS`. The streaming HTTP request has no total
  deadline (only per-read idle + connect timeouts), so a healthy long turn with
  SSE keepalives is not cut at `HERMES_TIMEOUT_SECONDS`. When the stream is lost
  anyway, the watcher polls the transcript for the turn's final assistant row and
  speaks it.
- The local web UI and TUI are clients only: audio and ephemeral state travel
  through LiveKit, while Hermes remains the source of truth for transcript,
  tools and memory. The TUI must not get a separate agent path or LLM adapter.
  Never expose Hermes/ElevenLabs keys to the browser; mint short-lived
  LiveKit tokens in `ui_server.py`. Each conversation has a stable id in
  `localStorage`; the token server creates `MAYA_ROOM-<id>` and explicitly
  dispatches the `maya` agent. The UI loads history and resolves approvals
  through the UI server proxy.
- If Hermes is down, speak a short error and retry once. Do not fall back to a
  direct LLM.
- `.env` is gitignored and must stay out of commits.
- Tests must not load `.env`, download models, or make network calls. Inject a
  fake SSE transport/stream for `HermesLLM` tests.
- Keep one concrete adapter per capability. Add a factory/union only when a second
  adapter exists.

## Adding a provider later

- New LLM/model/tool provider: configure it in the Hermes profile, not in Maya.
  Maya only needs a new voice I/O adapter if a second STT or TTS provider exists.
- New voice I/O adapter: add a settings group in `config.py`, a builder module
  next to the current adapter, wire it in `session.py`, and update `.env.example`,
  README, and tests.
