import { useEffect, useState } from "react";
import { CircleHelp, X } from "lucide-react";
import { api } from "./api";
import { renderMarkdown } from "./markdown";
import { Loading } from "./States";

// The help for a workflow, in a panel over the page. The text is served by
// Plenum (`/api/help/<topic>`) from the same files the agent answers from —
// explanations live there, not on the screens (decisions 2026-11-10).

export default function HelpButton({ topic }: { topic: string }) {
  const [has, setHas] = useState(false);
  const [open, setOpen] = useState(false);
  const [text, setText] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setHas(false);
    setOpen(false);
    setText(null);
    api
      .help()
      .then((r) => live && setHas(r.topics.some((t) => t.topic === topic)))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [topic]);
  useEffect(() => {
    if (!open) return;
    if (text === null)
      api
        .help(topic)
        .then((r) => setText(r.text ?? ""))
        .catch((e) => setText(`Help could not be loaded: ${(e as Error).message}`));
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [open, topic, text]);
  if (!has) return null;
  return (
    <>
      <button className="agent-toggle" onClick={() => setOpen(true)}>
        <CircleHelp size={14} strokeWidth={1.75} aria-hidden="true" style={{ verticalAlign: "-2px" }} /> Help
      </button>
      {open ? (
        <div className="helpdoc-backdrop" onClick={() => setOpen(false)}>
          <div className="helpdoc" role="dialog" aria-label="Help" onClick={(e) => e.stopPropagation()}>
            <button className="x helpdoc-close" onClick={() => setOpen(false)} aria-label="close help">
              <X size={16} strokeWidth={2} />
            </button>
            {text === null ? <Loading /> : renderMarkdown(text)}
          </div>
        </div>
      ) : null}
    </>
  );
}
