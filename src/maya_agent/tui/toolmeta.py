from __future__ import annotations

from typing import NamedTuple


class ToolMeta(NamedTuple):
    icon: str
    verb: str


_TOOL_META: dict[str, ToolMeta] = {
    "browser_click": ToolMeta("◍", "Clicou"),
    "browser_fill": ToolMeta("◍", "Preencheu"),
    "browser_navigate": ToolMeta("◍", "Abriu"),
    "browser_snapshot": ToolMeta("◍", "Fotografou"),
    "browser_take_screenshot": ToolMeta("▦", "Capturou"),
    "browser_type": ToolMeta("◍", "Digitou"),
    "clarify": ToolMeta("?", "Perguntou"),
    "cronjob": ToolMeta("◷", "Agendou"),
    "edit_file": ToolMeta("✎", "Editou"),
    "execute_code": ToolMeta(">", "Executou"),
    "image_generate": ToolMeta("▦", "Gerou imagem"),
    "list_files": ToolMeta("▤", "Listou arquivos"),
    "memory": ToolMeta("◇", "Memória"),
    "patch": ToolMeta("✎", "Editou"),
    "read_file": ToolMeta("▤", "Leu"),
    "search_files": ToolMeta("⌕", "Buscou arquivos"),
    "session_search_recall": ToolMeta("⌕", "Buscou sessões"),
    "skill_view": ToolMeta("◇", "Consultou skill"),
    "terminal": ToolMeta(">", "Executou"),
    "todo": ToolMeta("◇", "Atualizou tarefas"),
    "vision_analyze": ToolMeta("◉", "Analisou imagem"),
    "web_extract": ToolMeta("◍", "Leu página"),
    "web_search": ToolMeta("⌕", "Buscou"),
    "write_file": ToolMeta("✎", "Escreveu"),
}


def _humanize(name: str) -> str:
    parts = [part for part in name.split("_") if part]
    if not parts:
        return "Ferramenta"
    return " ".join(part.capitalize() for part in parts)


def tool_meta(name: str) -> ToolMeta:
    return _TOOL_META.get(name) or ToolMeta("◆", _humanize(name))


def tool_title(name: str, label: str | None) -> str:
    meta = tool_meta(name)
    detail = (label or "").strip()
    return f"{meta.verb} {detail}" if detail else meta.verb
