from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import shutil
import signal
import sys
import termios
import time
import tty
from pathlib import Path
from typing import Any
from uuid import uuid4

import aiohttp
from dotenv import load_dotenv
from livekit import rtc
from rich.console import Console
from rich.live import Live

from ..config import PROJECT_ROOT, AppSettings, load_settings
from ..constants import UI_DATA_TOPIC
from ..ui_server import (
    conversation_room,
    ensure_agent_dispatch,
    hermes_api_base,
    hermes_run_approval_url,
    hermes_run_clarify_url,
    livekit_http_url,
    mint_token,
    normalize_conversation_id,
    normalize_identity,
)
from .audio import AudioBus
from .history import parse_history
from .model import ApprovalItem, ClarifyItem, TuiState
from .render import render_screen, window_title
from .tasks import CronJob, HealthStatus, parse_jobs
from .toolmeta import tool_title

logger = logging.getLogger("maya.tui")

CONVERSATION_FILE = Path.home() / ".cache" / "maya" / "tui-conversation"
APPROVAL_KEYS = {"y": "once", "s": "session", "a": "always", "n": "deny"}
JOBS_POLL_SECONDS = 30.0
HEALTH_POLL_SECONDS = 25.0
SCROLL_STEP = 3
PAGE_STEP = 12


def _save_conversation_id(conversation_id: str) -> None:
    with contextlib.suppress(OSError):
        CONVERSATION_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONVERSATION_FILE.write_text(conversation_id, encoding="utf-8")


def _conversation_id(configured: str) -> str:
    raw = configured.strip()
    if raw:
        return normalize_conversation_id(raw)
    with contextlib.suppress(OSError):
        stored = CONVERSATION_FILE.read_text(encoding="utf-8").strip()
        if stored:
            return normalize_conversation_id(stored)
    value = uuid4().hex[:12]
    _save_conversation_id(value)
    return value


async def _probe(url: str, headers: dict[str, str] | None = None) -> str:
    timeout = aiohttp.ClientTimeout(total=2.5)
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(url, headers=headers) as response,
        ):
            return "ok" if response.status < 400 else f"http-{response.status}"
    except (aiohttp.ClientError, TimeoutError):
        return "down"


async def _docker_status() -> str:
    docker = shutil.which("docker")
    if docker is None:
        return "missing"
    try:
        process = await asyncio.create_subprocess_exec(
            docker,
            "info",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        code = await asyncio.wait_for(process.wait(), timeout=3.0)
        return "ok" if code == 0 else "down"
    except (TimeoutError, OSError):
        return "down"


class TuiApp:
    def __init__(self, settings: AppSettings, *, identity: str, conversation_id: str) -> None:
        self.settings = settings
        self.identity = identity
        self.conversation_id = conversation_id
        self.state = TuiState(orb="connecting", connection="connecting")
        self.console = Console()
        self.room: rtc.Room | None = None
        self.audio: AudioBus | None = None
        self.live: Live | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop = asyncio.Event()
        self._http: aiohttp.ClientSession | None = None
        self._pending_tracks: list[rtc.Track] = []
        self._subscribed: set[str] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._session_tasks: set[asyncio.Task[Any]] = set()
        self._generation = 0
        self._input_mode = "normal"
        self._buffer = ""
        self._fd: int | None = None
        self._term_attrs: list[Any] | None = None
        self._reader_installed = False
        self._got_event = False
        self._restarting = False
        self._last_title = ""

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._http = aiohttp.ClientSession()
        self._setup_terminal()
        self._install_reader()
        try:
            with Live(
                self._renderable(),
                console=self.console,
                screen=True,
                auto_refresh=False,
                transient=False,
            ) as live:
                self.live = live
                await self._start_session(self.conversation_id, clear=True)
                await self._main_loop()
        finally:
            await self._stop_session()
            self._restore_terminal()
            await self._cleanup()

    async def _start_session(self, conversation_id: str, *, clear: bool) -> None:
        assert self._loop is not None
        self._generation += 1
        generation = self._generation

        self.conversation_id = conversation_id
        _save_conversation_id(conversation_id)
        if clear:
            keep_tasks = self.state.tasks_open
            keep_details = self.state.details_open
            self.state = TuiState(
                orb="connecting",
                connection="connecting",
                tasks_open=keep_tasks,
                details_open=keep_details,
            )
        else:
            self.state.error = None
            self.state.set_connection("connecting")
        self._got_event = False
        self._pending_tracks.clear()
        self._subscribed.clear()

        room_name = conversation_room(self.settings, conversation_id)
        try:
            await ensure_agent_dispatch(self.settings, room_name, force=True)
            logger.info("dispatching Maya agent into %s", room_name)
            token = mint_token(self.settings, self.identity, room=room_name)
            room = rtc.Room(loop=self._loop)
            self.room = room
            self._register_room_events(room, generation)
            audio = AudioBus(self._loop)
            self.audio = audio
            await room.connect(self.settings.livekit.url, token)
            if generation != self._generation:
                with contextlib.suppress(Exception):
                    await room.disconnect()
                audio.close()
                return
            self.state.set_connection("connected")
            self._refresh()
            await audio.start(room)
            if audio.error:
                self.state.error = audio.error
            for track in list(self._pending_tracks):
                self._subscribe(track)
            self._pending_tracks.clear()
            await self._load_history(generation, room_name)
            if generation != self._generation:
                return
            self._spawn_session(self._agent_watchdog(generation, room_name))
            self._spawn_session(self._jobs_loop(generation))
            self._spawn_session(self._health_loop(generation))
            logger.info("connected to %s as %s", room_name, self.identity)
            self._refresh()
        except Exception as exc:
            logger.warning("TUI connection failed", exc_info=True)
            if generation == self._generation:
                self.state.error = f"Não foi possível conectar: {exc}"[:160]
                self.state.set_connection("disconnected")
                self._refresh()

    async def _stop_session(self) -> None:
        self._generation += 1
        for task in list(self._session_tasks):
            task.cancel()
        self._session_tasks.clear()
        audio = self.audio
        self.audio = None
        if audio is not None:
            audio.close()
        room = self.room
        self.room = None
        if room is not None:
            with contextlib.suppress(Exception):
                await room.disconnect()
        self._pending_tracks.clear()
        self._subscribed.clear()

    async def _restart(self, *, new_conversation: bool) -> None:
        if self._restarting:
            return
        self._restarting = True
        try:
            await self._restart_session(new_conversation=new_conversation)
        finally:
            self._restarting = False

    async def _restart_session(self, *, new_conversation: bool) -> None:
        await self._stop_session()
        if new_conversation:
            conversation_id = uuid4().hex[:12]
            _save_conversation_id(conversation_id)
        else:
            conversation_id = self.conversation_id
        keep_tasks = self.state.tasks_open
        keep_details = self.state.details_open
        self.state = TuiState(
            orb="connecting",
            connection="connecting",
            tasks_open=keep_tasks,
            details_open=keep_details,
        )
        self._refresh()
        await self._start_session(conversation_id, clear=False)

    def _register_room_events(self, room: rtc.Room, generation: int) -> None:
        room.on("data_received", lambda packet: self._on_data(generation, packet))
        room.on(
            "track_subscribed",
            lambda track, publication, participant: self._on_track_subscribed(
                generation, track, publication, participant
            ),
        )
        room.on(
            "connection_state_changed",
            lambda state: self._on_connection_state(generation, state),
        )
        room.on(
            "reconnecting",
            lambda: self._set_connection(generation, "reconnecting"),
        )
        room.on(
            "reconnected",
            lambda: self._set_connection(generation, "connected"),
        )
        room.on("disconnected", lambda *_: self._on_disconnected(generation))

    def _set_connection(self, generation: int, connection: str) -> None:
        if generation != self._generation:
            return
        self.state.set_connection(connection)  # type: ignore[arg-type]
        if connection == "reconnecting":
            self.state.orb = "connecting"
        elif connection == "disconnected":
            self.state.orb = "idle"

    def _on_data(self, generation: int, packet: rtc.DataPacket) -> None:
        if generation != self._generation:
            return
        if packet.topic and packet.topic != UI_DATA_TOPIC:
            return
        try:
            event = json.loads(packet.data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(event, dict) or event.get("type") == "set_mic":
            return
        if not self._got_event:
            self._got_event = True
            logger.info("first UI event: %s", event.get("type"))
        self.state.apply(event)

    def _on_track_subscribed(
        self,
        generation: int,
        track: rtc.Track,
        _publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ) -> None:
        if generation != self._generation:
            return
        if track.kind != rtc.TrackKind.KIND_AUDIO:
            return
        logger.info("audio track from %s", getattr(participant, "identity", "unknown"))
        if self.audio is None:
            self._pending_tracks.append(track)
            return
        self._subscribe(track)

    def _subscribe(self, track: rtc.Track) -> None:
        sid = getattr(track, "sid", "") or ""
        if sid and sid in self._subscribed:
            return
        if sid:
            self._subscribed.add(sid)
        if self.audio is not None:
            self.audio.subscribe(track)

    def _on_connection_state(self, generation: int, state: rtc.ConnectionState) -> None:
        mapping = {
            rtc.ConnectionState.CONN_CONNECTED: "connected",
            rtc.ConnectionState.CONN_RECONNECTING: "reconnecting",
            rtc.ConnectionState.CONN_DISCONNECTED: "disconnected",
        }
        connection = mapping.get(state)
        if connection:
            self._set_connection(generation, connection)

    def _on_disconnected(self, generation: int) -> None:
        if generation != self._generation:
            return
        self.state.set_connection("disconnected")
        self.state.orb = "idle"
        self.state.error = "A conexão com a sala caiu. Pressione c para reconectar."
        self._refresh()

    async def _load_history(self, generation: int, room_name: str) -> None:
        if self._http is None:
            return
        url = f"{hermes_api_base(self.settings)}/api/sessions/{room_name}/messages"
        headers = {"Authorization": f"Bearer {self.settings.hermes.api_key}"}
        try:
            async with self._http.get(url, headers=headers, params={"limit": "500"}) as response:
                if response.status >= 400:
                    return
                payload = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            logger.debug("cannot load Hermes history", exc_info=True)
            return
        if generation != self._generation:
            return
        rows = payload.get("data") if isinstance(payload, dict) else payload
        history = parse_history(rows)
        if not history:
            return
        existing = {
            (entry.role, entry.text)
            for entry in self.state.entries
            if entry.kind == "message" and entry.text
        }
        fresh = [
            entry
            for entry in history
            if entry.kind != "message" or (entry.role, entry.text) not in existing
        ]
        if fresh:
            self.state.entries[:0] = fresh
            self.state.bump()

    async def _agent_watchdog(self, generation: int, room_name: str) -> None:
        for attempt in range(2):
            await asyncio.sleep(15.0)
            if self._stop.is_set() or generation != self._generation:
                return
            if self._got_event or self.room is None:
                return
            agent_present = any(
                participant.identity.startswith("agent-")
                for participant in self.room.remote_participants.values()
            )
            if agent_present:
                return
            if attempt == 0:
                logger.warning("no agent in %s; retrying dispatch", room_name)
                try:
                    await ensure_agent_dispatch(self.settings, room_name, force=True)
                except Exception:
                    logger.warning("agent redispatch failed", exc_info=True)
            else:
                logger.warning("still no agent in %s", room_name)
                self.state.error = (
                    "Nenhum agente entrou na sala. Rode ./run.sh tui "
                    "(o worker precisa estar ativo)."
                )
                self._refresh()

    async def _jobs_loop(self, generation: int) -> None:
        while generation == self._generation and not self._stop.is_set():
            await self._refresh_jobs(generation)
            await asyncio.sleep(JOBS_POLL_SECONDS)

    async def _refresh_jobs(self, generation: int) -> None:
        if generation != self._generation or self._http is None:
            return
        self.state.set_jobs_loading(True)
        url = f"{hermes_api_base(self.settings)}/api/jobs"
        headers = {"Authorization": f"Bearer {self.settings.hermes.api_key}"}
        try:
            async with self._http.get(url, headers=headers) as response:
                if response.status >= 400:
                    raise RuntimeError(f"falha ao carregar cron jobs ({response.status})")
                payload = await response.json(content_type=None)
            if generation != self._generation:
                return
            self.state.set_jobs(parse_jobs(payload))
            self.state.set_jobs_error(None)
        except (aiohttp.ClientError, TimeoutError, ValueError, RuntimeError) as exc:
            if generation == self._generation:
                self.state.set_jobs_error(str(exc)[:160])
        finally:
            if generation == self._generation:
                self.state.set_jobs_loading(False)

    async def _run_job_action(self, generation: int, job: CronJob, action: str) -> None:
        if generation != self._generation or self._http is None:
            return
        self.state.set_job_busy(job.id)
        url = f"{hermes_api_base(self.settings)}/api/jobs/{job.id}/{action}"
        headers = {"Authorization": f"Bearer {self.settings.hermes.api_key}"}
        try:
            async with self._http.post(url, headers=headers) as response:
                if response.status >= 400:
                    raise RuntimeError(f"falha ao executar ação ({response.status})")
            await self._refresh_jobs(generation)
            if generation == self._generation:
                self.state.set_notice(f"cron {action}: {job.name}")
        except (aiohttp.ClientError, TimeoutError, RuntimeError) as exc:
            if generation == self._generation:
                self.state.set_jobs_error(str(exc)[:160])
        finally:
            if generation == self._generation:
                self.state.set_job_busy(None)

    async def _health_loop(self, generation: int) -> None:
        while generation == self._generation and not self._stop.is_set():
            await self._check_health(generation)
            await asyncio.sleep(HEALTH_POLL_SECONDS)

    async def _check_health(self, generation: int) -> None:
        if generation != self._generation:
            return
        hermes = await _probe(
            f"{self.settings.hermes.base_url}/health",
            headers={"Authorization": f"Bearer {self.settings.hermes.api_key}"},
        )
        livekit = await _probe(f"{livekit_http_url(self.settings.livekit.url).rstrip('/')}/")
        docker = "unknown"
        if livekit != "ok":
            docker = await _docker_status()
        if generation == self._generation:
            self.state.set_health(HealthStatus(hermes=hermes, livekit=livekit, docker=docker))

    async def _main_loop(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            if self.state.notice and now >= self.state.notice_until:
                self.state.notice = ""
                self.state.bump()
            title = window_title(self.state, now)
            if title != self._last_title:
                self.console.set_window_title(title)
                self._last_title = title
            self._refresh()
            await asyncio.sleep(0.09)

    def _renderable(self) -> Any:
        now = time.monotonic()
        levels = self.audio.levels if self.audio else []
        return render_screen(
            self.state,
            now,
            self.console,
            levels,
            input_mode=self._input_mode,
            buffer=self._buffer,
        )

    def _refresh(self) -> None:
        if self.live is not None:
            self.live.update(self._renderable(), refresh=True)

    def _setup_terminal(self) -> None:
        if not sys.stdin.isatty():
            return
        self._fd = sys.stdin.fileno()
        self._term_attrs = termios.tcgetattr(self._fd)
        tty.setcbreak(self._fd)
        with contextlib.suppress(ValueError, OSError):
            signal.signal(signal.SIGINT, self._on_sigint)

    def _install_reader(self) -> None:
        if self._loop is None or self._fd is None or self._reader_installed:
            return
        self._loop.add_reader(self._fd, self._on_key_ready)
        self._reader_installed = True

    def _restore_terminal(self) -> None:
        if self._loop is not None and self._fd is not None and self._reader_installed:
            with contextlib.suppress(Exception):
                self._loop.remove_reader(self._fd)
            self._reader_installed = False
        if self._fd is not None and self._term_attrs is not None:
            with contextlib.suppress(Exception):
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._term_attrs)
        with contextlib.suppress(ValueError, OSError):
            signal.signal(signal.SIGINT, signal.default_int_handler)

    def _on_sigint(self, *_args: Any) -> None:
        self._stop.set()

    def _on_key_ready(self) -> None:
        if self._fd is None:
            return
        try:
            data = os.read(self._fd, 32)
        except OSError:
            return
        if not data:
            self._stop.set()
            return
        if self._input_mode == "clarify":
            self._handle_clarify_text(data)
        else:
            self._handle_keys(data.decode("utf-8", "ignore"))

    def _handle_keys(self, text: str) -> None:
        index = 0
        while index < len(text):
            if text.startswith("\x1b[5~", index):
                self.state.scroll(PAGE_STEP)
                index += 4
                continue
            if text.startswith("\x1b[6~", index):
                self.state.scroll(-PAGE_STEP)
                index += 4
                continue
            if text.startswith("\x1b[A", index):
                self._arrow(-1)
                index += 3
                continue
            if text.startswith("\x1b[B", index):
                self._arrow(1)
                index += 3
                continue
            if text.startswith("\x1b[H", index) or text.startswith("\x1b[1~", index):
                self.state.scroll_top()
                index += 4 if text.startswith("\x1b[1~", index) else 3
                continue
            if text.startswith("\x1b[F", index) or text.startswith("\x1b[4~", index):
                self.state.scroll_bottom()
                index += 4 if text.startswith("\x1b[4~", index) else 3
                continue
            char = text[index]
            index += 1
            self._handle_char(char)

    def _arrow(self, delta: int) -> None:
        if self.state.tasks_open and self.state.jobs:
            self.state.move_job(delta)
        else:
            self.state.scroll(-SCROLL_STEP * delta)

    def _handle_char(self, char: str) -> None:
        if char == "\x03":
            self._stop.set()
            return
        if self.state.help_open and char in {"?", "\x1b"}:
            if char == "?":
                self.state.toggle_help()
            else:
                self.state.close_help()
            self._refresh()
            return
        if char == "m":
            self._spawn(self._toggle_mic())
            return
        if char == "?":
            self.state.toggle_help()
            return
        if char == "\x1b":
            self._spawn(self._interrupt())
            return
        if char == "q":
            self._stop.set()
            return

        clarify = self.state.pending_clarify()
        if clarify is not None and self._handle_clarify_key(clarify, char):
            return
        approval = self.state.pending_approval()
        if approval is not None:
            choice = APPROVAL_KEYS.get(char)
            if choice and choice in approval.choices:
                self._spawn(self._resolve_approval(approval, choice))
                return

        if char == "t":
            self.state.toggle_tasks()
            if self.state.tasks_open:
                self._spawn(self._refresh_jobs(self._generation))
            return
        if char == "d":
            self.state.toggle_details()
            return
        if char == "n":
            self._spawn(self._restart(new_conversation=True))
            return
        if char == "c" and self.state.connection != "connected":
            self._spawn(self._restart(new_conversation=False))
            return
        if char == "R":
            self._spawn(self._refresh_jobs(self._generation))
            return
        if char == "H":
            self._spawn(self._check_health(self._generation))
            return
        if char == "Y":
            self._copy_last_assistant()
            return
        if char == "[":
            self.state.focus_tool(-1)
            return
        if char == "]":
            self.state.focus_tool(1)
            return
        if char == "y":
            self._copy_focused_tool()
            return
        if self.state.tasks_open:
            self._handle_task_key(char)

    def _handle_task_key(self, char: str) -> None:
        if char in {"j", "k"}:
            self.state.move_job(1 if char == "j" else -1)
            return
        if char not in {"p", "r"} or not self.state.jobs:
            return
        job = self.state.jobs[self.state.selected_job]
        action = "run" if char == "r" else ("pause" if job.enabled else "resume")
        self._spawn(self._run_job_action(self._generation, job, action))

    def _handle_clarify_key(self, clarify: ClarifyItem, char: str) -> bool:
        if char == "r":
            self._input_mode = "clarify"
            self._buffer = ""
            self._refresh()
            return True
        if char == "\r" and clarify.multi_select:
            answer = json.dumps(clarify.selected, ensure_ascii=False)
            self._spawn(self._answer_clarify(clarify, answer))
            return True
        if not char.isdigit():
            return False
        number = int(char)
        if number == 0:
            self._spawn(self._answer_clarify(clarify, ""))
            return True
        if not 1 <= number <= len(clarify.choices):
            return False
        choice = clarify.choices[number - 1]
        if clarify.multi_select:
            if choice in clarify.selected:
                clarify.selected.remove(choice)
            else:
                clarify.selected.append(choice)
            self.state.bump()
            self._refresh()
        else:
            self._spawn(self._answer_clarify(clarify, choice))
        return True

    def _handle_clarify_text(self, data: bytes) -> None:
        for char in data.decode("utf-8", "ignore"):
            if char in {"\r", "\n"}:
                answer = self._buffer.strip()
                clarify = self.state.pending_clarify()
                self._input_mode = "normal"
                self._buffer = ""
                if clarify is not None and answer:
                    self._spawn(self._answer_clarify(clarify, answer))
                self._refresh()
                return
            if char == "\x1b":
                self._input_mode = "normal"
                self._buffer = ""
                self._refresh()
                return
            if char in {"\x7f", "\b"}:
                self._buffer = self._buffer[:-1]
            elif char == "\x07":
                self._spawn(self._toggle_mic())
            elif char.isprintable():
                self._buffer += char
        self._refresh()

    def _copy_focused_tool(self) -> None:
        tool = self.state.focused_tool_item()
        if tool is None:
            self.state.set_notice("nenhuma ferramenta em foco ([ ])")
            return
        text = tool.output or tool.label or tool_title(tool.tool, tool.label)
        self._copy_text(text)

    def _copy_last_assistant(self) -> None:
        for entry in reversed(self.state.entries):
            if entry.kind == "message" and entry.role == "assistant" and entry.text:
                self._copy_text(entry.text)
                return
        self.state.set_notice("nada para copiar")

    def _copy_text(self, text: str) -> None:
        if not sys.stdout.isatty():
            self.state.set_notice("clipboard indisponível")
            return
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        with contextlib.suppress(OSError):
            sys.stdout.write(f"\x1b]52;c;{payload}\x07")
            sys.stdout.flush()
            self.state.set_notice("copiado para o clipboard")

    async def _interrupt(self) -> None:
        if self.audio is not None:
            self.audio.flush()
        try:
            if self.room is None:
                raise RuntimeError("sala não conectada")
            payload = json.dumps({"v": 1, "type": "interrupt"}).encode("utf-8")
            await self.room.local_participant.publish_data(
                payload, reliable=True, topic=UI_DATA_TOPIC
            )
            self.state.set_notice("interrompido")
        except Exception as exc:
            self.state.error = f"Falha ao interromper: {exc}"[:160]
            logger.debug("cannot interrupt the agent", exc_info=True)
        self._refresh()

    async def _toggle_mic(self) -> None:
        enabled = not self.state.mic_on
        self.state.set_mic(enabled)
        if self.audio is not None:
            self.audio.set_mic_enabled(enabled)
        payload = json.dumps({"v": 1, "type": "set_mic", "enabled": enabled}).encode("utf-8")
        try:
            if self.room is None:
                raise RuntimeError("sala não conectada")
            await self.room.local_participant.publish_data(
                payload, reliable=True, topic=UI_DATA_TOPIC
            )
        except Exception as exc:
            self.state.error = f"Falha ao alternar microfone: {exc}"[:160]
            logger.debug("cannot publish microphone state", exc_info=True)
        self._refresh()

    async def _answer_clarify(self, clarify: ClarifyItem, answer: str) -> None:
        clarify.status = "resolving"
        self.state.bump()
        self._refresh()
        if self._http is None:
            return
        payload = {
            "request_id": clarify.request_id,
            "execution_generation": clarify.execution_generation,
            "answer": answer,
        }
        headers = {"Authorization": f"Bearer {self.settings.hermes.api_key}"}
        url = hermes_run_clarify_url(self.settings, clarify.run_id)
        try:
            async with self._http.post(url, json=payload, headers=headers) as response:
                if response.status >= 400:
                    clarify.status = "error"
                    clarify.error = (await response.text())[:200]
                else:
                    clarify.status = "resolved"
                    clarify.answer = answer
        except (aiohttp.ClientError, TimeoutError) as exc:
            clarify.status = "error"
            clarify.error = str(exc)[:200]
        self.state.bump()
        self._refresh()

    async def _resolve_approval(self, approval: ApprovalItem, choice: str) -> None:
        approval.status = "resolving"
        self.state.bump()
        self._refresh()
        if self._http is None:
            return
        payload: dict[str, Any] = {"choice": choice}
        if approval.request_id:
            payload["request_id"] = approval.request_id
        if approval.execution_generation is not None:
            payload["execution_generation"] = approval.execution_generation
        headers = {"Authorization": f"Bearer {self.settings.hermes.api_key}"}
        url = hermes_run_approval_url(self.settings, approval.run_id)
        try:
            async with self._http.post(url, json=payload, headers=headers) as response:
                if response.status >= 400:
                    approval.status = "error"
                    approval.error = (await response.text())[:200]
                else:
                    approval.status = "resolved"
                    approval.choice = choice
        except (aiohttp.ClientError, TimeoutError) as exc:
            approval.status = "error"
            approval.error = str(exc)[:200]
        self.state.bump()
        self._refresh()

    async def _cleanup(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        if self._http is not None:
            await self._http.close()
            self._http = None
        self._stop.set()

    def _spawn(self, coro: Any) -> None:
        if self._loop is None:
            return
        task = self._loop.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _spawn_session(self, coro: Any) -> None:
        if self._loop is None:
            return
        task = self._loop.create_task(coro)
        self._session_tasks.add(task)
        task.add_done_callback(self._session_tasks.discard)


def _configure_logging() -> None:
    log_dir = Path.home() / ".cache" / "maya"
    with contextlib.suppress(OSError):
        log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = []
    with contextlib.suppress(OSError):
        handlers.append(logging.FileHandler(log_dir / "tui.log", encoding="utf-8"))
    logging.basicConfig(
        level=logging.WARNING,
        handlers=handlers or [logging.NullHandler()],
        force=True,
    )
    logging.getLogger("maya.tui").setLevel(logging.INFO)


def main() -> None:
    _configure_logging()
    load_dotenv(PROJECT_ROOT / ".env")
    settings = load_settings(os.environ)
    identity = normalize_identity(settings.tui.identity)
    conversation_id = _conversation_id(settings.tui.conversation)
    logger.info("starting Maya TUI in room %s", conversation_room(settings, conversation_id))
    app = TuiApp(settings, identity=identity, conversation_id=conversation_id)
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        pass
    finally:
        app._restore_terminal()


if __name__ == "__main__":
    main()
