from __future__ import annotations

import math
from typing import NamedTuple

from rich.text import Text

from .model import OrbState

RGB = tuple[int, int, int]

_RAMP = " ░▒▓█"


class Palette(NamedTuple):
    primary: RGB
    secondary: RGB
    core: RGB


_PALETTES: dict[str, Palette] = {
    "idle": Palette((125, 211, 252), (148, 163, 184), (56, 189, 248)),
    "waiting": Palette((96, 165, 250), (148, 163, 184), (96, 165, 250)),
    "connecting": Palette((148, 163, 184), (125, 211, 252), (125, 211, 252)),
    "listening": Palette((94, 234, 212), (56, 189, 248), (45, 212, 191)),
    "thinking": Palette((251, 191, 36), (244, 114, 182), (251, 191, 36)),
    "speaking": Palette((196, 181, 253), (96, 165, 250), (167, 139, 250)),
    "muted": Palette((148, 163, 184), (100, 116, 139), (71, 85, 105)),
    "error": Palette((248, 113, 113), (251, 146, 60), (248, 113, 113)),
}

_SPEED = {"speaking": 2.6, "thinking": 1.4, "error": 4.0}
_AMPLITUDE = {"speaking": 0.085, "listening": 0.055, "error": 0.055}
_RING_WEIGHT = (1.0, 0.72, 0.46)
_RING_RADII = (0.48, 0.60, 0.72)
_CORE_RADIUS = 0.31
_THINKING_RINGS = 3
_THINKING_SPEED = 0.55
_THINKING_MAX_RADIUS = 1.05


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def _scale(color: RGB, factor: float) -> RGB:
    return (
        int(_clamp(color[0] * factor, 0, 255)),
        int(_clamp(color[1] * factor, 0, 255)),
        int(_clamp(color[2] * factor, 0, 255)),
    )


def _hex(color: RGB) -> str:
    return f"#{color[0]:02x}{color[1]:02x}{color[2]:02x}"


def _thinking_sample(time: float, distance: float, palette: Palette) -> tuple[float, RGB]:
    core_radius = _CORE_RADIUS + 0.02 * math.sin(time * 2.4)
    if distance <= core_radius:
        core = 0.55 + 0.45 * (1.0 - distance / core_radius)
        color = palette.core
    else:
        core = max(0.0, 1.0 - (distance - core_radius) / 0.07) * 0.5
        color = palette.core

    glow = 0.12 * math.exp(-((distance / 0.95) ** 2))
    if glow > core:
        color = _scale(palette.primary, 0.8)

    rings = 0.0
    for index in range(_THINKING_RINGS):
        phase = (time * _THINKING_SPEED + index / _THINKING_RINGS) % 1.0
        radius = phase * _THINKING_MAX_RADIUS
        fade = min(1.0, phase * 6.0) * (1.0 - phase) ** 0.9
        thickness = 0.045 + phase * 0.025
        ring = math.exp(-(((distance - radius) / thickness) ** 2)) * fade * 1.15
        if ring > 0:
            rings += ring
            if ring > core * 0.5:
                color = palette.primary if index % 2 == 0 else palette.secondary

    intensity = _clamp(core + rings + glow, 0.0, 1.0)
    return intensity, color


def _sample(
    state: str,
    time: float,
    distance: float,
    angle: float,
    palette: Palette,
) -> tuple[float, RGB]:
    if state == "thinking":
        return _thinking_sample(time, distance, palette)

    speed = _SPEED.get(state, 0.7)
    amplitude = _AMPLITUDE.get(state, 0.02)
    thickness = 0.062 if state == "speaking" else 0.04

    if distance <= _CORE_RADIUS:
        core = 0.55 + 0.45 * (1.0 - distance / _CORE_RADIUS)
        color = palette.core
    else:
        core = max(0.0, 1.0 - (distance - _CORE_RADIUS) / 0.07) * 0.5
        color = palette.core

    glow = 0.20 * math.exp(-((distance / 0.92) ** 2))
    if glow > core:
        color = _scale(palette.primary, 0.85)

    rings = 0.0
    for index, radius in enumerate(_RING_RADII):
        animated = radius + math.sin(time * speed + index * 0.9) * amplitude
        ring = math.exp(-(((distance - animated) / thickness) ** 2)) * _RING_WEIGHT[index]
        if ring > 0:
            rings += ring
            if ring > core * 0.6:
                color = palette.secondary if index == 1 else palette.primary

    intensity = _clamp(core + rings + glow, 0.0, 1.0)
    return intensity, color


def render_orb_lines(state: OrbState, time: float, width: int, height: int) -> list[Text]:
    width = max(6, width)
    height = max(4, height)
    palette = _PALETTES.get(state, _PALETTES["idle"])
    radius = min(width, height * 2) / 2
    center_x = (width - 1) / 2
    center_y = height - 1

    lines: list[Text] = []
    for row in range(height):
        line = Text(no_wrap=True)
        current_style: str | None = None
        run = ""
        for column in range(width):
            dx = column - center_x
            dy = row * 2 - center_y
            distance = math.hypot(dx, dy) / radius
            angle = math.atan2(dy, dx)
            intensity, color = _sample(state, time, distance, angle, palette)
            index = int(_clamp(intensity * (len(_RAMP) - 1) + 0.35, 0, len(_RAMP) - 1))
            char = _RAMP[index]
            if char == " ":
                if run:
                    line.append(run, style=current_style)
                    run = ""
                    current_style = None
                line.append(" ")
                continue
            brightness = 0.55 + intensity * 0.6
            style = _hex(_scale(color, brightness))
            if style == current_style:
                run += char
            else:
                if run:
                    line.append(run, style=current_style)
                run = char
                current_style = style
        if run:
            line.append(run, style=current_style)
        lines.append(line)
    return lines


PHASE_LABELS: dict[str, str] = {
    "idle": "ociosa",
    "waiting": "aguardando",
    "connecting": "conectando",
    "listening": "ouvindo",
    "thinking": "pensando",
    "speaking": "falando",
    "muted": "microfone pausado",
    "error": "erro",
}

PHASE_HINTS: dict[str, str] = {
    "idle": "Inicie uma conversa para falar com a Maya.",
    "waiting": "A sala está pronta, esperando o agente entrar.",
    "connecting": "Preparando o canal de voz…",
    "listening": "Pode falar. A Maya está escutando.",
    "thinking": "Processando seu pedido…",
    "speaking": "A Maya está respondendo.",
    "muted": "Ative o microfone para voltar a falar.",
    "error": "Tente novamente em instantes.",
}

PHASE_COLORS: dict[str, str] = {
    "idle": "bright_cyan",
    "waiting": "blue",
    "connecting": "grey62",
    "listening": "bright_cyan",
    "thinking": "yellow",
    "speaking": "medium_purple2",
    "muted": "grey62",
    "error": "red",
}
