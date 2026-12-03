#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
TARGET="$BIN_DIR/maya"

mkdir -p "$BIN_DIR"
cat > "$TARGET" <<EOF
#!/usr/bin/env bash
set -euo pipefail
cd "$ROOT"
if [ "\$#" -eq 0 ]; then
  exec ./run.sh tui
fi
case "\$1" in
  -h|--help)
    cat <<'USAGE'
Uso: maya [comando]
  maya            inicia o cliente TUI (worker + TUI)
  maya client     inicia só o cliente TUI (worker já rodando)
  maya console    modo console local
  maya ui         worker + servidor da UI web
  maya desktop    janela desktop
  maya dev        worker em modo dev
USAGE
    exit 0
    ;;
  client)
    shift
    exec uv run python -m maya_agent.tui "\$@"
    ;;
  tui|console|ui|desktop|dev|start)
    exec ./run.sh "\$@"
    ;;
  *)
    exec ./run.sh tui "\$@"
    ;;
esac
EOF
chmod +x "$TARGET"
echo "Installed $TARGET"

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "Adicione $BIN_DIR ao PATH para usar 'maya'." ;;
esac
