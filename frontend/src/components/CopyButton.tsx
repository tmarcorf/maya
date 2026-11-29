import { useEffect, useRef, useState } from "react";

export function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    },
    [],
  );

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setCopied(false), 1200);
    } catch {
      // Clipboard access can be denied; keep the button quiet.
    }
  };

  return (
    <button
      type="button"
      className="copy-button"
      onClick={() => void copy()}
      aria-label="Copiar mensagem"
    >
      {copied ? "Copiado" : "Copiar"}
    </button>
  );
}
