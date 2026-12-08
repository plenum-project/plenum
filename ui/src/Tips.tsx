import { useEffect, useState } from "react";

// Tooltips that actually show. The browser's own (`title`) wait a second or
// more and some embedded browsers never show them; these appear on hover for
// anything carrying `data-tip`. One listener for the whole app; the tip is
// drawn fixed, so a scrolling panel cannot clip it.
export default function Tips() {
  const [tip, setTip] = useState<{ text: string; x: number; y: number; above: boolean } | null>(null);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const over = (e: MouseEvent) => {
      const el = (e.target as Element | null)?.closest?.("[data-tip]") as HTMLElement | null;
      clearTimeout(timer);
      if (!el || !el.dataset.tip) return setTip(null);
      const text = el.dataset.tip;
      timer = setTimeout(() => {
        const r = el.getBoundingClientRect();
        const above = r.bottom + 60 > window.innerHeight;
        const x = Math.min(Math.max(r.left + r.width / 2, 140), window.innerWidth - 140);
        setTip({ text, x, y: above ? r.top - 6 : r.bottom + 6, above });
      }, 250);
    };
    const hide = () => {
      clearTimeout(timer);
      setTip(null);
    };
    document.addEventListener("mouseover", over);
    document.addEventListener("mousedown", hide);
    document.addEventListener("scroll", hide, true);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("mouseover", over);
      document.removeEventListener("mousedown", hide);
      document.removeEventListener("scroll", hide, true);
    };
  }, []);
  if (!tip) return null;
  return (
    <div className={"tip" + (tip.above ? " above" : "")} style={{ left: tip.x, top: tip.y }} role="tooltip">
      {tip.text}
    </div>
  );
}
