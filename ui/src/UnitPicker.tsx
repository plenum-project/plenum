import { useEffect, useRef, useState } from "react";
import { api, type Unit } from "./api";

// A unit is picked from Plenum's list, never typed free (decisions 2026-11-09,
// 0.7.3): type a few characters — a symbol, a name, any spelling Plenum knows
// — and choose. What is not chosen from the list is not kept, so one unit
// cannot end up spelled two ways.
export default function UnitPicker({
  value,
  onChange,
  placeholder = "type to find a unit",
  autoFocus = false,
}: {
  value: string; // a symbol from the list, or "" for none
  onChange: (symbol: string) => void;
  placeholder?: string;
  autoFocus?: boolean;
}) {
  const [text, setText] = useState(value);
  const [open, setOpen] = useState(false);
  const [found, setFound] = useState<Unit[]>([]);
  const [at, setAt] = useState(0);
  const seq = useRef(0);
  useEffect(() => setText(value), [value]);
  useEffect(() => {
    if (!open) return;
    const mine = ++seq.current;
    const t = setTimeout(() => {
      api
        .units(text.trim() === value ? "" : text.trim(), 12)
        .then((r) => {
          if (mine === seq.current) {
            setFound(r.units);
            setAt(0);
          }
        })
        .catch(() => {});
    }, 120);
    return () => clearTimeout(t);
  }, [text, open, value]);

  function choose(u: Unit | null) {
    onChange(u ? u.symbol : "");
    setText(u ? u.symbol : "");
    setOpen(false);
  }
  // leaving without choosing: an exact symbol counts, an emptied box clears, anything else goes back
  function leave() {
    setOpen(false);
    const t = text.trim();
    if (t === value) return;
    if (t === "") return onChange("");
    const exact = found.find((u) => u.symbol === t);
    if (exact) return choose(exact);
    setText(value);
  }
  return (
    <span className="unit-picker">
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
            setText(value);
            setOpen(false);
          }
        }}
      />
      {open ? (
        <div className="unit-list">
          {found.length === 0 ? (
            <div className="muted small" style={{ padding: "4px 8px" }}>
              {text.trim() ? "no unit matches — it is not in the list" : "…"}
            </div>
          ) : (
            found.map((u, i) => (
              <div
                key={u.symbol}
                className={"unit-row" + (i === at ? " at" : "")}
                onMouseDown={(e) => {
                  e.preventDefault();
                  choose(u);
                }}
                onMouseEnter={() => setAt(i)}
              >
                <b>{u.symbol}</b>
                <span>{u.name}</span>
                <span className="muted">{u.quantity}</span>
              </div>
            ))
          )}
        </div>
      ) : null}
    </span>
  );
}
