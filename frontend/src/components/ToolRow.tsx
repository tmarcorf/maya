import { useState } from "react";

import { ToolIcon } from "./ToolIcon";
import { toolMeta, toolTitle } from "../lib/tool-meta";

export type ToolRowData = {
  id: string;
  tool: string;
  label?: string;
  status: "running" | "completed";
  durationMs?: number;
};

function statusText(status: ToolRowData["status"], durationMs?: number): string {
  if (status === "running") return "executando";
  return durationMs ? `${durationMs} ms` : "concluída";
}

function ToolRow({ item }: { item: ToolRowData }) {
  const [expanded, setExpanded] = useState(false);
  const meta = toolMeta(item.tool);
  const canExpand = Boolean(item.label?.trim());
  const title = toolTitle(item.tool, item.label);

  return (
    <article className={`tool-row tone-${meta.tone} ${item.status}`}>
      <button
        type="button"
        className="tool-row-header"
        onClick={() => canExpand && setExpanded((value) => !value)}
        aria-expanded={canExpand ? expanded : undefined}
      >
        <span className={`tool-row-icon tone-${meta.tone}`}>
          <ToolIcon name={meta.icon} size="0.9rem" />
        </span>
        <span className="tool-row-body">
          <span className="tool-row-title">{title}</span>
          <span className="tool-row-meta">{item.tool}</span>
        </span>
        <span className={`tool-row-status ${item.status}`}>
          {item.status === "running" ? (
            <span className="tool-row-spinner" aria-hidden="true" />
          ) : (
            <span className="tool-row-dot" aria-hidden="true" />
          )}
          {statusText(item.status, item.durationMs)}
        </span>
        {canExpand && (
          <span className={`tool-row-chevron ${expanded ? "open" : ""}`} aria-hidden="true">
            ›
          </span>
        )}
      </button>
      {expanded && item.label && (
        <pre className="tool-row-command">
          <span className="tool-row-prompt">$</span> {item.label}
        </pre>
      )}
    </article>
  );
}

export function ToolGroup({ tools }: { tools: ToolRowData[] }) {
  const [expanded, setExpanded] = useState(true);
  if (tools.length === 1) {
    return <ToolRow item={tools[0]} />;
  }
  const running = tools.filter((tool) => tool.status === "running").length;
  return (
    <section className="tool-group">
      <button
        type="button"
        className="tool-group-head"
        onClick={() => setExpanded((value) => !value)}
        aria-expanded={expanded}
      >
        <ToolIcon name="tools" size="0.85rem" className="tool-group-icon" />
        <span>{tools.length} ferramentas</span>
        <span className="tool-group-status">
          {running > 0 ? `${running} em execução` : "concluídas"}
        </span>
        <span className={`tool-row-chevron ${expanded ? "open" : ""}`} aria-hidden="true">
          ›
        </span>
      </button>
      {expanded && (
        <div className="tool-group-rows">
          {tools.map((tool) => (
            <ToolRow key={tool.id} item={tool} />
          ))}
        </div>
      )}
    </section>
  );
}
