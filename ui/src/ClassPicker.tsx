import { useEffect, useRef, useState } from "react";
import { api, type ClassKind, type ClassOption } from "./api";

// What a thing is comes from Brick's list, never typed free (decisions
// 2026-11-09): type a few letters of the class — "chill pl", "vav" — and
// choose. Same behaviour as the unit picker, for the same reason: one kind of
// equipment cannot end up named two ways.
export default function ClassPicker({
  kind = "Equipment",
  under,
  value,
  onChange,
  placeholder = "type to find a type",
  autoFocus = false,
}: {
  kind?: ClassKind;
  under?: string; // only this class and what descends from it: "brick:Loop"
  value: ClassOption | null;
  onChange: (c: ClassOption | null) => void;
  placeholder?: string;
  autoFocus?: boolean;
}) {
  const shown = value?.label ?? "";
  const [text, setText] = useState(shown);
  const [open, setOpen] = useState(false);
  const [found, setFound] = useState<ClassOption[]>([]);
  const [loaded, setLoaded] = useState(true);
  const [near, setNear] = useState(false); // `found` holds the nearest classes, not matches (0.45.0)
  const [at, setAt] = useState(0);
  const seq = useRef(0);
  useEffect(() => setText(shown), [shown]);
  useEffect(() => {
    if (!open) return;
    const mine = ++seq.current;
    // nothing typed: the whole list, A to Z; typed: the best matches first
    const typed = text.trim() === shown ? "" : text.trim();
    const t = setTimeout(() => {
      api
        .brickClasses(kind, typed, typed ? 40 : 200, under)
        .then((r) => {
          if (mine === seq.current) {
            const nearest = !r.classes.length && (r.suggestions ?? []).length > 0;
            setFound(nearest ? r.suggestions! : r.classes);
            setNear(nearest);
            setLoaded(r.loaded);
            setAt(0);
          }
        })
        .catch(() => {});
    }, 120);
    return () => clearTimeout(t);
  }, [text, open, shown, kind, under]);

  function choose(c: ClassOption) {
    onChange(c);
    setText(c.label);
    setOpen(false);
  }
  // leaving without choosing: an exact name counts, anything else goes back
  function leave() {
    setOpen(false);
    const t = text.trim().toLowerCase();
    if (t === shown.toLowerCase()) return;
    const exact = near ? undefined : found.find((c) => c.label.toLowerCase() === t);
    if (exact) return choose(exact);
    setText(shown);
  }
  return (
    <span className="unit-picker class-picker">
      <input
        value={text}
        autoFocus={autoFocus}
        placeholder={placeholder}
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setText(e.target.value);
          setOpen(true);
        }}
        onBlur={() => setTimeout(leave, 150)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setAt(Math.min(at + 1, found.length - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setAt(Math.max(at - 1, 0));
          } else if (e.key === "Enter" && open && found[at]) {
            e.preventDefault();
            choose(found[at]);
          } else if (e.key === "Escape") {
            setText(shown);
            setOpen(false);
          }
        }}
      />
      {open ? (
        <div className="unit-list">
          {near ? (
            <div className="muted small" style={{ padding: "4px 8px" }}>
              No type “{text.trim()}” in Brick. The nearest:
            </div>
          ) : null}
          {found.length === 0 ? (
            <div className="muted small" style={{ padding: "4px 8px" }}>
              {text.trim() ? "no type matches — it is not in Brick's list" : "…"}
            </div>
          ) : (
            found.map((c, i) => (
              <div
                key={c.curie}
                className={"unit-row class-row" + (i === at ? " at" : "")}
                title={c.curie}
                onMouseDown={(e) => {
                  e.preventDefault();
                  choose(c);
                }}
                onMouseEnter={() => setAt(i)}
              >
                <b>{c.label}</b>
                <span className="muted">{c.parent && c.parent !== c.label ? c.parent : ""}</span>
              </div>
            ))
          )}
          {!loaded ? (
            <div className="muted small" style={{ padding: "4px 8px" }}>
              Brick is not loaded on this host — run <code>plenum brick-load</code>.
            </div>
          ) : null}
        </div>
      ) : null}
    </span>
  );
}
