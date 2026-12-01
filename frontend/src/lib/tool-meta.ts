export type ToolTone = "terminal" | "web" | "file" | "agent" | "image" | "neutral";

export type ToolMeta = {
  icon: string;
  tone: ToolTone;
  verb: string;
};

const TOOL_META: Record<string, ToolMeta> = {
  browser_click: { icon: "globe", tone: "web", verb: "Clicou" },
  browser_fill: { icon: "globe", tone: "web", verb: "Preencheu" },
  browser_navigate: { icon: "globe", tone: "web", verb: "Abriu" },
  browser_snapshot: { icon: "globe", tone: "web", verb: "Fotografou" },
  browser_take_screenshot: { icon: "file-media", tone: "image", verb: "Capturou" },
  browser_type: { icon: "globe", tone: "web", verb: "Digitou" },
  clarify: { icon: "question", tone: "agent", verb: "Perguntou" },
  cronjob: { icon: "watch", tone: "agent", verb: "Agendou" },
  edit_file: { icon: "edit", tone: "file", verb: "Editou" },
  execute_code: { icon: "terminal", tone: "terminal", verb: "Executou" },
  image_generate: { icon: "file-media", tone: "image", verb: "Gerou imagem" },
  list_files: { icon: "files", tone: "file", verb: "Listou arquivos" },
  memory: { icon: "brain", tone: "agent", verb: "Memória" },
  patch: { icon: "edit", tone: "file", verb: "Editou" },
  read_file: { icon: "file", tone: "file", verb: "Leu" },
  search_files: { icon: "search", tone: "file", verb: "Buscou arquivos" },
  session_search_recall: { icon: "search", tone: "agent", verb: "Buscou sessões" },
  skill_view: { icon: "tools", tone: "agent", verb: "Consultou skill" },
  terminal: { icon: "terminal", tone: "terminal", verb: "Executou" },
  todo: { icon: "tools", tone: "agent", verb: "Atualizou tarefas" },
  vision_analyze: { icon: "eye", tone: "image", verb: "Analisou imagem" },
  web_extract: { icon: "globe", tone: "web", verb: "Leu página" },
  web_search: { icon: "search", tone: "web", verb: "Buscou" },
  write_file: { icon: "edit", tone: "file", verb: "Escreveu" },
};

function humanize(name: string): string {
  return name
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function toolMeta(name: string): ToolMeta {
  return (
    TOOL_META[name] ?? {
      icon: "tools",
      tone: "neutral",
      verb: humanize(name) || "Ferramenta",
    }
  );
}

export function toolTitle(name: string, label?: string): string {
  const meta = toolMeta(name);
  const detail = label?.trim();
  return detail ? `${meta.verb} ${detail}` : meta.verb;
}
