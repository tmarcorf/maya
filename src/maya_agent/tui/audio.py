from __future__ import annotations

import asyncio
import collections
import contextlib
import logging
import math
import queue
import threading
from typing import Any

import numpy as np
import sounddevice as sd
from livekit import rtc

logger = logging.getLogger("maya.tui.audio")

SAMPLE_RATE = 24000
FRAME_SAMPLES = 480
SPEAKER_QUEUE_FRAMES = 200
LEVEL_HISTORY = 48
DB_FLOOR = -55.0


class AudioBus:
    """Full-duplex audio for the TUI: microphone publishing and agent playback."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._source: rtc.AudioSource | None = None
        self._mic_stream: sd.InputStream | None = None
        self._out_stream: sd.OutputStream | None = None
        self._mic_queue: asyncio.Queue[rtc.AudioFrame] = asyncio.Queue(maxsize=50)
        self._speaker_queue: queue.Queue[bytes] = queue.Queue(maxsize=SPEAKER_QUEUE_FRAMES)
        self._pending = bytearray()
        self._pending_lock = threading.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._mic_enabled = True
        self._closed = False
        self.error: str | None = None
        self.level = 0.0
        self._levels: collections.deque[float] = collections.deque(
            [0.0] * LEVEL_HISTORY, maxlen=LEVEL_HISTORY
        )

    @property
    def mic_enabled(self) -> bool:
        return self._mic_enabled

    @property
    def levels(self) -> list[float]:
        return list(self._levels)

    async def start(self, room: rtc.Room) -> None:
        try:
            self._source = rtc.AudioSource(SAMPLE_RATE, 1)
            track = rtc.LocalAudioTrack.create_audio_track("microphone", self._source)
            options = rtc.TrackPublishOptions()
            options.source = rtc.TrackSource.SOURCE_MICROPHONE
            await room.local_participant.publish_track(track, options)
        except Exception as exc:
            logger.warning("cannot publish TUI microphone", exc_info=True)
            self.error = f"Microfone indisponível: {exc}"

        self._start_input()
        self._start_output()
        self._spawn(self._pump_microphone())

    def _start_input(self) -> None:
        try:
            self._mic_stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=FRAME_SAMPLES,
                callback=self._on_microphone,
            )
            self._mic_stream.start()
        except Exception as exc:
            logger.warning("cannot open microphone", exc_info=True)
            self.error = f"Microfone indisponível: {exc}"
            self._mic_stream = None

    def _start_output(self) -> None:
        try:
            self._out_stream = sd.OutputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=FRAME_SAMPLES,
                callback=self._on_speaker,
            )
            self._out_stream.start()
        except Exception as exc:
            logger.warning("cannot open speaker", exc_info=True)
            self.error = f"Saída de áudio indisponível: {exc}"
            self._out_stream = None

    def set_mic_enabled(self, enabled: bool) -> None:
        self._mic_enabled = enabled
        if not enabled:
            self.level = 0.0

    def subscribe(self, track: rtc.Track) -> None:
        stream = rtc.AudioStream(track, sample_rate=SAMPLE_RATE, num_channels=1)
        self._spawn(self._pump_remote(stream))

    def flush(self) -> None:
        while True:
            try:
                self._speaker_queue.get_nowait()
            except queue.Empty:
                break
        with self._pending_lock:
            self._pending.clear()

    def close(self) -> None:
        self._closed = True
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        for stream in (self._mic_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    logger.debug("failed to close audio stream", exc_info=True)
        self._mic_stream = None
        self._out_stream = None
        source = self._source
        self._source = None
        if source is not None:
            with contextlib.suppress(RuntimeError):
                self._loop.create_task(source.aclose())

    def _on_microphone(
        self,
        indata: np.ndarray,
        frames: int,
        _time_info: Any,
        _status: Any,
    ) -> None:
        if not self._mic_enabled or self._source is None:
            self._levels.append(0.0)
            self.level = 0.0
            return
        samples = indata[:, 0]
        rms = float(np.sqrt(np.mean(np.square(samples.astype(np.float32)))))
        dbfs = 20.0 * math.log10(max(rms, 1e-6) / 32768.0)
        target = min(1.0, max(0.0, (dbfs - DB_FLOOR) / -DB_FLOOR))
        self._levels.append(target)
        if target > self.level:
            self.level = target
        else:
            self.level = self.level * 0.85 + target * 0.15
        frame = rtc.AudioFrame(
            data=samples.tobytes(),
            sample_rate=SAMPLE_RATE,
            num_channels=1,
            samples_per_channel=frames,
        )
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(self._queue_microphone, frame)

    def _queue_microphone(self, frame: rtc.AudioFrame) -> None:
        try:
            self._mic_queue.put_nowait(frame)
        except asyncio.QueueFull:
            try:
                self._mic_queue.get_nowait()
                self._mic_queue.put_nowait(frame)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

    async def _pump_microphone(self) -> None:
        while not self._closed:
            frame = await self._mic_queue.get()
            source = self._source
            if source is None:
                continue
            try:
                await source.capture_frame(frame)
            except Exception:
                logger.debug("failed to publish microphone frame", exc_info=True)
                return

    async def _pump_remote(self, stream: rtc.AudioStream) -> None:
        try:
            async for event in stream:
                with contextlib.suppress(queue.Full):
                    self._speaker_queue.put_nowait(bytes(event.frame.data))
        except Exception:
            logger.debug("remote audio stream ended", exc_info=True)
        finally:
            try:
                await stream.aclose()
            except Exception:
                logger.debug("failed to close remote audio stream", exc_info=True)

    def _on_speaker(
        self,
        outdata: np.ndarray,
        frames: int,
        _time_info: Any,
        _status: Any,
    ) -> None:
        needed = frames * 2
        with self._pending_lock:
            while len(self._pending) < needed:
                try:
                    self._pending.extend(self._speaker_queue.get_nowait())
                except queue.Empty:
                    break
            if len(self._pending) >= needed:
                chunk = bytes(self._pending[:needed])
                del self._pending[:needed]
            else:
                chunk = b""
        if chunk:
            outdata[:, 0] = np.frombuffer(chunk, dtype=np.int16)
        else:
            outdata.fill(0)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
