from __future__ import annotations

import asyncio
import math

import numpy as np

from maya_agent.tui.audio import AudioBus


def _feed(bus: AudioBus, amplitude: int) -> float:
    samples = np.arange(480)
    data = (amplitude * np.sin(2 * math.pi * 440 * samples / 24000)).astype(np.int16)
    bus._on_microphone(data.reshape(-1, 1), 480, None, None)
    return bus.levels[-1]


def test_microphone_level_reacts_to_amplitude() -> None:
    loop = asyncio.new_event_loop()
    try:
        bus = AudioBus(loop)
        bus._source = object()
        bus._mic_enabled = True

        quiet = _feed(bus, 100)
        medium = _feed(bus, 2000)
        loud = _feed(bus, 20000)

        assert quiet < medium < loud
        assert len(bus.levels) == 48
        assert 0.0 <= quiet <= 1.0
        assert loud > 0.7
    finally:
        loop.close()


def test_microphone_level_drops_when_muted() -> None:
    loop = asyncio.new_event_loop()
    try:
        bus = AudioBus(loop)
        bus._source = object()
        bus._mic_enabled = True
        _feed(bus, 20000)
        assert bus.level > 0.5

        bus._mic_enabled = False
        _feed(bus, 20000)
        assert bus.level == 0.0
        assert bus.levels[-1] == 0.0
    finally:
        loop.close()
