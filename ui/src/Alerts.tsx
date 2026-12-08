import { useEffect, useState } from "react";
import { alertsApi, type AlertField, type Alerts as AlertsDoc } from "./api";

// Alerts (0.25.0, docs/alerts.md): the foot of Diagnostics. Where a warning
// is sent once it has stood, and the last ones sent. The webhook's address
// and the mail password are write-only: the server never sends them back.

const LABEL: Record<string, { label: string; hint: string; placeholder?: string }> = {
  PLENUM_ALERT_WEBHOOK_URL: { label: "Webhook address", hint: "Plenum posts each alert here as JSON. A chat channel's incoming webhook, a paging service, or your own program.", placeholder: "https://…" },
  PLENUM_ALERT_EMAIL_TO: { label: "Email to", hint: "One address or several, with commas between.", placeholder: "ops@example.org, me@example.org" },
  PLENUM_SMTP_HOST: { label: "Mail server", hint: "The SMTP server that sends for you.", placeholder: "smtp.example.org" },
  PLENUM_SMTP_PORT: { label: "Port", hint: "Empty: 587 with STARTTLS, 465 with SSL, 25 with none.", placeholder: "587" },
  PLENUM_SMTP_SECURITY: { label: "Security", hint: "How the connection to the mail server is protected.", placeholder: "starttls" },
  PLENUM_SMTP_USER: { label: "Mail user", hint: "Empty when the server asks for no sign-in." },
  PLENUM_SMTP_PASSWORD: { label: "Mail password", hint: "Kept on the Plenum host and never shown again." },
  PLENUM_SMTP_FROM: { label: "From address", hint: "Empty: plenum@ this host's name.", placeholder: "plenum@example.org" },
  PLENUM_PUBLIC_URL: { label: "Plenum's address", hint: "Put in each alert as a link to this page.", placeholder: "https://plenum.example.org" },
};

function Field({ f, typed, onType }: { f: AlertField; typed: string | undefined; onType: (v: string) => void }) {
  const meta = LABEL[f.key] ?? { label: f.key, hint: "" };
  const locked = f.source === "server";
  const kept = f.secret ? (f.length ? `set (${f.length} characters)` : "") : (f.value ?? "");
  return (
    <label className="alert-field">
      <span>
        {meta.label}
        {locked ? <em> · set by the server</em> : f.source === "app" ? <em> · saved</em> : null}
      </span>
      {f.key === "PLENUM_SMTP_SECURITY" ? (
        <select aria-label={meta.label} disabled={locked} value={typed ?? (kept || "starttls")} onChange={(e) => onType(e.target.value)}>
          <option value="starttls">STARTTLS (the usual)</option>
          <option value="ssl">SSL</option>
          <option value="none">None</option>
        </select>
      ) : (
        <input
          type={f.key === "PLENUM_SMTP_PASSWORD" ? "password" : "text"}
          aria-label={meta.label}
          disabled={locked}
          autoComplete="off"
          value={typed ?? (f.secret ? "" : kept)}
          placeholder={f.secret && kept ? kept : meta.placeholder}
          onChange={(e) => onType(e.target.value)}
        />
      )}
      <small className="muted">{meta.hint}</small>
    </label>
  );
}

export default function Alerts() {
  const [doc, setDoc] = useState<AlertsDoc | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    alertsApi
      .read()
      .then(setDoc)
      .catch((e) => setMsg({ ok: false, text: e.message }));
  }, []);
  if (!doc) return msg ? <div className="err">{msg.text}</div> : null;
  const changed = Object.keys(draft).length > 0;
  const going = doc.webhook !== null || (doc.email_to.length > 0 && doc.mail_server !== null);
  const save = () => {
    setBusy(true);
    alertsApi
      .save(draft)
      .then((got) => {
        setDoc(got);
        setDraft({});
        setMsg(got.problems.length ? { ok: false, text: `Saved, but ${got.problems.join("; ")}.` } : { ok: true, text: "Saved." });
      })
      .catch((e) => setMsg({ ok: false, text: e.message }))
      .finally(() => setBusy(false));
  };
  const clear = (key: string) => {
    setBusy(true);
    alertsApi
      .save({ [key]: null })
      .then((got) => {
        setDoc(got);
        setMsg({ ok: true, text: "Removed." });
      })
      .catch((e) => setMsg({ ok: false, text: e.message }))
      .finally(() => setBusy(false));
  };
  const test = () => {
    setBusy(true);
    setMsg({ ok: true, text: "Sending a test…" });
    alertsApi
      .test()
      .then((t) => {
        const sent = t.sent_to.length ? `Test sent by ${t.sent_to.join(" and ")}.` : "";
        setMsg({ ok: t.ok, text: [sent, ...t.problems].filter(Boolean).join(" ") });
      })
      .catch((e) => setMsg({ ok: false, text: e.message }))
      .finally(() => setBusy(false));
  };
  const field = (key: string) => doc.fields.find((f) => f.key === key);
  const group = (keys: string[]) =>
    keys.map((k) => {
      const f = field(k);
      return f ? <Field key={k} f={f} typed={draft[k]} onType={(v) => setDraft((d) => ({ ...d, [k]: v }))} /> : null;
    });
  const secretSet = (key: string) => {
    const f = field(key);
    return f && f.source === "app" && f.length > 0;
  };
  return (
    <section className="panel diag-section" id="alerts">
      <h2>Alerts</h2>
      <p className="muted small">
        A warning that has stood for {doc.hold_minutes} minutes is sent out of Plenum, and sent once more when it has been gone for {doc.hold_minutes} minutes. Nothing is repeated in between. Plenum sends while its web service runs; if the whole host is down, nothing can.
      </p>
      <div className={going ? "diag-fine" : "diag-notice"} role="status">
        {going ? (
          <>
            Alerts go to{" "}
            {[doc.webhook ? `a webhook at ${doc.webhook}` : null, doc.email_to.length && doc.mail_server ? doc.email_to.join(", ") : null].filter(Boolean).join(" and ")}.
          </>
        ) : (
          "Alerts are not sent anywhere yet. Set a webhook, email, or both."
        )}
      </div>
      <div className="alert-form">
        <fieldset>
          <legend>Webhook</legend>
          {group(["PLENUM_ALERT_WEBHOOK_URL"])}
          {secretSet("PLENUM_ALERT_WEBHOOK_URL") ? (
            <button className="small" disabled={busy} onClick={() => clear("PLENUM_ALERT_WEBHOOK_URL")}>
              Remove the webhook
            </button>
          ) : null}
        </fieldset>
        <fieldset>
          <legend>Email</legend>
          {group(["PLENUM_ALERT_EMAIL_TO", "PLENUM_SMTP_HOST", "PLENUM_SMTP_PORT", "PLENUM_SMTP_SECURITY", "PLENUM_SMTP_USER", "PLENUM_SMTP_PASSWORD", "PLENUM_SMTP_FROM"])}
        </fieldset>
        <fieldset>
          <legend>In every alert</legend>
          {group(["PLENUM_PUBLIC_URL"])}
        </fieldset>
      </div>
      <div className="alert-actions">
        <button className="primary small" disabled={busy || !changed} onClick={save}>
          Save
        </button>
        <button className="small" disabled={busy || changed || !going} onClick={test} title={changed ? "Save first" : undefined}>
          Send a test
        </button>
        {msg ? <span className={msg.ok ? "muted small" : "err"}>{msg.text}</span> : null}
      </div>
      <h3>The last alerts</h3>
      {doc.recent.length ? (
        <table className="checks alert-recent">
          <thead>
            <tr>
              <th>Began</th>
              <th>Warning</th>
              <th>Now</th>
              <th>Sent</th>
            </tr>
          </thead>
          <tbody>
            {doc.recent.map((a) => (
              <tr key={`${a.warning_id}-${a.first_seen}`}>
                <td className="nowrap">{new Date(a.first_seen).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</td>
                <td>{a.text.charAt(0).toUpperCase() + a.text.slice(1)}</td>
                <td className="nowrap">
                  {a.state === "ended" && a.closed_at
                    ? `ended ${new Date(a.closed_at).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}`
                    : a.state === "standing"
                      ? "standing"
                      : "held"}
                </td>
                <td>
                  {a.told}
                  {a.error ? <div className="err small">{a.error}</div> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="muted small">None yet. An alert appears here when a warning has stood for {doc.hold_minutes} minutes.</p>
      )}
    </section>
  );
}
