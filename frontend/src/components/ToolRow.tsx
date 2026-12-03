import { useEffect, useState } from "react";

import { CopyButton } from "./CopyButton";
import { ImageGallery } from "./ImageGallery";
import { ToolIcon } from "./ToolIcon";
import { extractImages } from "../lib/images";
import { toolMeta, toolTitle } from "../lib/tool-meta";

export type ToolRowData = {
  id: string;
  tool: string;
  label?: string;
  status: "running" | "completed";
  durationMs?: number;
  approximate?: boolean;
  output?: string;
  error?: boolean;
};

function statusText(item: ToolRowData): string {
  if (item.status === "running") return "executando";
  if (item.error) return "falhou";
  if (!item.durationMs) return "concluída";
  return `${item.approximate ? "~" : ""}${item.durationMs} ms`;
}

function ToolRow({ item, forceOpen }: { item: ToolRowData; forceOpen?: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const meta = toolMeta(item.tool);
  const canExpand = Boolean(item.label?.trim() || item.output?.trim());
  const title = toolTitle(item.tool, item.label);
  const images = extractImages(`${item.label ?? ""}\n${item.output ?? ""}`);

  useEffect(() => {
    if (forceOpen !== undefined) setExpanded(forceOpen);
  }, [forceOpen]);

  return (
    <article
      className={`tool-row tone-${meta.tone} ${item.status} ${item.error ? "error" : ""}`}
    >
      <button
        type="button"
        className="tool-row-header"
        onClick={() => canExpand && setExpanded((value) => !value)}
        aria-expanded={canExpand ? expanded : undefined}
      >
        <span className={`tool-row-icon tone-${meta.tone}`}>
          {item.status === "running" ? (
            <span className="tool-row-spinner" aria-hidden="true" />
          ) : item.error ? (
            <span className="tool-row-alert" aria-hidden="true">
              !
            </span>
          ) : (
            <ToolIcon name={meta.icon} size="0.9rem" />
          )}
        </span>
        <span className="tool-row-body">
          <span className="tool-row-title">{title}</span>
          <span className="tool-row-meta">{item.tool}</span>
        </span>
        <span className={`tool-row-status ${item.error ? "error" : item.status}`}>
          {statusText(item)}
        </span>
        {canExpand && (
          <span className={`tool-row-chevron ${expanded ? "open" : ""}`} aria-hidden="true">
            ›
          </span>
        )}
      </button>
      {images.length > 0 && <ImageGallery images={images} />}
      {expanded && (item.label || item.output) && (
        <div className="tool-row-details">
          {item.label && (
            <div className="tool-row-detail-block">
              <div className="tool-row-detail-head">
                <span>comando</span>
                <CopyButton text={item.label} />
              </div>
              <pre className="tool-row-command">
                <span className="tool-row-prompt">$</span> {item.label}
              </pre>
            </div>
          )}
          {item.output && (
            <div className="tool-row-detail-block">
              <div className="tool-row-detail-head">
                <span>saída</span>
                <CopyButton text={item.output} />
              </div>
              <pre className="tool-row-output">{item.output}</pre>
            </div>
          )}
        </div>
      )}
    </article>
  );
}

export function ToolGroup({ tools }: { tools: ToolRowData[] }) {
  const [expanded, setExpanded] = useState(true);
  const [detailsOpen, setDetailsOpen] = useState(false);
  if (tools.length === 1) {
    return <ToolRow item={tools[0]} />;
  }
  const running = tools.filter((tool) => tool.status === "running").length;
  const failed = tools.filter((tool) => tool.error).length;
  const unique = new Set(tools.map((tool) => tool.tool)).size;
  return (
    <section className="tool-group">
      <div className="tool-group-head">
        <button
          type="button"
          className="tool-group-toggle"
          onClick={() => setExpanded((value) => !value)}
          aria-expanded={expanded}
        >
          <ToolIcon name="tools" size="0.85rem" className="tool-group-icon" />
          <span>
            {tools.length} {tools.length === 1 ? "chamada" : "chamadas"} · {unique}{" "}
            {unique === 1 ? "ferramenta" : "ferramentas"}
          </span>
          <span className="tool-group-status">
            {running > 0
              ? `${running} em execução`
              : failed > 0
                ? `${failed} com erro`
                : "concluídas"}
          </span>
          <span className={`tool-row-chevron ${expanded ? "open" : ""}`} aria-hidden="true">
            ›
          </span>
        </button>
        <button
          type="button"
          className="tool-group-expand"
          onClick={() => setDetailsOpen((value) => !value)}
        >
          {detailsOpen ? "Recolher" : "Expandir"}
        </button>
      </div>
      {expanded && (
        <div className="tool-group-rows">
          {tools.map((tool) => (
            <ToolRow key={tool.id} item={tool} forceOpen={detailsOpen} />
          ))}
        </div>
      )}
    </section>
  );
}
