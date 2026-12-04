import { useEffect, useRef, useState } from "react";
import type { RefObject } from "react";

import { copyText } from "../lib/clipboard";

type PositionedSelection = {
  text: string;
  top: number;
  left: number;
};

type CopyStatus = "idle" | "copied" | "failed";

export function SelectionCopy<T extends HTMLElement>({
  containerRef,
}: {
  containerRef: RefObject<T | null>;
}) {
  const [selection, setSelection] = useState<PositionedSelection | null>(null);
  const [status, setStatus] = useState<CopyStatus>("idle");
  const timerRef = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    },
    [],
  );

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const update = () => {
      const current = window.getSelection();
      if (!current || current.isCollapsed || current.rangeCount === 0) {
        setSelection(null);
        return;
      }
      const text = current.toString().trim();
      if (!text) {
        setSelection(null);
        return;
      }
      const range = current.getRangeAt(0);
      if (!container.contains(range.commonAncestorContainer)) {
        setSelection(null);
        return;
      }
      const rect = range.getBoundingClientRect();
      if (!rect || rect.bottom < 0 || rect.top > window.innerHeight) {
        setSelection(null);
        return;
      }
      const width = 150;
      setSelection({
        text,
        top: rect.top > 54 ? rect.top - 42 : rect.bottom + 8,
        left: Math.min(
          window.innerWidth - width / 2 - 8,
          Math.max(width / 2 + 8, rect.left + rect.width / 2),
        ),
      });
      setStatus("idle");
    };

    const handleMouseUp = () => window.setTimeout(update, 0);
    const handleKeyUp = (event: KeyboardEvent) => {
      if (
        event.shiftKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.key.startsWith("Arrow")
      ) {
        update();
      }
    };

    document.addEventListener("selectionchange", update);
    document.addEventListener("mouseup", handleMouseUp);
    document.addEventListener("keyup", handleKeyUp);
    container.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => {
      document.removeEventListener("selectionchange", update);
      document.removeEventListener("mouseup", handleMouseUp);
      document.removeEventListener("keyup", handleKeyUp);
      container.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
    };
  }, [containerRef]);

  const copy = async () => {
    if (!selection) return;
    const ok = await copyText(selection.text);
    setStatus(ok ? "copied" : "failed");
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      setSelection(null);
      setStatus("idle");
      window.getSelection()?.removeAllRanges();
    }, 1000);
  };

  if (!selection) return null;

  return (
    <button
      type="button"
      className="selection-copy"
      style={{ top: selection.top, left: selection.left }}
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => void copy()}
      aria-label="Copiar texto selecionado"
    >
      {status === "copied" ? "Copiado" : status === "failed" ? "Falhou" : "Copiar seleção"}
    </button>
  );
}
