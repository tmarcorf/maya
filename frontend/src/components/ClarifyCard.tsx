import { useState } from "react";

export type ClarifyCardData = {
  id: string;
  runId: string;
  requestId: string;
  question?: string;
  choices: string[];
  multiSelect?: boolean;
  executionGeneration?: number;
  status: "pending" | "resolving" | "resolved" | "error";
  answer?: string;
  error?: string;
};

const STATUS_TEXT: Record<ClarifyCardData["status"], string> = {
  pending: "aguardando",
  resolving: "enviando...",
  resolved: "respondida",
  error: "erro",
};

function displayAnswer(answer: string): string {
  try {
    const parsed = JSON.parse(answer) as unknown;
    if (Array.isArray(parsed)) return parsed.map(String).join(", ");
  } catch {
    // Plain text answer.
  }
  return answer;
}

export function ClarifyCard({
  item,
  onAnswer,
}: {
  item: ClarifyCardData;
  onAnswer: (item: ClarifyCardData, answer: string) => void;
}) {
  const [text, setText] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const disabled = item.status === "resolving" || item.status === "resolved";
  const multi = Boolean(item.multiSelect) && item.choices.length > 0;

  const submit = (answer: string) => {
    if (disabled) return;
    onAnswer(item, answer);
    setText("");
  };

  const toggleChoice = (choice: string) => {
    setSelected((current) =>
      current.includes(choice)
        ? current.filter((value) => value !== choice)
        : [...current, choice],
    );
  };

  return (
    <article className={`clarify-event ${item.status}`}>
      <div className="clarify-event-head">
        <span>Maya precisa de uma resposta</span>
        <span>{STATUS_TEXT[item.status]}</span>
      </div>
      {item.question && <p className="clarify-question">{item.question}</p>}
      {item.status !== "resolved" && (
        <>
          {item.choices.length > 0 && (
            <div className="clarify-choices">
              {item.choices.map((choice, index) => {
                const active = multi && selected.includes(choice);
                return (
                  <button
                    key={choice}
                    type="button"
                    className={`clarify-choice ${active ? "selected" : ""}`}
                    disabled={disabled}
                    aria-pressed={multi ? active : undefined}
                    onClick={() =>
                      multi ? toggleChoice(choice) : submit(choice)
                    }
                  >
                    <span>
                      {multi ? (active ? "✓" : String.fromCharCode(65 + index)) : String.fromCharCode(65 + index)}
                    </span>
                    {choice}
                  </button>
                );
              })}
            </div>
          )}
          {multi ? (
            <div className="clarify-input-row">
              <button
                type="button"
                className="clarify-submit"
                disabled={disabled || selected.length === 0}
                onClick={() => submit(JSON.stringify(selected))}
              >
                Confirmar
              </button>
              <button
                type="button"
                className="clarify-skip"
                disabled={disabled}
                onClick={() => submit("")}
              >
                Pular
              </button>
            </div>
          ) : (
            <div className="clarify-input-row">
              <input
                className="clarify-input"
                value={text}
                onChange={(event) => setText(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && text.trim()) submit(text.trim());
                }}
                placeholder="Outra resposta..."
                disabled={disabled}
                aria-label="Outra resposta"
              />
              <button
                type="button"
                className="clarify-submit"
                disabled={disabled || !text.trim()}
                onClick={() => submit(text.trim())}
              >
                Responder
              </button>
              <button
                type="button"
                className="clarify-skip"
                disabled={disabled}
                onClick={() => submit("")}
              >
                Pular
              </button>
            </div>
          )}
        </>
      )}
      {item.status === "resolved" && item.answer && (
        <p className="clarify-answer">Resposta: {displayAnswer(item.answer)}</p>
      )}
      {item.error && <p className="clarify-error">{item.error}</p>}
    </article>
  );
}
