import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Room, RoomEvent, Track } from "livekit-client";

import { Orb, type OrbState, type Theme } from "./Orb";
import { ClarifyCard } from "./components/ClarifyCard";
import { CopyButton } from "./components/CopyButton";
import { ImageGallery } from "./components/ImageGallery";
import { MarkdownText } from "./components/MarkdownText";
import { SelectionCopy } from "./components/SelectionCopy";
import { ToolGroup } from "./components/ToolRow";
import { extractImages, stripImageReferences } from "./lib/images";

type MessageItem = {
  kind: "message";
  id: string;
  role: "user" | "assistant";
  text: string;
  at: number;
  streaming?: boolean;
  interrupted?: boolean;
};

type ToolItem = {
  kind: "tool";
  id: string;
  tool: string;
  label?: string;
  status: "running" | "completed";
  durationMs?: number;
  approximate?: boolean;
  output?: string;
  error?: boolean;
  at: number;
};

type ClarifyItem = {
  kind: "clarify";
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
  at: number;
};

type ApprovalItem = {
  kind: "approval";
  id: string;
  runId: string;
  requestId: string;
  command?: string;
  description?: string;
  choices: string[];
  executionGeneration?: number;
  status: "pending" | "resolving" | "resolved" | "error";
  choice?: string;
  error?: string;
  at: number;
};

type TimelineItem = MessageItem | ToolItem | ApprovalItem | ClarifyItem;

type RenderItem =
  | MessageItem
  | ApprovalItem
  | ClarifyItem
  | { kind: "tool-group"; id: string; tools: ToolItem[] };

type MayaEvent = {
  type: string;
  state?: OrbState;
  mic?: boolean;
  id?: string;
  role?: "user" | "assistant";
  text?: string;
  timestamp?: number;
  tool?: string;
  toolCallId?: string;
  emoji?: string;
  label?: string;
  status?: string;
  duration_ms?: number;
  message?: string;
  run_id?: string;
  request_id?: string;
  command?: string;
  description?: string;
  interrupted?: boolean;
  choices?: string[];
  execution_generation?: number;
  active?: number;
  items?: Array<{ run_id?: string; text?: string; started_at?: number }>;
  output?: string;
  error?: boolean;
  question?: string;
  multi_select?: boolean;
  timeout_s?: number;
};

type CronSchedule = {
  display?: string;
  kind?: string;
};

type CronJob = {
  id: string;
  name?: string;
  schedule?: string | CronSchedule;
  schedule_display?: string;
  enabled?: boolean;
  paused?: boolean;
  next_run?: string;
  last_run?: string;
};

type BackgroundItem = {
  run_id?: string;
  text?: string;
  started_at?: number;
};

type HealthStatus = {
  hermes?: string;
  livekit?: string;
  docker?: string;
};

type HistoryToolCall = {
  id?: string;
  call_id?: string;
  function?: { name?: string; arguments?: string };
};

type HistoryItem = {
  id?: string | number;
  role?: string;
  content?: unknown;
  timestamp?: number;
  display_kind?: string | null;
  tool_name?: string | null;
  tool_call_id?: string | null;
  tool_calls?: HistoryToolCall[];
};

type TokenResponse = {
  url?: string;
  token?: string;
  room?: string;
  conversation_id?: string;
  session_id?: string;
  error?: string;
};

const CONVERSATION_KEY = "maya.conversation";
const THEME_KEY = "maya.theme";
const MAX_TIMELINE_ITEMS = 200;
const APPROVAL_LABELS: Record<string, string> = {
  once: "Aprovar uma vez",
  session: "Aprovar nesta sessão",
  always: "Aprovar sempre",
  deny: "Negar",
};
const APPROVAL_STATUS: Record<ApprovalItem["status"], string> = {
  pending: "pendente",
  resolving: "enviando...",
  resolved: "resolvida",
  error: "erro",
};

function approvalStatusText(item: ApprovalItem): string {
  if (item.status !== "resolved") return APPROVAL_STATUS[item.status];
  return item.choice === "deny" ? "negada" : "aprovada";
}
const THINKING_WORDS = [
  "Pensando",
  "Refletindo",
  "Cogitando",
  "Maquinando",
  "Ruminando",
  "Elucubrando",
  "Arquitetando",
  "Tramando",
  "Borbulhando ideias",
  "Tecendo a resposta",
  "Consultando os arquivos",
  "Organizando os pensamentos",
  "Cruzando informações",
  "Afinando as ideias",
  "Destilando a resposta",
  "Ensaiando uma resposta",
  "Remexendo os dados",
  "Procurando o fio da meada",
  "Juntando as peças",
  "Pesando as opções",
  "Cozinhando a resposta",
  "Lapidando a ideia",
  "Costurando os fatos",
  "Montando o quebra-cabeça",
  "Alinhando a resposta",
  "Quebrando a cabeça",
];
const ORB_STATES = new Set<OrbState>([
  "idle",
  "waiting",
  "listening",
  "thinking",
  "speaking",
  "muted",
  "error",
  "connecting",
]);

const PHASE_COPY: Record<OrbState, { label: string; hint: string }> = {
  idle: { label: "Ociosa", hint: "Inicie uma conversa para falar com a Maya." },
  waiting: {
    label: "Aguardando a Maya",
    hint: "A sala está pronta, esperando o agente entrar.",
  },
  connecting: { label: "Conectando", hint: "Preparando o canal de voz..." },
  listening: { label: "Ouvindo", hint: "Pode falar. A Maya está te escutando." },
  thinking: {
    label: "Pensando",
    hint: "Processando seu pedido... Pressione Esc para cancelar.",
  },
  speaking: {
    label: "Falando",
    hint: "A Maya está respondendo. Pressione Esc para interromper.",
  },
  muted: { label: "Microfone pausado", hint: "Ative o microfone para voltar a falar." },
  error: { label: "Algo deu errado", hint: "Tente novamente em instantes." },
};

function isOrbState(value: unknown): value is OrbState {
  return typeof value === "string" && ORB_STATES.has(value as OrbState);
}

function isJobEnabled(job: CronJob): boolean {
  return job.enabled !== false && !job.paused;
}

function cronScheduleLabel(job: CronJob): string {
  if (typeof job.schedule_display === "string" && job.schedule_display) {
    return job.schedule_display;
  }
  if (typeof job.schedule === "string" && job.schedule) {
    return job.schedule;
  }
  if (
    job.schedule &&
    typeof job.schedule === "object" &&
    typeof job.schedule.display === "string" &&
    job.schedule.display
  ) {
    return job.schedule.display;
  }
  return "sem agenda";
}

function pickThinkingWord(previous?: string): string {
  if (THINKING_WORDS.length === 1) return THINKING_WORDS[0];
  let next = THINKING_WORDS[Math.floor(Math.random() * THINKING_WORDS.length)];
  while (next === previous) {
    next = THINKING_WORDS[Math.floor(Math.random() * THINKING_WORDS.length)];
  }
  return next;
}

function createConversationId(): string {
  return crypto.randomUUID().replace(/-/g, "").slice(0, 12);
}

function getInitialTheme(): Theme {
  const saved = window.localStorage.getItem(THEME_KEY);
  if (saved === "light" || saved === "dark") return saved;
  return window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

function getOrCreateConversationId(): string {
  const saved = window.localStorage.getItem(CONVERSATION_KEY);
  if (saved) return saved;
  const id = createConversationId();
  window.localStorage.setItem(CONVERSATION_KEY, id);
  return id;
}

function extractText(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((part) => {
        if (typeof part === "string") return part;
        if (part && typeof part === "object") {
          const value = part as Record<string, unknown>;
          if (typeof value.text === "string") return value.text;
          if (typeof value.content === "string") return value.content;
          if (value.type === "image_url" || value.type === "input_image") {
            const image = value.image_url;
            const url =
              typeof image === "string"
                ? image
                : image && typeof image === "object" && typeof (image as Record<string, unknown>).url === "string"
                  ? ((image as Record<string, unknown>).url as string)
                  : typeof value.url === "string"
                    ? value.url
                    : "";
            if (url) return `![image](${url})`;
          }
        }
        return "";
      })
      .filter(Boolean)
      .join(" ");
  }
  if (content && typeof content === "object") {
    const value = content as Record<string, unknown>;
    if (typeof value.text === "string") return value.text;
    if (typeof value.content === "string") return value.content;
  }
  return "";
}

function toolLabel(argumentsValue: unknown): string | undefined {
  if (argumentsValue == null) return undefined;
  let parsed: unknown = argumentsValue;
  if (typeof argumentsValue === "string") {
    try {
      parsed = JSON.parse(argumentsValue);
    } catch {
      return argumentsValue.trim() || undefined;
    }
  }
  if (parsed && typeof parsed === "object") {
    const value = parsed as Record<string, unknown>;
    for (const key of [
      "command",
      "query",
      "path",
      "url",
      "image_url",
      "image",
      "image_path",
      "file",
      "name",
      "title",
      "pattern",
    ]) {
      const candidate = value[key];
      if (typeof candidate === "string" && candidate.trim()) return candidate.trim();
    }
    try {
      return JSON.stringify(parsed);
    } catch {
      return undefined;
    }
  }
  return undefined;
}

function extractToolResult(content: unknown): { output?: string; error: boolean } {
  const raw = extractText(content).trim();
  if (!raw) return { error: false };
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (parsed && typeof parsed === "object") {
      const value = parsed as Record<string, unknown>;
      const output =
        typeof value.output === "string"
          ? value.output
          : typeof value.error === "string"
            ? value.error
            : "";
      const exitCode = typeof value.exit_code === "number" ? value.exit_code : null;
      const failed =
        Boolean(value.error) || (exitCode !== null && exitCode !== 0);
      const trimmed = output.trim();
      return {
        output: trimmed ? trimmed.slice(0, 4000) : undefined,
        error: failed,
      };
    }
  } catch {
    // The result is plain text, not the usual JSON envelope.
  }
  return { output: raw.slice(0, 4000), error: false };
}

function historyToTranscript(items: unknown): TimelineItem[] {
  if (!Array.isArray(items)) return [];
  const rows = items.filter(
    (entry): entry is HistoryItem => Boolean(entry) && typeof entry === "object",
  );
  const toolResults = new Map<string, HistoryItem>();
  rows.forEach((row) => {
    if (row.role === "tool" && row.tool_call_id) {
      toolResults.set(String(row.tool_call_id), row);
    }
  });

  const timeline: TimelineItem[] = [];
  rows.forEach((item, index) => {
    if (item.role !== "user" && item.role !== "assistant") return;
    if (
      item.role === "user" &&
      (item.display_kind === "async_delegation_complete" ||
        item.display_kind === "process_complete" ||
        item.display_kind === "hidden")
    ) {
      return;
    }
    const text = extractText(item.content).trim();
    if (item.role === "user" && text === "Inicie a conversa.") return;
    const at = typeof item.timestamp === "number" ? item.timestamp * 1000 : Date.now();
    if (text) {
      timeline.push({
        kind: "message" as const,
        id: `history-${item.id ?? index}`,
        role: item.role,
        text,
        at,
      });
    }
    if (item.role !== "assistant" || !Array.isArray(item.tool_calls)) return;
    item.tool_calls.forEach((call, callIndex) => {
      const callId = String(
        call.id ?? call.call_id ?? `${item.id ?? index}-${callIndex}`,
      );
      const result = toolResults.get(callId);
      const resultAt =
        typeof result?.timestamp === "number"
          ? result.timestamp * 1000
          : at + (callIndex + 1) * 10;
      const resultData = result ? extractToolResult(result.content) : { error: false };
      const assistantAt = typeof item.timestamp === "number" ? item.timestamp : null;
      const resultAtSeconds = typeof result?.timestamp === "number" ? result.timestamp : null;
      const durationMs =
        assistantAt !== null && resultAtSeconds !== null
          ? Math.max(0, Math.round((resultAtSeconds - assistantAt) * 1000))
          : undefined;
      timeline.push({
        kind: "tool" as const,
        id: `history-tool-${callId}`,
        tool: call.function?.name ?? "tool",
        label: toolLabel(call.function?.arguments),
        status: "completed",
        durationMs,
        approximate: durationMs !== undefined,
        output: resultData.output,
        error: resultData.error,
        at: resultAt,
      });
    });
  });
  return timeline.sort((left, right) => left.at - right.at);
}

function capTimeline(items: TimelineItem[]): TimelineItem[] {
  return items.length > MAX_TIMELINE_ITEMS
    ? items.slice(-MAX_TIMELINE_ITEMS)
    : items;
}

function groupTimeline(items: TimelineItem[]): RenderItem[] {
  const grouped: RenderItem[] = [];
  for (const item of items) {
    if (item.kind !== "tool") {
      grouped.push(item);
      continue;
    }
    const last = grouped[grouped.length - 1];
    if (last?.kind === "tool-group") {
      last.tools.push(item);
    } else {
      grouped.push({ kind: "tool-group", id: `group-${item.id}`, tools: [item] });
    }
  }
  return grouped;
}

function mergeTimeline(
  current: TimelineItem[],
  incoming: TimelineItem[],
): TimelineItem[] {
  const seenIds = new Set(current.map((item) => item.id));
  const seenText = new Set(
    current
      .filter((item): item is MessageItem => item.kind === "message")
      .map((item) => `${item.role}:${item.text}`),
  );
  const extra = incoming.filter((item) => {
    if (seenIds.has(item.id)) return false;
    if (item.kind === "message") {
      return !seenText.has(`${item.role}:${item.text}`);
    }
    return true;
  });
  if (extra.length === 0) return current;
  return capTimeline([...current, ...extra]);
}

function MessageText({ text }: { text: string }) {
  const images = useMemo(() => extractImages(text), [text]);
  const body = useMemo(() => stripImageReferences(text), [text]);
  return (
    <>
      {images.length > 0 && <ImageGallery images={images} />}
      {body && <MarkdownText text={body} />}
    </>
  );
}

export default function App() {
  const [conversationId, setConversationId] = useState(getOrCreateConversationId);
  const [theme, setTheme] = useState<Theme>(getInitialTheme);
  const [phase, setPhase] = useState<OrbState>("idle");
  const [thinkingWord, setThinkingWord] = useState(() => pickThinkingWord());
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [agentReady, setAgentReady] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [waitingNotice, setWaitingNotice] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [micOn, setMicOn] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [backgroundCount, setBackgroundCount] = useState(0);
  const [backgroundItems, setBackgroundItems] = useState<BackgroundItem[]>([]);
  const [showScrollButton, setShowScrollButton] = useState(false);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [jobs, setJobs] = useState<CronJob[]>([]);
  const [jobsLoading, setJobsLoading] = useState(false);
  const [jobsError, setJobsError] = useState<string | null>(null);
  const [jobBusy, setJobBusy] = useState<string | null>(null);
  const [tasksOpen, setTasksOpen] = useState(false);

  const roomRef = useRef<Room | null>(null);
  const audioRef = useRef<HTMLDivElement>(null);
  const transcriptRef = useRef<HTMLDivElement>(null);
  const manualDisconnectRef = useRef(false);
  const connectingRef = useRef(false);
  const agentReadyRef = useRef(false);
  const agentPhaseRef = useRef<OrbState>("idle");
  const atBottomRef = useRef(true);
  const identity = useMemo(() => {
    const saved = window.localStorage.getItem("maya.identity");
    if (saved) return saved;
    window.localStorage.setItem("maya.identity", "maya-user");
    return "maya-user";
  }, []);

  const handleEvent = useCallback((event: MayaEvent) => {
    switch (event.type) {
      case "state":
        if (isOrbState(event.state)) {
          agentPhaseRef.current = event.state;
          setPhase(event.state);
          setAgentReady(true);
          agentReadyRef.current = true;
          setWaitingNotice(false);
          setReconnecting(false);
        }
        if (typeof event.mic === "boolean") setMicOn(event.mic);
        break;
      case "transcript": {
        if (event.role && event.text) {
          setTimeline((current) =>
            mergeTimeline(current, [
              {
                kind: "message" as const,
                id: event.id ?? crypto.randomUUID(),
                role: event.role!,
                text: event.text!,
                interrupted: Boolean(event.interrupted),
                at:
                  typeof event.timestamp === "number"
                    ? event.timestamp * 1000
                    : Date.now(),
              },
            ]),
          );
        }
        break;
      }
      case "transcript_start": {
        if (!event.id) break;
        setTimeline((current) => {
          if (current.some((item) => item.id === event.id)) return current;
          return capTimeline([
            ...current,
            {
              kind: "message" as const,
              id: event.id!,
              role: "assistant" as const,
              text: "",
              at: Date.now(),
              streaming: true,
            },
          ]);
        });
        break;
      }
      case "transcript_delta": {
        if (!event.id || !event.text) break;
        setTimeline((current) => {
          const index = current.findIndex((item) => item.id === event.id);
          if (index === -1) {
            return capTimeline([
              ...current,
              {
                kind: "message" as const,
                id: event.id!,
                role: "assistant" as const,
                text: event.text!,
                at: Date.now(),
                streaming: true,
              },
            ]);
          }
          return current.map((item) =>
            item.kind === "message" && item.id === event.id
              ? { ...item, text: item.text + event.text, streaming: true }
              : item,
          );
        });
        break;
      }
      case "transcript_end": {
        if (!event.id) break;
        setTimeline((current) =>
          current
            .map((item) =>
              item.kind === "message" && item.id === event.id
                ? {
                    ...item,
                    text: event.text?.trim() ? event.text : item.text,
                    streaming: false,
                    interrupted: Boolean(event.interrupted),
                  }
                : item,
            )
            .filter((item) => item.kind !== "message" || item.text.length > 0),
        );
        break;
      }
      case "tool": {
        const toolId = event.toolCallId
          ? `tool-${event.toolCallId}`
          : `tool-${event.tool ?? "tool"}`;
        const status: ToolItem["status"] =
          event.status === "completed" ? "completed" : "running";
        setTimeline((current) => {
          const existing = current.find(
            (item) => item.kind === "tool" && item.id === toolId,
          );
          if (!existing) {
            return capTimeline([
              ...current,
              {
                kind: "tool" as const,
                id: toolId,
                tool: event.tool ?? "tool",
                label: event.label,
                status,
                durationMs: event.duration_ms,
                at:
                  typeof event.timestamp === "number"
                    ? event.timestamp * 1000
                    : Date.now(),
              },
            ]);
          }
          return current.map((item) =>
            item.kind === "tool" && item.id === toolId
              ? {
                  ...item,
                  tool: event.tool ?? item.tool,
                  label: event.label ?? item.label,
                  status:
                    status === "completed" || item.status === "completed"
                      ? "completed"
                      : "running",
                  durationMs: event.duration_ms ?? item.durationMs,
                }
              : item,
          );
        });
        break;
      }
      case "tool_result": {
        if (!event.toolCallId) break;
        const toolId = `tool-${event.toolCallId}`;
        setTimeline((current) => {
          const existing = current.find(
            (item) => item.kind === "tool" && item.id === toolId,
          );
          if (!existing) {
            return capTimeline([
              ...current,
              {
                kind: "tool" as const,
                id: toolId,
                tool: event.tool ?? "tool",
                status: "completed",
                output: event.output,
                error: Boolean(event.error),
                durationMs: event.duration_ms,
                approximate: false,
                at: Date.now(),
              },
            ]);
          }
          return current.map((item) =>
            item.kind === "tool" && item.id === toolId
              ? {
                  ...item,
                  tool: event.tool ?? item.tool,
                  output: event.output || item.output,
                  error: Boolean(event.error),
                  durationMs: event.duration_ms ?? item.durationMs,
                  approximate: false,
                }
              : item,
          );
        });
        break;
      }
      case "tools_done":
        setTimeline((current) =>
          current.map((item) =>
            item.kind === "tool" && item.status === "running"
              ? { ...item, status: "completed" }
              : item,
          ),
        );
        break;
      case "background":
        setBackgroundCount(Math.max(0, Number(event.active ?? 0)));
        setBackgroundItems(Array.isArray(event.items) ? event.items : []);
        break;
      case "clarify": {
        if (!event.run_id || !event.request_id) break;
        const clarifyId = `clarify-${event.request_id}`;
        const choices =
          Array.isArray(event.choices) ? event.choices.filter((choice) => choice) : [];
        setTimeline((current) => {
          if (current.some((item) => item.id === clarifyId)) return current;
          return capTimeline([
            ...current,
            {
              kind: "clarify" as const,
              id: clarifyId,
              runId: event.run_id!,
              requestId: event.request_id!,
              question: event.question,
              choices,
              multiSelect: Boolean(event.multi_select),
              executionGeneration: event.execution_generation,
              status: "pending",
              at: Date.now(),
            },
          ]);
        });
        break;
      }
      case "clarify_done": {
        setTimeline((current) =>
          current.map((item) => {
            if (
              item.kind !== "clarify" ||
              (item.status !== "pending" && item.status !== "resolving")
            ) {
              return item;
            }
            if (event.request_id && item.requestId !== event.request_id) {
              return item;
            }
            return { ...item, status: "resolved" };
          }),
        );
        break;
      }
      case "approval": {
        if (!event.run_id || !event.request_id) break;
        const approvalId = `approval-${event.request_id}`;
        const choices =
          Array.isArray(event.choices) && event.choices.length > 0
            ? event.choices
            : ["once", "deny"];
        setTimeline((current) => {
          if (current.some((item) => item.id === approvalId)) return current;
          return capTimeline([
            ...current,
            {
              kind: "approval" as const,
              id: approvalId,
              runId: event.run_id!,
              requestId: event.request_id!,
              command: event.command,
              description: event.description,
              choices,
              executionGeneration: event.execution_generation,
              status: "pending",
              at: Date.now(),
            },
          ]);
        });
        break;
      }
      case "error":
        setError(event.message ?? "Erro inesperado.");
        setPhase("error");
        break;
      default:
        break;
    }
  }, []);

  const applyAttributes = useCallback((attributes: Record<string, string> | undefined) => {
    if (!attributes) return;
    const state = attributes["maya.state"];
    if (isOrbState(state)) {
      agentPhaseRef.current = state;
      agentReadyRef.current = true;
      setAgentReady(true);
      setPhase(state);
      setWaitingNotice(false);
      setReconnecting(false);
    }
    const mic = attributes["maya.mic"];
    if (mic) setMicOn(mic === "on");
  }, []);

  const connect = useCallback(
    async (targetConversationId: string = conversationId) => {
      if (roomRef.current || connectingRef.current) return;
      connectingRef.current = true;
      manualDisconnectRef.current = false;
      setConnecting(true);
      setError(null);
      setWaitingNotice(false);
      setReconnecting(false);
      setAgentReady(false);
      agentReadyRef.current = false;
      setPhase("connecting");

      try {
        const response = await fetch("/api/token", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            identity,
            conversation_id: targetConversationId,
          }),
        });
        const session = (await response.json().catch(() => ({}))) as TokenResponse;
        if (!response.ok || !session.url || !session.token) {
          throw new Error(session.error ?? `Falha ao obter token (${response.status}).`);
        }

        const room = new Room({ adaptiveStream: true, dynacast: true });
        roomRef.current = room;

        room.on(RoomEvent.DataReceived, (payload, _participant, _kind, topic) => {
          if (topic && topic !== "maya.events") return;
          try {
            handleEvent(JSON.parse(new TextDecoder().decode(payload)) as MayaEvent);
          } catch {
            // Ignore malformed packets.
          }
        });
        room.on(RoomEvent.ParticipantAttributesChanged, (_changed, participant) => {
          applyAttributes(participant.attributes);
        });
        room.on(RoomEvent.ParticipantConnected, (participant) => {
          applyAttributes(participant.attributes);
        });
        room.on(RoomEvent.ParticipantDisconnected, (participant) => {
          if (!participant.identity.startsWith("agent-")) return;
          agentReadyRef.current = false;
          setAgentReady(false);
          setPhase("waiting");
          setWaitingNotice(true);
        });
        room.on(RoomEvent.TrackSubscribed, (track) => {
          if (track.kind !== Track.Kind.Audio) return;
          const element = track.attach();
          audioRef.current?.appendChild(element);
        });
        room.on(RoomEvent.TrackUnsubscribed, (track) => {
          track.detach().forEach((element) => element.remove());
        });
        room.on(RoomEvent.Reconnecting, () => {
          setReconnecting(true);
          setPhase("connecting");
        });
        room.on(RoomEvent.Reconnected, () => {
          setReconnecting(false);
          setPhase(agentReadyRef.current ? agentPhaseRef.current : "waiting");
        });
        room.on(RoomEvent.Disconnected, () => {
          setConnected(false);
          setAgentReady(false);
          agentReadyRef.current = false;
          setPhase("idle");
          if (manualDisconnectRef.current) {
            manualDisconnectRef.current = false;
            return;
          }
          setError("A conexão com a sala caiu. Clique em tentar novamente.");
        });

        await room.connect(session.url, session.token);
        await room.localParticipant.setMicrophoneEnabled(true);
        await room.startAudio();

        for (const participant of room.remoteParticipants.values()) {
          applyAttributes(participant.attributes);
        }

        setConnected(true);
        setMicOn(true);
        setPhase(agentReadyRef.current ? agentPhaseRef.current : "waiting");
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
        setPhase("error");
        roomRef.current?.disconnect();
        roomRef.current = null;
      } finally {
        connectingRef.current = false;
        setConnecting(false);
      }
    },
    [applyAttributes, conversationId, handleEvent, identity],
  );

  const toggleMic = useCallback(async () => {
    const room = roomRef.current;
    if (!room) return;
    const next = !micOn;
    try {
      await room.localParticipant.setMicrophoneEnabled(next);
      await room.localParticipant.publishData(
        new TextEncoder().encode(JSON.stringify({ v: 1, type: "set_mic", enabled: next })),
        { reliable: true, topic: "maya.events" },
      );
      setMicOn(next);
      setPhase(next ? agentPhaseRef.current : "muted");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [micOn]);

  const cancelRun = useCallback(async () => {
    const room = roomRef.current;
    if (!room) return;
    try {
      await room.localParticipant.publishData(
        new TextEncoder().encode(JSON.stringify({ v: 1, type: "cancel" })),
        { reliable: true, topic: "maya.events" },
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }, []);

  const toggleTheme = useCallback(() => {
    setTheme((current) => (current === "dark" ? "light" : "dark"));
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    window.localStorage.setItem(THEME_KEY, theme);
    document
      .querySelector('meta[name="theme-color"]')
      ?.setAttribute("content", theme === "light" ? "#f2f6f5" : "#0d0d0e");
  }, [theme]);

  const resolveApproval = useCallback(async (item: ApprovalItem, choice: string) => {
    setTimeline((current) =>
      current.map((entry) =>
        entry.kind === "approval" && entry.id === item.id
          ? { ...entry, status: "resolving", error: undefined }
          : entry,
      ),
    );
    try {
      const response = await fetch(
        `/api/runs/${encodeURIComponent(item.runId)}/approval`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            choice,
            request_id: item.requestId,
            execution_generation: item.executionGeneration,
          }),
        },
      );
      if (!response.ok) {
        const payload = (await response.json().catch(() => ({}))) as {
          error?: unknown;
        };
        const message =
          typeof payload.error === "string"
            ? payload.error
            : `Falha ao resolver aprovação (${response.status}).`;
        throw new Error(message);
      }
      setTimeline((current) =>
        current.map((entry) =>
          entry.kind === "approval" && entry.id === item.id
            ? { ...entry, status: "resolved", choice, error: undefined }
            : entry,
        ),
      );
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : String(cause);
      setTimeline((current) =>
        current.map((entry) =>
          entry.kind === "approval" && entry.id === item.id
            ? { ...entry, status: "error", error: message }
            : entry,
        ),
      );
    }
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const response = await fetch("/api/health");
      if (!response.ok) return;
      setHealth((await response.json()) as HealthStatus);
    } catch {
      // Keep the previous snapshot when the UI server is briefly unavailable.
    }
  }, []);

  const refreshJobs = useCallback(async () => {
    setJobsLoading(true);
    try {
      const response = await fetch("/api/jobs");
      const payload = (await response.json().catch(() => ({}))) as {
        jobs?: unknown;
        error?: unknown;
      };
      if (!response.ok) {
        const message =
          typeof payload.error === "string"
            ? payload.error
            : `Falha ao carregar cron jobs (${response.status}).`;
        throw new Error(message);
      }
      setJobs(Array.isArray(payload.jobs) ? (payload.jobs as CronJob[]) : []);
      setJobsError(null);
    } catch (cause) {
      setJobsError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setJobsLoading(false);
    }
  }, []);

  const runJobAction = useCallback(
    async (job: CronJob, action: "pause" | "resume" | "run") => {
      setJobBusy(job.id);
      setJobsError(null);
      try {
        const response = await fetch(
          `/api/jobs/${encodeURIComponent(job.id)}/${action}`,
          { method: "POST" },
        );
        if (!response.ok) {
          const payload = (await response.json().catch(() => ({}))) as {
            error?: unknown;
          };
          const message =
            typeof payload.error === "string"
              ? payload.error
              : `Falha ao executar ação (${response.status}).`;
          throw new Error(message);
        }
        await refreshJobs();
      } catch (cause) {
        setJobsError(cause instanceof Error ? cause.message : String(cause));
      } finally {
        setJobBusy(null);
      }
    },
    [refreshJobs],
  );

  const resolveClarify = useCallback(
    async (
      item: { id: string; runId: string; requestId: string; executionGeneration?: number },
      answer: string,
    ) => {
    setTimeline((current) =>
      current.map((entry) =>
        entry.kind === "clarify" && entry.id === item.id
          ? { ...entry, status: "resolving", error: undefined }
          : entry,
      ),
    );
    try {
      const response = await fetch(
        `/api/runs/${encodeURIComponent(item.runId)}/clarify`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            request_id: item.requestId,
            execution_generation: item.executionGeneration,
            answer,
          }),
        },
      );
      if (!response.ok) {
        const payload = (await response.json().catch(() => ({}))) as {
          error?: unknown;
        };
        const message =
          typeof payload.error === "string"
            ? payload.error
            : `Falha ao responder clarificação (${response.status}).`;
        throw new Error(message);
      }
      setTimeline((current) =>
        current.map((entry) =>
          entry.kind === "clarify" && entry.id === item.id
            ? { ...entry, status: "resolved", answer, error: undefined }
            : entry,
        ),
      );
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : String(cause);
      setTimeline((current) =>
        current.map((entry) =>
          entry.kind === "clarify" && entry.id === item.id
            ? { ...entry, status: "error", error: message }
            : entry,
        ),
      );
    }
    },
    [],
  );

  const startNewConversation = useCallback(async () => {
    const nextId = createConversationId();
    window.localStorage.setItem(CONVERSATION_KEY, nextId);
    setConversationId(nextId);
    setTimeline([]);
    setBackgroundCount(0);
    setBackgroundItems([]);
    setError(null);
    setWaitingNotice(false);
    setAgentReady(false);
    setShowScrollButton(false);
    atBottomRef.current = true;
    agentReadyRef.current = false;
    manualDisconnectRef.current = true;
    roomRef.current?.disconnect();
    roomRef.current = null;
    setConnected(false);
    setPhase("idle");
    await connect(nextId);
  }, [connect]);

  useEffect(() => {
    void refreshHealth();
    const timer = window.setInterval(() => void refreshHealth(), 25000);
    return () => window.clearInterval(timer);
  }, [refreshHealth]);

  useEffect(() => {
    void refreshJobs();
    const timer = window.setInterval(() => void refreshJobs(), 30000);
    return () => window.clearInterval(timer);
  }, [refreshJobs]);

  useEffect(() => {
    if (backgroundCount > 0) setTasksOpen(true);
  }, [backgroundCount]);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (!connected || event.repeat) return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key.toLowerCase() !== "m") return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable)
      ) {
        return;
      }
      event.preventDefault();
      void toggleMic();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [connected, toggleMic]);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (!connected || event.repeat) return;
      if (event.key !== "Escape") return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (document.querySelector("[data-image-lightbox]")) return;
      if (phase !== "thinking" && phase !== "speaking") return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable)
      ) {
        return;
      }
      event.preventDefault();
      void cancelRun();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [cancelRun, connected, phase]);

  useEffect(() => {
    let cancelled = false;
    setHistoryLoading(true);
    fetch(`/api/conversations/${encodeURIComponent(conversationId)}/messages?limit=500`)
      .then(async (response) => {
        if (!response.ok) return [];
        const payload = (await response.json()) as { data?: unknown };
        return historyToTranscript(payload.data);
      })
      .catch(() => [])
      .then((messages) => {
        if (cancelled) return;
        setTimeline((current) => mergeTimeline(current, messages));
      })
      .finally(() => {
        if (!cancelled) setHistoryLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [conversationId]);

  useEffect(() => {
    if (phase !== "thinking") return;
    setThinkingWord((current) => pickThinkingWord(current));
  }, [phase]);

  useEffect(() => {
    if (!connected || agentReady) return;
    const timer = window.setTimeout(() => setWaitingNotice(true), 12000);
    return () => window.clearTimeout(timer);
  }, [agentReady, connected]);

  const scrollToBottom = useCallback((behavior: ScrollBehavior = "smooth") => {
    const element = transcriptRef.current;
    if (!element) return;
    element.scrollTo({ top: element.scrollHeight, behavior });
    atBottomRef.current = true;
    setShowScrollButton(false);
  }, []);

  const updateScrollPosition = useCallback(() => {
    const element = transcriptRef.current;
    if (!element) return;
    const atBottom =
      element.scrollHeight - element.scrollTop - element.clientHeight < 80;
    atBottomRef.current = atBottom;
    setShowScrollButton(!atBottom);
  }, []);

  useEffect(() => {
    if (!atBottomRef.current) return;
    scrollToBottom();
  }, [timeline, scrollToBottom]);


  useEffect(
    () => () => {
      roomRef.current?.disconnect();
      roomRef.current = null;
    },
    [],
  );

  const renderItems = useMemo(() => groupTimeline(timeline), [timeline]);
  const healthProblem = (() => {
    if (!health) return null;
    if (health.livekit && health.livekit !== "ok") {
      if (health.docker === "missing") {
        return "Docker não encontrado. Instale/abra o Docker Desktop e rode docker compose up -d.";
      }
      if (health.docker === "down") {
        return "Docker Desktop não está rodando. Abra-o e rode docker compose up -d.";
      }
      return "LiveKit offline. Rode docker compose up -d.";
    }
    if (health.hermes && health.hermes !== "ok") {
      return "Hermes offline. Rode hermes gateway restart.";
    }
    return null;
  })();
  const tasksSummary =
    [
      backgroundCount > 0 ? `${backgroundCount} background` : "",
      jobs.length > 0 ? `${jobs.length} cron` : "",
    ]
      .filter(Boolean)
      .join(" · ") || "nenhuma";
  const copy =
    phase === "thinking"
      ? { label: `${thinkingWord}...`, hint: PHASE_COPY.thinking.hint }
      : PHASE_COPY[phase];
  const statusLabel = connected || connecting ? copy.label : "Desconectada";
  const startLabel = error ? "Tentar novamente" : "Iniciar conversa";

  return (
    <div className="app">
      <div ref={audioRef} className="audio-sink" />
      <SelectionCopy containerRef={transcriptRef} />

      <header className="topbar">
        <div className="brand">
          <img className="brand-mark" src="/maya.svg" alt="" aria-hidden="true" />
          Maya
        </div>
        <div className="topbar-actions">
          <div className={`status-pill ${connected || connecting ? "online" : ""}`}>
            <span className="status-dot" />
            {statusLabel}
          </div>
          <button
            type="button"
            className="theme-toggle"
            onClick={toggleTheme}
            aria-label={theme === "dark" ? "Ativar tema claro" : "Ativar tema escuro"}
            title={theme === "dark" ? "Ativar tema claro" : "Ativar tema escuro"}
          >
            {theme === "dark" ? (
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                <circle cx="12" cy="12" r="4" />
                <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
              </svg>
            ) : (
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79Z" />
              </svg>
            )}
            <span>{theme === "dark" ? "Claro" : "Escuro"}</span>
          </button>
        </div>
      </header>

      {healthProblem && (
        <div className="health-banner" role="status">
          <span className="health-banner-dot" />
          <span>{healthProblem}</span>
          <button type="button" onClick={() => void refreshHealth()}>
            Verificar
          </button>
        </div>
      )}

      <main className="stage">
        <section className="hero">
          <div className="orb-shell">
            <Orb state={phase} theme={theme} />
          </div>
          <div className="hero-copy">
            <h1>{copy.label}</h1>
            <p>{copy.hint}</p>
          </div>

          <div className="controls">
            {connected ? (
              <>
                <button className={`mic-button ${micOn ? "" : "off"}`} onClick={toggleMic}>
                  {micOn ? "Pausar microfone" : "Ativar microfone"} <kbd>M</kbd>
                </button>
                {(phase === "thinking" || phase === "speaking") && (
                  <button className="ghost-button" onClick={() => void cancelRun()}>
                    Cancelar <kbd>Esc</kbd>
                  </button>
                )}
                <button className="ghost-button" onClick={startNewConversation}>
                  Nova conversa
                </button>
              </>
            ) : (
              <button
                className="start-button"
                onClick={() => connect()}
                disabled={connecting}
              >
                {connecting ? "Conectando..." : startLabel}
              </button>
            )}
          </div>

          <div className="notices">
            {connected && !agentReady && waitingNotice && (
              <div className="notice approval">
                A Maya ainda não entrou na sala. Verifique se o worker está rodando.
              </div>
            )}
            {reconnecting && <div className="notice">Reconectando à sala...</div>}
            {error && <div className="notice error">{error}</div>}
          </div>
        </section>

        <aside className="panels">
          <section className="panel transcript-panel">
            <h2>Conversa</h2>
            <div className="transcript-wrap">
              <div
                ref={transcriptRef}
                className="transcript"
                onScroll={updateScrollPosition}
                role="log"
                aria-live="polite"
                aria-label="Conversa"
              >
                {renderItems.length === 0 ? (
                  <p className="empty">
                    {historyLoading ? "Carregando conversa..." : "Nada por aqui ainda."}
                  </p>
                ) : (
                  renderItems.map((item) =>
                    item.kind === "clarify" ? (
                      <ClarifyCard key={item.id} item={item} onAnswer={resolveClarify} />
                    ) : item.kind === "approval" ? (
                      <article key={item.id} className={`approval-event ${item.status}`}>
                        <div className="approval-event-head">
                          <span>Aprovação necessária</span>
                          <span>{approvalStatusText(item)}</span>
                        </div>
                        {item.description && (
                          <p className="approval-description">{item.description}</p>
                        )}
                        {item.command && (
                          <code className="approval-command">{item.command}</code>
                        )}
                        {item.error && (
                          <p className="approval-error">{item.error}</p>
                        )}
                        {item.status !== "resolved" && (
                          <div className="approval-actions">
                            {item.choices.map((choice) => (
                              <button
                                key={choice}
                                className={`approval-button ${choice === "deny" ? "deny" : ""}`}
                                disabled={item.status === "resolving"}
                                onClick={() => void resolveApproval(item, choice)}
                              >
                                {APPROVAL_LABELS[choice] ?? choice}
                              </button>
                            ))}
                          </div>
                        )}
                      </article>
                    ) : item.kind === "tool-group" ? (
                      <ToolGroup key={item.id} tools={item.tools} />
                    ) : (
                      <article
                        key={item.id}
                        className={`message ${item.role} ${item.streaming ? "streaming" : ""} ${item.interrupted ? "interrupted" : ""}`}
                      >
                        <span className="message-label">
                          {item.role === "user" ? "Você" : "Maya"}
                          {item.interrupted ? " · interrompida" : ""}
                          <CopyButton text={item.text} />
                        </span>
                        <MessageText text={item.text} />
                      </article>
                    ),
                  )
                )}
              </div>
              {showScrollButton && (
                <button
                  className="scroll-bottom"
                  onClick={() => scrollToBottom()}
                  aria-label="Rolar para o final da conversa"
                >
                  ↓ Final
                </button>
              )}
            </div>
          </section>

          <section className={`panel tasks-panel ${tasksOpen ? "open" : ""}`}>
            <button
              type="button"
              className="tasks-head"
              onClick={() => setTasksOpen((value) => !value)}
              aria-expanded={tasksOpen}
            >
              <span className="tasks-title">Tarefas</span>
              <span className="tasks-summary">{tasksSummary}</span>
              <span className={`tool-row-chevron ${tasksOpen ? "open" : ""}`} aria-hidden="true">
                ›
              </span>
            </button>
            {tasksOpen && (
              <div className="tasks-body">
                <section className="task-section">
                  <h3>Background</h3>
                  {backgroundCount > 0 ? (
                    <div className="background-list">
                      {backgroundItems.map((item, index) => (
                        <div className="background-item" key={item.run_id ?? index}>
                          <span className="background-text">
                            {item.text || "Turno interrompido"}
                          </span>
                          <span className="background-meta">
                            {item.run_id ? item.run_id.slice(-8) : "em execução"}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p>Nenhuma tarefa em background.</p>
                  )}
                </section>
                <section className="task-section">
                  <div className="task-section-head">
                    <h3>Cron jobs</h3>
                    <button
                      type="button"
                      className="task-refresh"
                      onClick={() => void refreshJobs()}
                      disabled={jobsLoading}
                    >
                      {jobsLoading ? "atualizando..." : "atualizar"}
                    </button>
                  </div>
                  {jobsError && <p className="task-error">{jobsError}</p>}
                  {jobs.length === 0 && !jobsLoading ? (
                    <p>Nenhum cron job cadastrado.</p>
                  ) : (
                    <div className="cron-list">
                      {jobs.map((job) => {
                        const enabled = isJobEnabled(job);
                        return (
                          <div className="cron-row" key={job.id}>
                            <div className="cron-info">
                              <span className="cron-name">{job.name ?? job.id}</span>
                              <span className="cron-schedule">
                                {cronScheduleLabel(job)}
                              </span>
                            </div>
                            <span className={`cron-state ${enabled ? "on" : "off"}`}>
                              {enabled ? "ativa" : "pausada"}
                            </span>
                            <div className="cron-actions">
                              <button
                                type="button"
                                disabled={jobBusy === job.id}
                                onClick={() =>
                                  void runJobAction(job, enabled ? "pause" : "resume")
                                }
                              >
                                {enabled ? "Pausar" : "Retomar"}
                              </button>
                              <button
                                type="button"
                                disabled={jobBusy === job.id}
                                onClick={() => void runJobAction(job, "run")}
                              >
                                Rodar
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>
              </div>
            )}
          </section>
        </aside>
      </main>
    </div>
  );
}
