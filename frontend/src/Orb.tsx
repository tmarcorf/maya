import { useEffect, useRef } from "react";

export type Theme = "light" | "dark";

export type OrbState =
  | "idle"
  | "waiting"
  | "listening"
  | "thinking"
  | "speaking"
  | "muted"
  | "error"
  | "connecting";

type Palette = {
  primary: string;
  secondary: string;
  core: string;
};

const PALETTE: Record<OrbState, Palette> = {
  idle: {
    primary: "rgba(125, 211, 252, 0.42)",
    secondary: "rgba(148, 163, 184, 0.28)",
    core: "rgba(56, 189, 248, 0.10)",
  },
  waiting: {
    primary: "rgba(96, 165, 250, 0.55)",
    secondary: "rgba(148, 163, 184, 0.30)",
    core: "rgba(96, 165, 250, 0.10)",
  },
  listening: {
    primary: "rgba(94, 234, 212, 0.72)",
    secondary: "rgba(56, 189, 248, 0.48)",
    core: "rgba(45, 212, 191, 0.14)",
  },
  thinking: {
    primary: "rgba(251, 191, 36, 0.68)",
    secondary: "rgba(244, 114, 182, 0.42)",
    core: "rgba(251, 191, 36, 0.10)",
  },
  speaking: {
    primary: "rgba(196, 181, 253, 0.85)",
    secondary: "rgba(96, 165, 250, 0.55)",
    core: "rgba(167, 139, 250, 0.16)",
  },
  muted: {
    primary: "rgba(148, 163, 184, 0.34)",
    secondary: "rgba(100, 116, 139, 0.24)",
    core: "rgba(71, 85, 105, 0.12)",
  },
  error: {
    primary: "rgba(248, 113, 113, 0.78)",
    secondary: "rgba(251, 146, 60, 0.45)",
    core: "rgba(248, 113, 113, 0.12)",
  },
  connecting: {
    primary: "rgba(148, 163, 184, 0.38)",
    secondary: "rgba(125, 211, 252, 0.30)",
    core: "rgba(125, 211, 252, 0.08)",
  },
};

const LIGHT_PALETTE: Record<OrbState, Palette> = {
  idle: {
    primary: "rgba(2, 132, 199, 0.55)",
    secondary: "rgba(100, 116, 139, 0.40)",
    core: "rgba(2, 132, 199, 0.10)",
  },
  waiting: {
    primary: "rgba(37, 99, 235, 0.62)",
    secondary: "rgba(100, 116, 139, 0.38)",
    core: "rgba(37, 99, 235, 0.10)",
  },
  listening: {
    primary: "rgba(13, 148, 136, 0.70)",
    secondary: "rgba(2, 132, 199, 0.50)",
    core: "rgba(13, 148, 136, 0.12)",
  },
  thinking: {
    primary: "rgba(217, 119, 6, 0.68)",
    secondary: "rgba(219, 39, 119, 0.42)",
    core: "rgba(217, 119, 6, 0.10)",
  },
  speaking: {
    primary: "rgba(124, 58, 237, 0.70)",
    secondary: "rgba(37, 99, 235, 0.50)",
    core: "rgba(124, 58, 237, 0.12)",
  },
  muted: {
    primary: "rgba(100, 116, 139, 0.40)",
    secondary: "rgba(148, 163, 184, 0.30)",
    core: "rgba(100, 116, 139, 0.08)",
  },
  error: {
    primary: "rgba(220, 38, 38, 0.70)",
    secondary: "rgba(234, 88, 12, 0.45)",
    core: "rgba(220, 38, 38, 0.10)",
  },
  connecting: {
    primary: "rgba(100, 116, 139, 0.40)",
    secondary: "rgba(2, 132, 199, 0.35)",
    core: "rgba(2, 132, 199, 0.08)",
  },
};

function drawRing(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  radius: number,
  state: OrbState,
  index: number,
  palette: Palette,
) {
  ctx.beginPath();
  if (state === "muted") {
    ctx.arc(cx, cy, radius, Math.PI * 0.18, Math.PI * 1.82);
  } else {
    ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  }
  ctx.lineWidth = state === "speaking" ? 3.5 : 2;
  ctx.strokeStyle = index === 1 ? palette.secondary : palette.primary;
  ctx.globalAlpha = 0.78 - index * 0.16;
  ctx.shadowBlur = state === "error" ? 26 : 18;
  ctx.shadowColor = palette.primary;
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.globalAlpha = 1;
  ctx.shadowBlur = 0;
}

function render(
  canvas: HTMLCanvasElement,
  state: OrbState,
  time: number,
  theme: Theme,
) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const width = canvas.clientWidth || 320;
  const height = canvas.clientHeight || 320;
  const cx = width / 2;
  const cy = height / 2;
  const base = Math.min(width, height) * 0.29;
  const palette = theme === "light" ? LIGHT_PALETTE[state] : PALETTE[state];

  ctx.clearRect(0, 0, width, height);
  ctx.save();
  ctx.globalCompositeOperation = theme === "light" ? "source-over" : "lighter";

  const glow = ctx.createRadialGradient(cx, cy, base * 0.08, cx, cy, base * 1.7);
  glow.addColorStop(0, palette.core);
  glow.addColorStop(0.55, palette.core);
  glow.addColorStop(1, "rgba(0, 0, 0, 0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, width, height);

  if (state === "thinking") {
    const rings = 3;
    for (let index = 0; index < rings; index += 1) {
      const phase = (time * 0.55 + index / rings) % 1;
      const radius = base * 0.05 + phase * base * 1.5;
      const fade = Math.min(1, phase * 6) * Math.pow(1 - phase, 0.9);
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.lineWidth = 2.2 + phase * 0.8;
      ctx.strokeStyle = index % 2 === 0 ? palette.primary : palette.secondary;
      ctx.globalAlpha = fade * 0.85;
      ctx.shadowBlur = 18;
      ctx.shadowColor = palette.primary;
      ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.shadowBlur = 0;
    }
  } else {
    const speed = state === "speaking" ? 2.6 : state === "error" ? 4 : 0.7;
    const amplitude =
      state === "speaking" ? 9 : state === "listening" ? 5 : state === "error" ? 5 : 1.6;

    for (let index = 0; index < 3; index += 1) {
      const phase = time * speed + index * 0.85;
      const radius = base * (1 + index * 0.13) + Math.sin(phase) * amplitude;
      drawRing(ctx, cx, cy, radius, state, index, palette);
    }
  }

  const coreRadius =
    state === "thinking" ? base * (0.56 + Math.sin(time * 2.4) * 0.025) : base * 0.56;
  ctx.beginPath();
  ctx.arc(cx, cy, coreRadius, 0, Math.PI * 2);
  ctx.fillStyle = palette.core;
  ctx.fill();

  if (state === "muted") {
    ctx.beginPath();
    ctx.moveTo(cx - base * 0.62, cy - base * 0.62);
    ctx.lineTo(cx + base * 0.62, cy + base * 0.62);
    ctx.strokeStyle = palette.primary;
    ctx.lineWidth = 2.5;
    ctx.stroke();
  }

  ctx.restore();
}

export function Orb({ state, theme }: { state: OrbState; theme: Theme }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let frame = 0;
    const start = performance.now();

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const width = canvas.clientWidth || 320;
      const height = canvas.clientHeight || 320;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      const ctx = canvas.getContext("2d");
      ctx?.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();

    const tick = (now: number) => {
      const time = reduceMotion ? 0 : (now - start) / 1000;
      render(canvas, state, time, theme);
      if (!reduceMotion) {
        frame = requestAnimationFrame(tick);
      }
    };

    tick(start);

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [state, theme]);

  return <canvas ref={canvasRef} className="orb-canvas" aria-hidden="true" />;
}
