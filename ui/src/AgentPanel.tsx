import { useEffect, useRef, useState } from "react";
import { agentApi, api, ASK_AGENT, notifyChanged, screenContext, type AgentConfig, type AgentEvent } from "./api";

// The agent beside the screens. It reads, proposes, and builds on the
// operator's go: drop a file in, see what it would make, correct it, say
// "go". A commit goes through only on a turn the operator marked as go, by
// starting the message with it (the Allow builds box went in 0.17.7).

const GO = /^\s*(go|go ahead|do it|build it|build them|commit( it| them)?|yes[,.]? (go|build|commit)|ok[,.]? (go|build|commit))\b/i;

type Item =
  | { kind: "user"; text: string; files?: string[] }
  | { kind: "text"; text: string }
  | { kind: "tool"; name: string; input: Record<string, unknown>; ok?: boolean; preview?: string }
  | { kind: "error"; text: string };

const WRITES = new Set([
  "propose_mapping",
  "propose",
  "decide",
  "build_mapping",
  "load_locations",
  "quick_load",
  "load_attributes",
  "migrate",
  "brick_load",
  "import_devices",
  "add_connection",
  "set_connection",
  "remove_connection",
  "learn_devices",
  "create_equipment",
  "bind_point",
  "bind_connection",
  "unbind_point",
  "create_location",
  "rename_location",
  "move_location",
  "remove_location",
  "restore_location",
  "add_equipment",
  "set_equipment",
  "relate",
  "unrelate",
  "add_collection",
  "bind_points",
  "add_point_class",
  "set_point_location",
  "set_point",
  "meter_link",
  "set_meter",
  "set_historian_id",
  "add_equipment_class",
  "import_equipment",
  "remove_equipment",
]);

export default function AgentPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [cfg, setCfg] = useState<AgentConfig | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [conv, setConv] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [files, setFiles] = useState<{ path: string; name: string }[]>([]);
  const [height, setHeight] = useState(() => Number(localStorage.getItem("draft.agent.height")) || 300);
  const [maxed, setMaxed] = useState(false);
  useEffect(() => {
    localStorage.setItem("draft.agent.height", String(height));
  }, [height]);
  function startResize(e: React.PointerEvent) {
    e.preventDefault();
    const startY = e.clientY;
    const startH = height;
    setMaxed(false);
    const move = (ev: PointerEvent) => {
      const h = Math.min(window.innerHeight * 0.85, Math.max(140, startH + (startY - ev.clientY)));
      setHeight(h);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      document.body.style.cursor = "";
    };
    document.body.style.cursor = "row-resize";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }
  const [dragging, setDragging] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);

  async function take(list: FileList | null) {
    if (!list?.length) return;
    for (const f of Array.from(list)) {
      try {
        const u = await api.upload(f);
        setFiles((fs) => [...fs, { path: u.path, name: u.name }]);
      } catch (err) {
        setItems((it) => [...it, { kind: "error", text: (err as Error).message }]);
      }
    }
  }

  useEffect(() => {
    agentApi.config().then(setCfg).catch(() => setCfg(null));
  }, []);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [items]);

  async function send(asked?: string) {
    const text = asked ?? (input.trim() || (files.length ? "What is in this file?" : ""));
    if (!text || busy) return;
    const sending = files;
    const go = GO.test(text);
    setInput("");
    setFiles([]);
    setItems((it) => [...it, { kind: "user", text, files: sending.map((f) => f.name) }]);
    setBusy(true);
    let wrote = false;
    try {
      await agentApi.chat(conv, text, (e: AgentEvent) => {
        if (e.type === "conversation") setConv(e.id);
        else if (e.type === "text") setItems((it) => [...it, { kind: "text", text: e.text }]);
        else if (e.type === "tool_use") setItems((it) => [...it, { kind: "tool", name: e.name, input: e.input }]);
        else if (e.type === "tool_result") {
          if (e.ok && WRITES.has(e.name)) wrote = true;
          setItems((it) => {
            const copy = [...it];
            for (let i = copy.length - 1; i >= 0; i--) {
              const x = copy[i];
              if (x.kind === "tool" && x.name === e.name && x.ok === undefined) {
                copy[i] = { ...x, ok: e.ok, preview: e.preview };
                break;
              }
            }
            return copy;
          });
          if (e.ok && WRITES.has(e.name)) notifyChanged();
        } else if (e.type === "error") setItems((it) => [...it, { kind: "error", text: e.text }]);
      }, { ...screenContext, page: location.pathname }, { allow_commit: go, files: sending.map((f) => f.path) });
    } catch (err) {
      setItems((it) => [...it, { kind: "error", text: (err as Error).message }]);
    } finally {
      setBusy(false);
      if (wrote) notifyChanged();
    }
  }

  // Home's "ask the agent" box: send what was typed there, or leave it in
  // the box when the agent is busy or not set up. Bound on every render so
  // it always sends with the conversation as it is now.
  useEffect(() => {
    const ask = (e: Event) => {
      const text = (e as CustomEvent<string>).detail;
      if (busy || !cfg?.configured) setInput(text);
      else void send(text);
    };
    window.addEventListener(ASK_AGENT, ask);
    return () => window.removeEventListener(ASK_AGENT, ask);
  });

  if (!open) return null;
  return (
    <aside
      className={"agent" + (dragging ? " dragging" : "")}
      style={{ height: maxed ? "85vh" : height }}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        if (e.dataTransfer.files.length) {
          e.preventDefault();
          setDragging(false);
          void take(e.dataTransfer.files);
        }
      }}
    >
      <div className="agent-grip" onPointerDown={startResize} title="drag to resize" />
      <div className="agent-head">
        <b>Agent</b>
        <span className="muted">
          {cfg ? (cfg.configured ? `${cfg.provider} · ${cfg.model}` : "not configured") : "…"}
        </span>
        <button onClick={() => setMaxed(!maxed)} title={maxed ? "restore size" : "maximize"}>
          {maxed ? "⤓" : "⤒"}
        </button>
        <button onClick={onClose} title="close">
          ×
        </button>
      </div>
      {cfg && !cfg.configured ? (
        <div className="note" style={{ margin: 12 }}>
          The agent isn't connected to a model yet. Everything else works. Connect one in{" "}
          <a href="/settings">Settings</a>, under Model connection.
        </div>
      ) : null}
      <div className="agent-log">
        {items.length === 0 ? (
          <div className="muted" style={{ padding: 12 }}>
            Drop a file here — a device list, a spatial export, a meter's register list — and the agent reads it, shows what it would
            build, and takes your corrections. It builds when you say <i>go</i>.
          </div>
        ) : null}
        {items.map((it, i) =>
          it.kind === "user" ? (
            <div key={i} className="msg user">
              {it.files?.length ? <div className="files">{it.files.map((f) => "📄 " + f).join("  ")}</div> : null}
              {it.text}
            </div>
          ) : it.kind === "text" ? (
            <div key={i} className="msg">
              {it.text}
            </div>
          ) : it.kind === "error" ? (
            <div key={i} className="err">
              {it.text}
            </div>
          ) : null, // what the agent calls on the way is not shown (0.8.5): only what it says
        )}
        {busy ? <div className="muted small">working…</div> : null}
        <div ref={bottom} />
      </div>
      {files.length ? (
        <div className="agent-files">
          {files.map((f) => (
            <span key={f.path} className="pill">
              📄 {f.name}{" "}
              <button type="button" onClick={() => setFiles(files.filter((x) => x.path !== f.path))} title="remove">
                ×
              </button>
            </span>
          ))}
        </div>
      ) : null}
      <form
        className="agent-input"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        <label className="agent-attach" title="attach a file (or drop it anywhere on the panel)">
          +
          <input type="file" multiple style={{ display: "none" }} onChange={(e) => void take(e.target.files)} disabled={busy} />
        </label>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={busy ? "working…" : files.length ? "What should it do with the file?" : "Ask the agent, or drop a file"}
          disabled={busy || !cfg?.configured}
        />
        <button className="primary" disabled={busy || !cfg?.configured}>
          Send
        </button>
      </form>
    </aside>
  );
}
