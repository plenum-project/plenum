import { useCallback, useEffect, useRef, useState } from "react";

// What the two diagrams share (0.11.8): how wide a box must be to show its
// text, undo, and the keys.

// --- widths -----------------------------------------------------------------
// A box is as wide as what is written in it, so nothing is cut off. Measured
// with the page's own font; the widths go to the layout, which needs a size
// for every box before anything is drawn.

let ctx: CanvasRenderingContext2D | null = null;
let family = "";
const cache = new Map<string, number>();

export function textWidth(text: string, px: number, bold = false): number {
  if (!text) return 0;
  const key = `${bold ? "b" : "n"}${px}/${text}`;
  const hit = cache.get(key);
  if (hit !== undefined) return hit;
  if (!ctx) {
    ctx = document.createElement("canvas").getContext("2d");
    family = getComputedStyle(document.body).fontFamily || "sans-serif";
  }
  let w: number;
  if (ctx) {
    ctx.font = `${bold ? "700 " : ""}${px}px ${family}`;
    w = ctx.measureText(text).width;
  } else {
    w = text.length * px * 0.58; // no canvas: an estimate that errs wide
  }
  cache.set(key, w);
  return w;
}

/** A box's width: the widest of its lines plus `pad`, between `min` and `max`. */
export function fitWidth(lines: number[], pad: number, min: number, max = 440): number {
  return Math.round(Math.min(max, Math.max(min, Math.max(0, ...lines) + pad)));
}

// --- keys -------------------------------------------------------------------

/** Is the keystroke meant for a field the person is typing in? */
export function typing(e: KeyboardEvent): boolean {
  const t = e.target as HTMLElement | null;
  if (!t) return false;
  const tag = t.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || t.isContentEditable;
}

/** Delete or Backspace, anywhere but in a field: `act` is called while `on`. */
export function useDeleteKey(on: boolean, act: () => void) {
  const latest = useRef(act);
  latest.current = act;
  useEffect(() => {
    if (!on) return;
    const down = (e: KeyboardEvent) => {
      if ((e.key !== "Delete" && e.key !== "Backspace") || typing(e) || e.metaKey || e.ctrlKey || e.altKey) return;
      e.preventDefault();
      latest.current();
    };
    window.addEventListener("keydown", down);
    return () => window.removeEventListener("keydown", down);
  }, [on]);
}

// --- undo -------------------------------------------------------------------
// The last things done on a diagram — a box moved, a link drawn, a link
// removed — taken back one at a time, newest first. Kept for the page as it is
// open: leaving the page, or changing what is shown, forgets them. What is
// undone is done again by doing it; there is no redo.

export type Undoable = { what: string; undo: () => void | Promise<void> };

export function useUndo(enabled: boolean) {
  const stack = useRef<Undoable[]>([]);
  const [top, setTop] = useState<string | null>(null);
  const busy = useRef(false);

  const push = useCallback((u: Undoable) => {
    stack.current.push(u);
    if (stack.current.length > 50) stack.current.shift();
    setTop(u.what);
  }, []);
  const clear = useCallback(() => {
    stack.current = [];
    setTop(null);
  }, []);
  const undo = useCallback(async () => {
    if (busy.current) return;
    const u = stack.current.pop();
    setTop(stack.current.length ? stack.current[stack.current.length - 1].what : null);
    if (!u) return;
    busy.current = true;
    try {
      await u.undo();
    } finally {
      busy.current = false;
    }
  }, []);

  useEffect(() => {
    if (!enabled) return;
    const down = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== "z" || !(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || typing(e)) return;
      e.preventDefault();
      void undo();
    };
    window.addEventListener("keydown", down);
    return () => window.removeEventListener("keydown", down);
  }, [enabled, undo]);

  return { push, undo, clear, what: top };
}

/** Where boxes were put, and whether anything was: what a move is undone to. */
export type Places = { placed: Record<string, [number, number]>; arranged: boolean };
