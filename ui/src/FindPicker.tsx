import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

// A long list is found, not scrolled (0.25.1): type a few words, narrow by
// kind, choose. One box for what a virtual point belongs to, for the points
// its formula reads and for what a template's formula can name. The list is
// the caller's, already loaded: every keystroke filters in the page.

export type FindRow = {
  id: string;
  name: string;
  group: string; // a key of `groups`
  detail?: string; // said after the name: its type, its owner
  end?: string; // at the row's right: a unit, a count
  dim?: boolean; // shown, but said to be less use: a point with nothing in the store
  hay?: string; // more to match on than the name and detail
};

const SHOWN = 150; // rows drawn at once: more than that is typed down, not scrolled

// every word typed is somewhere in the row: "ahu 3 supply" finds AHU-3's supply fan
function finds(text: string, hay: string): boolean {
  const h = hay.toLowerCase();
  return text
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((w) => h.includes(w));
}

export default function FindPicker({
  rows,
  groups,
  value,
  onChoose,
  placeholder,
  label,
  disabled = false,
  stay = false,
  scope,
  none = "nothing matches",
  id,
}: {
  rows: FindRow[];
  groups: [string, string][]; // key and heading, in the order shown
  value?: string | null; // the chosen row's id: its name fills the box (not with `stay`)
  onChoose: (row: FindRow) => void;
  placeholder: string;
  label: string; // for a screen reader
  disabled?: boolean;
  stay?: boolean; // stays open after a choice, to choose several
  scope?: ReactNode; // a line above the kinds: a switch the caller draws
  none?: string;
  id?: string;
}) {
  const chosen = value ? rows.find((r) => r.id === value) : undefined;
  const shown = stay ? "" : (chosen?.name ?? "");
  const [text, setText] = useState(shown);
  const [open, setOpen] = useState(false);
  const [only, setOnly] = useState<string | null>(null);
  const [at, setAt] = useState(0);
  const root = useRef<HTMLSpanElement>(null);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => setText(shown), [shown]);

  const typed = text.trim() === shown ? "" : text.trim();
  const matched = useMemo(
    () =>
      typed
        ? rows.filter((r) =>
            finds(typed, `${r.name} ${r.detail ?? ""} ${r.hay ?? ""}`),
          )
        : rows,
    [rows, typed],
  );
  const counts = useMemo(() => {
    const n = new Map<string, number>();
    for (const r of matched) n.set(r.group, (n.get(r.group) ?? 0) + 1);
    return n;
  }, [matched]);
  const kinds = groups.filter(([k]) => rows.some((r) => r.group === k));
  const kind = only && kinds.some(([k]) => k === only) ? only : null;
  // in the order of the headings, so the arrow keys walk what is drawn
  const found = useMemo(() => {
    const order = new Map(groups.map(([k], i) => [k, i]));
    const of = kind ? matched.filter((r) => r.group === kind) : matched;
    return [...of].sort(
      (a, b) => (order.get(a.group) ?? 99) - (order.get(b.group) ?? 99),
    );
  }, [matched, kind, groups]);
  const drawn = found.slice(0, SHOWN);
  useEffect(() => setAt(0), [typed, kind]);
  useEffect(() => {
    list.current
      ?.querySelector(".find-row.at")
      ?.scrollIntoView({ block: "nearest" });
  }, [at]);

  // near the foot of a panel the list would open out of sight: bring it in
  useEffect(() => {
    if (open)
      root.current
        ?.querySelector(".find-list")
        ?.scrollIntoView({ block: "nearest" });
  }, [open]);

  // a click on a kind or the caller's switch is inside: only leaving the whole box closes it
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) {
        setOpen(false);
        setText(shown);
      }
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open, shown]);

  function choose(r: FindRow) {
    onChoose(r);
    if (stay) return;
    setText(r.name);
    setOpen(false);
  }
  const heading = new Map(groups);
  return (
    <span className="unit-picker find-picker" ref={root}>
      <input
        id={id}
        value={text}
        disabled={disabled}
        placeholder={placeholder}
        aria-label={label}
        role="combobox"
        aria-expanded={open}
        autoComplete="off"
        onFocus={(e) => {
          setOpen(true);
          e.target.select();
        }}
        onChange={(e) => {
          setText(e.target.value);
          setOpen(true);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setOpen(true);
            setAt(Math.min(at + 1, drawn.length - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setAt(Math.max(at - 1, 0));
          } else if (e.key === "Enter" && open && drawn[at]) {
            e.preventDefault();
            choose(drawn[at]);
          } else if (e.key === "Escape") {
            setText(shown);
            setOpen(false);
          } else if (e.key === "Tab") {
            setText(shown);
            setOpen(false);
          }
        }}
      />
      {open ? (
        <div className="unit-list find-list">
          {scope ? <div className="find-scope">{scope}</div> : null}
          {kinds.length > 1 ? (
            <div
              className="find-kinds"
              role="group"
              aria-label="narrow by kind"
            >
              <button
                type="button"
                className={"chip" + (kind ? "" : " on")}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setOnly(null)}
              >
                All <span className="muted">{matched.length}</span>
              </button>
              {kinds
                .filter(([k]) => kind === k || (counts.get(k) ?? 0) > 0)
                .map(([k, words]) => (
                  <button
                    type="button"
                    key={k}
                    className={"chip" + (kind === k ? " on" : "")}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => setOnly(kind === k ? null : k)}
                  >
                    {words} <span className="muted">{counts.get(k) ?? 0}</span>
                  </button>
                ))}
            </div>
          ) : null}
          <div className="find-rows" ref={list} role="listbox">
            {drawn.length === 0 ? (
              <div className="muted small find-note">{none}</div>
            ) : (
              drawn.map((r, i) => (
                <div key={r.id}>
                  {!kind &&
                  kinds.length > 1 &&
                  (i === 0 || drawn[i - 1].group !== r.group) ? (
                    <div className="find-head">
                      {heading.get(r.group) ?? r.group}
                    </div>
                  ) : null}
                  <div
                    role="option"
                    aria-selected={i === at}
                    className={
                      "unit-row find-row" +
                      (i === at ? " at" : "") +
                      (r.dim ? " dim" : "") +
                      (!stay && r.id === value ? " is" : "")
                    }
                    onMouseDown={(e) => {
                      e.preventDefault();
                      choose(r);
                    }}
                    onMouseEnter={() => setAt(i)}
                  >
                    <b>{r.name}</b>
                    <span className="muted find-detail">{r.detail ?? ""}</span>
                    <span className="muted">{r.end ?? ""}</span>
                  </div>
                </div>
              ))
            )}
            {found.length > drawn.length ? (
              <div className="muted small find-note">
                {found.length - drawn.length} more: type a few letters to narrow
                it
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </span>
  );
}
