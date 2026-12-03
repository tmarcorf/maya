#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ -x .venv/bin/python ]; then
  VENV_SITE=$(.venv/bin/python -c "import site; print(site.getsitepackages()[0])")
  if [ -d "$VENV_SITE/nvidia" ]; then
    NV_LIBS=$(find "$VENV_SITE/nvidia" -maxdepth 2 -type d -name lib -print | paste -sd: -)
    export LD_LIBRARY_PATH="${NV_LIBS}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  fi
fi

if [ "${1:-}" = "desktop" ]; then
  shift
  exec uv run --extra desktop python -m maya_agent.desktop "$@"
fi

if [ "${1:-}" = "ui" ]; then
  shift
  uv run python -m maya_agent.ui_server &
  UI_PID=$!
  trap 'kill "$UI_PID" 2>/dev/null || true' EXIT INT TERM
  uv run python -m maya_agent dev "$@"
  exit $?
fi

if [ "${1:-}" = "tui" ]; then
  shift
  LOG_DIR="$HOME/.cache/maya"
  mkdir -p "$LOG_DIR"
  uv run python -m maya_agent dev >>"$LOG_DIR/tui-agent.log" 2>&1 &
  AGENT_PID=$!
  trap 'kill "$AGENT_PID" 2>/dev/null || true' EXIT INT TERM
  uv run python -m maya_agent.tui "$@"
  exit $?
fi

exec uv run python -m maya_agent "$@"
