import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Room, RoomEvent, Track } from "livekit-client";

import { Orb, type OrbState } from "./Orb";

type TranscriptMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
};

type ToolRun = {
  key: string;
  tool: string;
  status: "running" | "completed";
  durationMs?: number;
};

type ApprovalNotice = {
  runId?: string;
  requestId?: string;
  command?: string;
  description?: string;
};

type MayaEvent = {
  type: string;
  state?: OrbState;
  mic?: boolean;
  id?: string;
  role?: "user" | "assistant";
  text?: string;
  tool?: string;
  label?: string;
  status?: string;
  duration_ms?: number;
  message?: string;
  run_id?: string;
  request_id?: string;
  command?: string;
  description?: string;
};

const PHASE_COPY: Record<OrbState, { label: string; hint: string }> = {
  idle: { label: "Ociosa", hint: "Inicie uma conversa para falar com a Maya." },
  connecting: { label: "Conectando", hint: "Preparando o canal de voz..." },
  listening: { label: "Ouvindo", hint: "Pode falar. A Maya está te escutando." },
  thinking: { label: "Pensando", hint: "Processando seu pedido..." },
  speaking: { label: "Falando", hint: "A Maya está respondendo." },
  muted: { label: "Microfone pausado", hint: "Ative o microfone para voltar a falar." },
  error: { label: "Algo deu errado", hint: "Tente novamente em instantes." },
};

export default function App() {
  const [phase, setPhase] = useState<OrbState>("idle");
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [micOn, setMicOn] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [transcript, setTranscript] = useState<TranscriptMessage[]>([]);
  const [tools, setTools] = useState<ToolRun[]>([]);
  const [background, setBackground] = useState(false);
  const [approval, setApproval] = useState<ApprovalNotice | null>(null);

  const roomRef = useRef<Room | null>(null);
  const audioRef = useRef<HTMLDivElement>(null);
  const identity = useMemo(() => {
    const saved = window.localStorage.getItem("maya.identity");
    if (saved) return saved;
    window.localStorage.setItem("maya.identity", "maya-user");
    return "maya-user";
  }, []);

  const handleEvent = useCallback((event: MayaEvent) => {
    switch (event.type) {
      case "state":
        if (event.state) setPhase(event.state);
        if (typeof event.mic === "boolean") setMicOn(event.mic);
        break;
      case "transcript": {
        if (event.role && event.text) {
          const message: TranscriptMessage = {
            id: event.id ?? crypto.randomUUID(),
            role: event.role,
            text: event.text,
          };
          setTranscript((current) => {
            if (event.id && current.some((item) => item.id === event.id)) return current;
            return [...current, message].slice(-200);
          });
        }
        break;
      }
      case "tool": {
        const tool = event.tool ?? "tool";
        const status: ToolRun["status"] =
          event.status === "completed" ? "completed" : "running";
        setTools((current) => {
          const existing = current.find((item) => item.key === tool);
          if (!existing) {
            return [
              ...current,
              {
                key: tool,
                tool,
                status,
                durationMs: event.duration_ms,
              },
            ].slice(-12);
          }
          return current.map((item) =>
            item.key === tool
              ? {
                  ...item,
                  status,
                  durationMs: event.duration_ms ?? item.durationMs,
                }
              : item,
          );
        });
        break;
      }
      case "tools_done":
        setTools((current) =>
          current.map((item) =>
            item.status === "running" ? { ...item, status: "completed" } : item,
          ),
        );
        break;
      case "run":
        setBackground(event.status === "background");
        break;
      case "approval":
        setApproval({
          runId: event.run_id,
          requestId: event.request_id,
          command: event.command,
          description: event.description,
        });
        break;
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
    const state = attributes["maya.state"] as OrbState | undefined;
    if (state) setPhase(state);
    const mic = attributes["maya.mic"];
    if (mic) setMicOn(mic === "on");
  }, []);

  const connect = useCallback(async () => {
    if (roomRef.current || connecting) return;
    setConnecting(true);
    setError(null);
    setPhase("connecting");

    try {
      const response = await fetch("/api/token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ identity }),
      });
      if (!response.ok) throw new Error(`Falha ao obter token (${response.status}).`);
      const session = (await response.json()) as { url: string; token: string };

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
      room.on(RoomEvent.TrackSubscribed, (track) => {
        if (track.kind !== Track.Kind.Audio) return;
        const element = track.attach();
        audioRef.current?.appendChild(element);
      });
      room.on(RoomEvent.TrackUnsubscribed, (track) => {
        track.detach().forEach((element) => element.remove());
      });
      room.on(RoomEvent.Disconnected, () => {
        setConnected(false);
        setPhase("idle");
      });

      await room.connect(session.url, session.token);
      await room.localParticipant.setMicrophoneEnabled(true);
      await room.startAudio();

      for (const participant of room.remoteParticipants.values()) {
        applyAttributes(participant.attributes);
      }

      setConnected(true);
      setMicOn(true);
      setPhase("listening");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
      setPhase("error");
      roomRef.current?.disconnect();
      roomRef.current = null;
    } finally {
      setConnecting(false);
    }
  }, [applyAttributes, connecting, handleEvent, identity]);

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
      setPhase(next ? "listening" : "muted");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [micOn]);

  useEffect(
    () => () => {
      roomRef.current?.disconnect();
      roomRef.current = null;
    },
    [],
  );

  const copy = PHASE_COPY[phase];

  return (
    <div className="app">
      <div ref={audioRef} className="audio-sink" />

      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" />
          Maya
        </div>
        <div className={`status-pill ${connected ? "online" : ""}`}>
          <span className="status-dot" />
          {connected ? copy.label : "Desconectada"}
        </div>
      </header>

      <main className="stage">
        <section className="hero">
          <div className="orb-shell">
            <Orb state={phase} />
          </div>
          <div className="hero-copy">
            <h1>{copy.label}</h1>
            <p>{copy.hint}</p>
          </div>

          <div className="controls">
            {connected ? (
              <button className={`mic-button ${micOn ? "" : "off"}`} onClick={toggleMic}>
                {micOn ? "Pausar microfone" : "Ativar microfone"}
              </button>
            ) : (
              <button className="start-button" onClick={connect} disabled={connecting}>
                {connecting ? "Conectando..." : "Iniciar conversa"}
              </button>
            )}
          </div>

          <div className="notices">
            {background && <div className="notice">Tarefa em background em execução</div>}
            {approval && (
              <div className="notice approval">
                Aprovação necessária: {approval.command ?? "comando pendente"} —{" "}
                <a href="http://127.0.0.1:8765/" target="_blank" rel="noreferrer">
                  abrir painel
                </a>
              </div>
            )}
            {error && <div className="notice error">{error}</div>}
          </div>
        </section>

        <aside className="panels">
          <section className="panel transcript-panel">
            <h2>Conversa</h2>
            <div className="transcript">
              {transcript.length === 0 ? (
                <p className="empty">Nada por aqui ainda.</p>
              ) : (
                transcript.map((message) => (
                  <article key={message.id} className={`message ${message.role}`}>
                    <span>{message.role === "user" ? "Você" : "Maya"}</span>
                    <p>{message.text}</p>
                  </article>
                ))
              )}
            </div>
          </section>

          <section className="panel">
            <h2>Ferramentas</h2>
            {tools.length === 0 ? (
              <p className="empty">Nenhuma ferramenta em execução.</p>
            ) : (
              <div className="tool-list">
                {tools.map((tool) => (
                  <div key={tool.key} className={`tool ${tool.status}`}>
                    <span>{tool.tool}</span>
                    <em>
                      {tool.status === "running"
                        ? "executando"
                        : tool.durationMs
                          ? `${tool.durationMs} ms`
                          : "concluída"}
                    </em>
                  </div>
                ))}
              </div>
            )}
          </section>
        </aside>
      </main>
    </div>
  );
}
