import { Children, Fragment, useState, type CSSProperties, type PointerEvent as RPointerEvent, type ReactNode } from "react";

// Windows a person can resize (0.17.7). Two or three windows side by side
// get a grip in the gap between each pair: drag it and one window grows as
// its neighbour shrinks. Double-click a grip to go back to the page's own
// sizes. The sizes are the browser's, per page and per number of windows.

const GRIP = 18; // the gap between windows, which the grip fills
const MIN = 200; // no window is dragged narrower than this

function read(key: string, count: number): number[] | null {
  try {
    const v = JSON.parse(localStorage.getItem(key) ?? "null");
    return Array.isArray(v) && v.length === count && v.every((n) => typeof n === "number" && n > 0) ? v : null;
  } catch {
    return null;
  }
}

function dragging(cursor: string, move: (e: PointerEvent) => void, done: () => void) {
  const up = () => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    done();
  };
  document.body.style.cursor = cursor;
  document.body.style.userSelect = "none";
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

export function SplitPanes({
  id,
  className,
  sizes,
  children,
}: {
  id: string; // which page (and which of its views): the sizes are kept under it
  className: string;
  sizes: number[]; // the page's own proportions, one per window
  children: ReactNode;
}) {
  const panes = Children.toArray(children);
  const key = `plenum.split.${id}.${panes.length}`;
  // by key, so a page that changes view keeps each view's sizes without
  // its windows being built again
  const [set, setSet] = useState<Record<string, number[] | null>>({});
  const own = sizes.length === panes.length ? sizes : panes.map(() => 1);
  const fr = (key in set ? set[key] : read(key, panes.length)) ?? own;

  function start(i: number, e: RPointerEvent<HTMLDivElement>) {
    e.preventDefault();
    const grid = e.currentTarget.parentElement;
    if (!grid) return;
    const widths = Array.from(grid.children)
      .filter((c) => !c.classList.contains("split-grip"))
      .map((c) => c.getBoundingClientRect().width);
    const pair = widths[i] + widths[i + 1];
    if (!(pair > 2 * MIN)) return;
    const x0 = e.clientX;
    let latest: number[] | null = null;
    dragging(
      "col-resize",
      (ev) => {
        const next = [...widths];
        next[i] = Math.min(Math.max(widths[i] + ev.clientX - x0, MIN), pair - MIN);
        next[i + 1] = pair - next[i];
        const unit = next.reduce((s, v) => s + v, 0) / next.length;
        latest = next.map((v) => Math.round((v / unit) * 1000) / 1000);
        setSet((s) => ({ ...s, [key]: latest }));
      },
      () => {
        if (latest) localStorage.setItem(key, JSON.stringify(latest));
      },
    );
  }
  function reset() {
    localStorage.removeItem(key);
    setSet((s) => ({ ...s, [key]: null }));
  }

  const style: CSSProperties = {
    gridTemplateColumns: fr.map((f) => `minmax(${MIN}px, ${f}fr)`).join(` ${GRIP}px `),
    columnGap: 0,
  };
  return (
    <div className={className} style={style}>
      {panes.map((p, i) => (
        <Fragment key={i}>
          {i ? (
            <div
              className="split-grip"
              role="separator"
              aria-orientation="vertical"
              title="drag to resize; double-click to reset"
              onPointerDown={(e) => start(i - 1, e)}
              onDoubleClick={reset}
            />
          ) : null}
          {p}
        </Fragment>
      ))}
    </div>
  );
}

// One window above another (Data sources: the device list over a device's
// points). `pct` is the upper window's share of the height; null until a
// person has dragged, so the page's own sizing stands until then.
export function useRowSplit(id: string) {
  const key = `plenum.split.${id}.rows`;
  const [pct, setPct] = useState<number | null>(() => {
    const v = Number(localStorage.getItem(key));
    return v >= 10 && v <= 90 ? v : null;
  });
  function start(e: RPointerEvent<HTMLDivElement>) {
    e.preventDefault();
    const box = e.currentTarget.parentElement?.getBoundingClientRect();
    if (!box || box.height < 2 * 80) return;
    let latest: number | null = null;
    dragging(
      "row-resize",
      (ev) => {
        latest = Math.round(Math.min(Math.max(((ev.clientY - box.top) / box.height) * 100, 10), 90) * 10) / 10;
        setPct(latest);
      },
      () => {
        if (latest !== null) localStorage.setItem(key, String(latest));
      },
    );
  }
  function reset() {
    localStorage.removeItem(key);
    setPct(null);
  }
  const grip = (
    <div
      className="split-grip rows"
      role="separator"
      aria-orientation="horizontal"
      title="drag to resize; double-click to reset"
      onPointerDown={start}
      onDoubleClick={reset}
    />
  );
  return { pct, grip };
}
