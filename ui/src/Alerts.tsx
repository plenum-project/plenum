import { useEffect, useState } from "react";
import { alertsApi, type AlertField, type Alerts as AlertsDoc } from "./api";

// Alerts (0.25.0, docs/alerts.md): the foot of Diagnostics. Where a warning
// is sent once it has stood, and the last ones sent. The webhook's address
// and the mail password are write-only: the server never sends them back.

type Meta = { label: string; hint: string; placeholder?: string; options?: [string, string][] };
const LABEL: Record<string, Meta> = {
  PLENUM_ALERT_EMAIL_TO: { label: "Email addresses", hint: "The people who should get the alerts. One address, or several with commas between.", placeholder: "ops@example.org, me@example.org" },
  PLENUM_SMTP_HOST: { label: "Mail server", hint: "The name of your organization's mail server.", placeholder: "smtp.example.org" },
  PLENUM_SMTP_PORT: { label: "Port", hint: "Leave empty for the usual one: 587 with STARTTLS, 465 with SSL, 25 with none.", placeholder: "587" },
  PLENUM_SMTP_SECURITY: {
    label: "Security",
    hint: "How the connection is protected. Your mail server's instructions say which.",
    options: [
      ["starttls", "STARTTLS (the usual)"],
      ["ssl", "SSL"],
      ["none", "None"],
    ],
  },
  PLENUM_SMTP_USER: { label: "User name", hint: "The account that signs in to the mail server. Leave empty if it asks for none." },
  PLENUM_SMTP_PASSWORD: { label: "Password", hint: "That account's password. Kept on the Plenum host and never shown again." },
  PLENUM_SMTP_FROM: { label: "From address", hint: "The address the alerts come from, usually the account's own.", placeholder: "plenum@example.org" },
  PLENUM_M365_TENANT: { label: "Tenant ID", hint: "Your organization's ID in Microsoft. It is on the app registration's Overview page.", placeholder: "00000000-0000-0000-0000-000000000000" },
  PLENUM_M365_CLIENT_ID: { label: "Application ID", hint: "The app registration's Application (client) ID, on the same page.", placeholder: "00000000-0000-0000-0000-000000000000" },
  PLENUM_M365_CLIENT_SECRET: { label: "Client secret", hint: "The secret's Value, not its Secret ID. Kept on the Plenum host and never shown again." },
  PLENUM_M365_SENDER: { label: "Send as", hint: "The mailbox the alerts come from.", placeholder: "plenum@example.org" },
  PLENUM_ALERT_WEBHOOK_URL: { label: "Webhook address", hint: "Plenum posts each alert here. Your chat or paging tool gives you this address.", placeholder: "https://…" },
  PLENUM_PUBLIC_URL: { label: "Plenum's address", hint: "The address you open Plenum at. Each alert links to it. Leave empty for no link.", placeholder: "https://plenum.example.org" },
};

// How an organization sends. Another way is a row here, its boxes above, and
// a row in EMAIL_WAYS on the server (src/plenum/ops/alerts.py).
const WAYS: { id: string; name: string; when: string; keys: string[]; note?: string }[] = [
  {
    id: "mail-server",
    name: "Mail server",
    when: "You have a mail server's name, and usually an account that signs in to it (SMTP).",
    keys: ["PLENUM_SMTP_HOST", "PLENUM_SMTP_PORT", "PLENUM_SMTP_SECURITY", "PLENUM_SMTP_USER", "PLENUM_SMTP_PASSWORD", "PLENUM_SMTP_FROM"],
  },
  {
    id: "microsoft365",
    name: "Microsoft 365",
    when: "Your mail is in Microsoft 365 and you have an app registration that may send.",
    keys: ["PLENUM_M365_TENANT", "PLENUM_M365_CLIENT_ID", "PLENUM_M365_CLIENT_SECRET", "PLENUM_M365_SENDER"],
    note: "The app registration needs the application permission Mail.Send, with admin consent. It sends over HTTPS, so it works where a mail server is blocked.",
  },
  {
    id: "webhook",
    name: "Webhook",
    when: "Send to a chat channel, a paging service or your own program instead of email.",
    keys: ["PLENUM_ALERT_WEBHOOK_URL"],
  },
];
const WAY = "PLENUM_ALERT_SEND_BY";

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
      {meta.options ? (
        <select aria-label={meta.label} disabled={locked} value={typed ?? (kept || meta.options[0][0])} onChange={(e) => onType(e.target.value)}>
          {meta.options.map(([v, name]) => (
            <option key={v} value={v}>
              {name}
            </option>
          ))}
        </select>
      ) : (
        <input
          type={f.secret && f.key !== "PLENUM_ALERT_WEBHOOK_URL" ? "password" : "text"}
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
  const field = (key: string) => doc.fields.find((f) => f.key === key);
  const way = draft[WAY] ?? doc.way;
  const picked = WAYS.find((w) => w.id === way);
  const wayLocked = field(WAY)?.source === "server";
  const webhookOn = field("PLENUM_ALERT_WEBHOOK_URL")?.source === "app" && doc.webhook !== null;
  const going = [doc.email_by ? `${doc.email_to.join(", ")}, through ${doc.email_by}` : null, doc.webhook ? `a webhook at ${doc.webhook}` : null].filter(Boolean);
  // this page's own address is the usual answer, so it is filled in until one is saved
  const origin = field("PLENUM_PUBLIC_URL")?.source || !window.location.protocol.startsWith("https") ? undefined : window.location.origin;
  const typed = (key: string) => draft[key] ?? (key === "PLENUM_PUBLIC_URL" ? origin : undefined);
  const type = (key: string, v: string) => {
    setDraft((d) => ({ ...d, [key]: v }));
    setMsg(null);
  };
  const run = (work: Promise<{ ok: boolean; text: string }>) => {
    setBusy(true);
    work
      .then(setMsg)
      .catch((e) => setMsg({ ok: false, text: e.message }))
      .finally(() => setBusy(false));
  };
  const say = (text: string) => text.charAt(0).toUpperCase() + text.slice(1) + (/[.?!]$/.test(text) ? "" : ".");
  const save = async () => {
    const changes: Record<string, string> = { ...draft };
    if (!wayLocked) changes[WAY] = way;
    if (draft.PLENUM_PUBLIC_URL === undefined && origin) changes.PLENUM_PUBLIC_URL = origin;
    const got = await alertsApi.save(changes);
    setDoc(got);
    setDraft({});
    return got.problems.length ? { ok: false, text: `Saved, but not ready to send. ${got.problems.map(say).join(" ")}` } : { ok: true, text: "Saved." };
  };
  const saveAndTest = async () => {
    setMsg({ ok: true, text: "Saving and sending a test…" });
    const saved = await save();
    if (!saved.ok) return saved;
    const t = await alertsApi.test();
    const sent = [
      t.sent_to.includes("email") ? "Test email sent. Look in the inbox; it can take a minute." : null,
      t.sent_to.includes("webhook") ? "The webhook took the test." : null,
    ].filter(Boolean);
    return { ok: t.ok, text: [...sent, ...(t.problems.length ? ["The test did not go through.", ...t.problems.map(say)] : [])].join(" ") };
  };
  const stopWebhook = async () => {
    setDoc(await alertsApi.save({ PLENUM_ALERT_WEBHOOK_URL: null }));
    return { ok: true, text: "Alerts no longer go to the webhook." };
  };
  const group = (keys: string[]) =>
    keys.map((k) => {
      const f = field(k);
      return f ? <Field key={k} f={f} typed={typed(k)} onType={(v) => type(k, v)} /> : null;
    });
  return (
    <section className="panel diag-section" id="alerts">
      <h2>Alerts</h2>
      <p className="muted small">When something on this page needs attention for {doc.hold_minutes} minutes, Plenum sends one message, and one more when it is over.</p>
      <div className={going.length ? "diag-fine" : "diag-notice"} role="status">
        {going.length ? `Alerts go to ${going.join(", and to ")}.` : "Alerts are not sent anywhere yet. Fill in the steps below."}
      </div>
      <div className="alert-steps">
        <section>
          <h3>1. Who gets the alerts?</h3>
          {way === "webhook" ? (
            <p className="muted small">Whoever sees the webhook&apos;s channel. No email addresses are needed.</p>
          ) : (
            <div className="alert-boxes">{group(["PLENUM_ALERT_EMAIL_TO"])}</div>
          )}
        </section>
        <section>
          <h3>2. How does your organization send email?</h3>
          <div className="alert-ways" role="radiogroup" aria-label="How does your organization send email?">
            {WAYS.map((w) => (
              <label key={w.id} className={w.id === way ? "on" : undefined}>
                <input type="radio" name="alert-way" checked={w.id === way} disabled={wayLocked || busy} onChange={() => type(WAY, w.id)} />
                <span>
                  <strong>{w.name}</strong>
                  <small className="muted">{w.when}</small>
                </span>
              </label>
            ))}
          </div>
          {picked ? (
            <>
              {picked.note ? <p className="muted small">{picked.note}</p> : null}
              <div className="alert-boxes">{group(picked.keys)}</div>
            </>
          ) : null}
          {webhookOn ? (
            <p className="small">
              {way === "webhook" ? "The webhook is on. " : `Alerts also go to the webhook at ${doc.webhook}. `}
              <button className="small" disabled={busy} onClick={() => run(stopWebhook())}>
                Stop sending to the webhook
              </button>
            </p>
          ) : null}
        </section>
        {picked ? (
          <section>
            <h3>3. Try it</h3>
            <div className="alert-boxes">{group(["PLENUM_PUBLIC_URL"])}</div>
            <div className="alert-actions">
              <button className="primary small" disabled={busy} onClick={() => run(saveAndTest())}>
                Save and send me a test
              </button>
              <button className="small" disabled={busy} onClick={() => run(save())}>
                Save only
              </button>
            </div>
            {msg ? (
              <div className={msg.ok ? "diag-fine" : "diag-notice"} role="status">
                {msg.text}
              </div>
            ) : null}
          </section>
        ) : msg ? (
          <div className="diag-notice">{msg.text}</div>
        ) : null}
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
