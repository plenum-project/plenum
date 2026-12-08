import type { ReactNode } from "react";

// What a screen shows when it has nothing normal to show (0.17.1). One look
// and one place for each, on every screen:
//
// - Loading  asked, not answered yet
// - Empty    answered: there is nothing, and what to do about it
// - an error stays `<div className="err">`: the request failed, in its words
//
// `inline` sits in a row of text or controls; otherwise each fills the panel
// it is in.
export function Loading({ inline = false, label = "Loading" }: { inline?: boolean; label?: string }) {
  return (
    <span className={"loading" + (inline ? " inline" : "")} role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      {inline ? <span className="sr-only">{label}</span> : `${label}…`}
    </span>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}
