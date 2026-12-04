# Maya - AI Voice Agent and Companion

<p align="center">
  <img width="150" height="150" alt="image"
       src="https://github.com/user-attachments/assets/6e8b07d9-30a4-4360-bc4d-407e2e310cd0">
</p>


Maya is the realtime voice layer. The brain — LLM, tools, memory, skills, and
cron — lives in [Hermes Agent](https://github.com/NousResearch/hermes-agent).
Maya handles VAD, STT, turn-taking, barge-in, and TTS; Hermes receives text and
streams text back.

```text
Voice -> Maya (VAD / faster-whisper / turn-taking)
          -> HermesLLM -> Hermes API Server /p/maya-voice/v1
                           -> DeepSeek + tools + memory + skills
         <- text stream -> ElevenLabs TTS -> Voice
```

Voice layer stack:

- Local, free STT with **faster-whisper** (`large-v3` by default)
- **ElevenLabs** TTS (`eleven_flash_v2_5`)
- Silero VAD + LiveKit multilingual multimodal turn detector
- **Hermes API Server** as the LLM and tool runner
- **DeepSeek** model configured in the Hermes profile
- Brazilian Portuguese by default, switchable to English via configuration
- Structured per-turn latency logging
- Local approval page for dangerous commands

## Structure

```text
maya/
├── pyproject.toml
├── .env.example
├── README.md
├── AGENTS.md
├── docker-compose.yml
├── run.sh
├── prompts/
│   └── maya.md              # voice-format + problem-solving contract (ephemeral)
├── frontend/                # React + Vite local UI (spike)
├── src/
│   └── maya_agent/
│       ├── __init__.py
│       ├── __main__.py
│       ├── agent.py
│       ├── approvals.py     # local approval page/CLI
│       ├── config.py
│       ├── constants.py
│       ├── instructions.py
│       ├── latency.py
│       ├── llm_hermes.py    # API server SSE adapter
│       ├── session.py
│       ├── stt_whisper.py
│       ├── tts_elevenlabs.py
│       ├── tui/             # terminal client (orb, transcript, tools)
│       │   ├── app.py       # LiveKit room client + keybindings
│       │   ├── audio.py     # microphone publishing + agent playback
│       │   ├── model.py     # event reducer for the UI state
│       │   ├── orb.py       # animated terminal orb
│       │   └── render.py    # rich layout
│       ├── ui_bridge.py     # LiveKit data channel + attributes
│       ├── voice_text.py    # strips links/markdown/code before TTS
│       └── ui_server.py     # token endpoint + static UI
└── tests/
```

## Prerequisites

- Python 3.11+ and [uv](https://docs.astral.sh/uv/)
- Hermes Agent installed (`hermes --version`)
- **ElevenLabs** key and voice
- **DeepSeek** key in the Hermes profile
- NVIDIA GPU recommended for `large-v3` (≈3 GB of VRAM in float16); Whisper runs
  on CUDA with automatic fallback to CPU
- Docker (optional, for a local LiveKit server) or the `livekit-server` binary

## Hermes: the `maya-voice` profile

Maya uses a separate Hermes profile. The Hermes `default` profile is already
named "Maya"; to avoid two Mayas, the voice profile is named `maya-voice`.

```bash
hermes profile create maya-voice --clone-from default --no-alias
hermes -p maya-voice config set stt.enabled false
hermes -p maya-voice config set voice.auto_tts false
hermes -p maya-voice config set platform_toolsets.api_server \
  '["web","browser","terminal","file","code_execution","vision","video","image_gen","video_gen","x_search","skills","todo","kanban","memory","context_engine","session_search","connections","clarify","delegation","cronjob","discord","discord_admin","computer_use","a2a","homeassistant","spotify"]'
hermes -p maya-voice config set platforms.api_server.tool_progress_events true
hermes -p maya-voice config set platforms.api_server.approval_events true
hermes -p maya-voice skills install official/finance/stocks --yes
```

Edit `~/.hermes/profiles/maya-voice/.env` and set:

```dotenv
API_SERVER_ENABLED=true
API_SERVER_KEY=a-strong-key
DEEPSEEK_API_KEY=...
```

The `maya-voice` profile uses the `deepseek-flash` model and the local terminal
backend. The profile's `SOUL.md` defines the persona and problem-solving
discipline; `prompts/maya.md` defines the spoken format and the operating
method.

Restart the gateway and check:

```bash
hermes gateway restart
curl -H "Authorization: Bearer $API_SERVER_KEY" \
  http://127.0.0.1:8642/p/maya-voice/v1/models
```

When the gateway serves several profiles (`gateway.multiplex_profiles: true`),
the API-server listener belongs to the `default` profile. Detached
`delegate_task` completions for Maya are delivered only if a default-bot route
names `maya-voice` as the receiver of its API chats. Add this to the **default**
profile's `~/.hermes/config.yaml` and restart the gateway:

```yaml
gateway:
  multiplex_profiles: true
  profile_routes:
    - name: maya-api-server
      platform: api_server
      profile: maya-voice
```

Without it, Hermes keeps the completion in `pending` (the log says
"Async completion held: the api_server bot of profile 'default' ... is not
connected") and the client never receives a delivery row.

The weather plugin (`hermes -p maya-voice plugins install weather`) is optional
and heavy: some paths require Rust. Without it, weather is resolved via web
search.

## Maya configuration

```bash
cp .env.example .env
```

Minimum:

```dotenv
HERMES_BASE_URL=http://127.0.0.1:8642/p/maya-voice/v1
HERMES_API_KEY=a-strong-key
HERMES_MODEL=hermes-agent
ELEVENLABS_API_KEY=...
ELEVENLABS_VOICE_ID=...
```

Maya does **not** need `DEEPSEEK_API_KEY`; it only talks to Hermes.

## Running

```bash
uv sync
uv run python -m livekit.agents download-files
./run.sh console
```

`run.sh` exposes the pip-installed CUDA libraries on `LD_LIBRARY_PATH`. Without
it, Whisper may fall back to CPU.

In the console, each turn produces a first-audio line followed by a breakdown
with the remaining stages:

```text
turn latency: end of speech -> first agent audio: 842 ms {"room": "...", "session_id": "...", "first_audio_ms": 842, "first_token_ms": 312, "stt_ms": 210, "tool_ack_ms": null, "tool_ms": null, "llm_duration_ms": 1480, "tts_ttfb_ms": 140}
turn breakdown: {"room": "...", "session_id": "...", "first_audio_ms": 842, "first_token_ms": 312, "stt_ms": 210, "transcription_ms": 210, "tool_ack_ms": null, "tool_ms": null, "llm_duration_ms": 1480, "tts_ttfb_ms": 140, "e2e_ms": 842, "playback_ms": 12}
```

## Local web UI (MVP)

The local React app has an orb that mirrors Maya's state (waiting, listening,
thinking, speaking, muted), a persistent transcript, inline tool cards with
command/status/duration, inline approvals, reconnection status, and a microphone
toggle (`M` shortcut). `Esc` cancels the current Hermes run
(`POST /v1/runs/{id}/stop`) and interrupts the local stream. Transcript text is
selectable; selecting it shows a **Copiar seleção** button, and `Ctrl+C` also
copies the selection. It uses LiveKit for audio and a data channel for state;
the Hermes API server remains the source of truth for tools, memory, and cron.

Each conversation has a stable id stored in `localStorage`; the room is
`MAYA_ROOM-<conversation_id>`. The token server creates the room, dispatches the
agent explicitly, and the UI loads previous messages from Hermes. “Nova
conversa” generates a new id and starts a clean room. The header theme toggle
switches between light and dark; the choice persists in `localStorage` and the
first run follows `prefers-color-scheme`. Images referenced by `MEDIA:` tags,
markdown URLs, or `[Image attached at: …]` hints render inline; local files are
served by `/api/media` from the Hermes profile `images`, `screenshots`, and
`cache` roots, and clicking a thumbnail opens a full-size lightbox.

```bash
docker compose up -d                 # LiveKit server
./run.sh ui                          # agent worker + UI token server
./run.sh tui                         # agent worker + terminal client
cd frontend && npm install && npm run dev
```

Open `http://localhost:5173`. To serve the built UI from the Python server
instead:

```bash
cd frontend && npm run build
uv run python -m maya_agent.ui_server
# http://127.0.0.1:8787
```

`./run.sh ui` starts the agent in `dev` mode and the UI server on
`127.0.0.1:8787`. The UI is local-only by design. Approvals can be resolved
inline; the local page at `http://127.0.0.1:8765/` remains as a fallback. The
tasks panel lists background turns and cron jobs, with pause/resume and run
actions.

## Local TUI

For a terminal-only client with the same orb, transcript, inline tools,
clarifications, approvals, background tasks and cron jobs as the web UI:

```bash
docker compose up -d
./run.sh tui
```

Instale o atalho global uma vez:

```bash
./scripts/install-command.sh   # cria ~/.local/bin/maya
maya                            # funciona de qualquer diretório
maya --help                     # lista os subcomandos
```

`./run.sh tui` starts the agent worker in `dev` mode and connects the TUI to a
LiveKit room as a normal client. Audio goes through the local microphone and
speakers (headphones avoid echo; the TUI does not apply browser-style echo
cancellation). The agent worker log is written to `~/.cache/maya/tui-agent.log`.

The TUI mirrors the desktop UI: expandable tool details (command, output,
error and duration), a tasks panel with background turns and cron jobs
(pause/resume/run), a health banner (Hermes/LiveKit/Docker), rotating thinking
words, new-conversation/reconnect controls, transcript scrollback and OSC 52
clipboard copy. Jobs and health are polled in the background like the web UI.

Keys:

- `m` — pause/resume the microphone.
- `1`–`9` — answer a clarify card; `0` skips, `r` opens free-text reply, and
  `Enter` confirms a multi-select.
- `y` / `s` / `a` / `n` — approve once, for the session, always, or deny.
- `t` — open/close the tasks panel (background + cron jobs).
- `j` / `k` or arrows — select a cron job when the tasks panel is open;
  `p` pauses/resumes it and `r` runs it now. `R` refreshes the job list.
- `d` — show/hide tool details (command and output).
- `[` / `]` — focus a tool call; its command/output are shown and `y` copies
  the focused tool output.
- `?` — help overlay with every shortcut; `Esc` closes it.
- `n` — start a new conversation; `c` reconnects after a dropped room.
- `H` — refresh the Hermes/LiveKit/Docker health status.
- `PgUp` / `PgDn` / arrows — scroll the transcript; `Home`/`End` jump to the
  top/bottom.
- `Y` — copy the last assistant message via OSC 52.
- `Esc` — interrupt Maya (stops the current speech/turn) and flushes local
  playback.
- `Ctrl+C` — quit.

The conversation id is stored in `~/.cache/maya/tui-conversation` so the same
Hermes transcript is resumed across runs. Override with
`MAYA_TUI_CONVERSATION=<id>` and the participant identity with
`MAYA_TUI_IDENTITY=<name>`. The TUI talks to Hermes directly for history,
clarify, approval, jobs and health, so it does not need the local web UI server.

## Desktop launcher (packaging test)

For a local desktop entry point:

```bash
./run.sh desktop
```

This opens Maya in a native Qt window, starts the UI server and agent worker,
starts Docker Desktop and the LiveKit container if needed, and stops the Maya
services when the window closes. Docker Desktop and the LiveKit container stay
running so the next launch is fast. To add it to the application menu:

```bash
./scripts/install-desktop.sh
```

The launcher still depends on Python/uv, Hermes, Docker and the ElevenLabs key.
It is not yet a fully standalone binary; bundling Python, Whisper models,
LiveKit and Hermes into one installer is a separate packaging step.

## How the integration works

- Maya sends only the user's **latest utterance** to Hermes.
- `X-Hermes-Session-Id` is fixed per LiveKit room name: each conversation maps
  to one Hermes transcript.
- `X-Hermes-Session-Key` scopes the user's long-term memory and is derived from
  the remote participant identity, falling back to `HERMES_SESSION_KEY`.
- Hermes owns the transcript, tools, and memory; Maya registers no local tools.
- `hermes.tool.progress` events become short progress phrases via
  `session.say(..., add_to_chat_ctx=False)`.
- `clarify` questions are read from `GET /v1/runs/{run_id}` and shown inline in
  the UI; answers are posted to `POST /v1/runs/{run_id}/clarify`.
- `approval.request` events open the local approval page
  (`http://127.0.0.1:8765/`) and trigger `notify-send`. Hermes Desktop remains the
  primary surface when it can see the run. The page requires a per-process token
  and same-origin POST, and pending approvals expire after
  `HERMES_APPROVAL_TTL_SECONDS` (default 300).
- A silent SSE stream (no events for `HERMES_STREAM_IDLE_TIMEOUT_SECONDS`, default
  60) is treated as a stalled connection.
- Interrupted turns keep running in Hermes; at most
  `HERMES_MAX_BACKGROUND_TURNS` (default 3) run at once, and the oldest is
  cancelled beyond that.
- Detached `delegate_task(background=true)` units do not produce a model wake
  turn. Hermes appends an `async_delegation_complete` delivery row to the
  transcript; Maya tracks the dispatched `delegation_id` and polls
  `GET /api/sessions/{id}/messages` for that row, then speaks the summarized
  result out of band (`HERMES_BACKGROUND_WATCH`, poll interval
  `HERMES_BACKGROUND_POLL_SECONDS`, give-up horizon
  `HERMES_BACKGROUND_MAX_WAIT_SECONDS`). The tasks panel shows the tracked units
  while they run.
- The streaming request has no total deadline: a long turn that keeps sending
  tool progress or SSE keepalives is not cut at `HERMES_TIMEOUT_SECONDS`. Only a
  genuinely silent stream is aborted, after `HERMES_STREAM_IDLE_TIMEOUT_SECONDS`.
  If the stream is lost anyway (idle timeout, network drop, user interrupt),
  Hermes keeps running the turn; Maya watches the transcript for the final
  assistant row (`finish_reason=stop`) and speaks that result when it lands. An
  explicit `Esc` is different: Maya posts `POST /v1/runs/{id}/stop` to cancel
  the run in Hermes, then interrupts the local stream without tracking it as a
  background turn.
- If Hermes is down, Maya speaks a short error and retries once.

## Local STT

The default is `large-v3`, the most accurate free multilingual Whisper model. On
first run it downloads ~3 GB from Hugging Face. Recommended configuration for
accuracy:

```dotenv
WHISPER_MODEL=large-v3
WHISPER_DEVICE=cuda
WHISPER_COMPUTE_TYPE=float16
WHISPER_BEAM_SIZE=5
WHISPER_VAD_FILTER=true
WHISPER_HOTWORDS=
```

- `WHISPER_BEAM_SIZE=5` substantially improves accuracy over greedy decoding. If
  latency becomes a problem, `large-v3-turbo` is faster with slightly lower
  accuracy.
- `WHISPER_VAD_FILTER=true` removes silence before transcribing.
- `WHISPER_HOTWORDS` accepts comma-separated names and terms to reduce errors on
  specific words (e.g. `Maya, Hermes, São Paulo`).
- Without a GPU, use `WHISPER_DEVICE=cpu` and `WHISPER_COMPUTE_TYPE=int8`; it is
  slower but still free.

## Mute shortcut

In `./run.sh console`, press **Ctrl+G** to pause Maya's listening. Press it again
to resume. Maya confirms with a short phrase ("Microphone paused." / "Go
ahead.").

`Ctrl+T` is still the LiveKit console shortcut for switching to text mode; it is
not the mute key and must not be used as `MAYA_MUTE_KEY`. `Ctrl+C` is still exit.

To choose another key, set `MAYA_MUTE_KEY` in `.env`:

```dotenv
MAYA_MUTE_KEY=ctrl+b
```

The shortcut works in the legacy LiveKit console. In `dev`/LiveKit room mode
there is no local keyboard reader; muting in that mode would need a separate
control channel.

## Tools

Maya registers no local tools. Hermes executes everything:

- terminal, files, code, browser, web, vision, memory, skills, cron,
  subagents, `computer_use`
- market/stocks via the official `finance/stocks` skill (Yahoo Finance)
- weather via web search (or the `weather` plugin, if enabled)

## Useful commands

```bash
./run.sh console                 # console with CUDA configured
./run.sh dev                     # dev mode connected to LiveKit
./run.sh ui                      # agent dev mode + local UI server
./run.sh tui                     # agent dev mode + terminal client
maya                             # same as ./run.sh tui, from anywhere
./run.sh desktop                 # native desktop window (starts services)
cd frontend && npm run dev       # UI dev server (http://localhost:5173)
uv run pytest                    # tests
uvx ruff check .                 # lint
```

## Tests

Tests do not load `.env`, download models, or make network calls. The Hermes
adapter is tested with a fake SSE transport.

## Troubleshooting

- `401` from Hermes: Maya's `HERMES_API_KEY` differs from the profile's
  `API_SERVER_KEY`.
- `404` from Hermes: check `HERMES_BASE_URL` and the `/p/maya-voice/v1` prefix.
- Approval does not appear: open `http://127.0.0.1:8765/`; check `notify-send`.
- Hermes slow: measure `first_token_ms` and `tool_ack_ms`; the profile uses
  `deepseek-flash` with reasoning disabled.
