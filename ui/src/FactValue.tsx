// A fact's value as text, where a web address is a link (0.45.0): a
// document, a drawing or a submittal kept elsewhere. Only http:// and
// https:// become links; anything else is shown as typed.
export const isWebAddress = (v: unknown): v is string =>
  typeof v === "string" && /^https?:\/\/\S+$/i.test(v.trim());

export default function FactValue({ value, unit }: { value: unknown; unit?: string | null }) {
  const text = String(value);
  return (
    <>
      {isWebAddress(value) ? (
        <a
          href={value.trim()}
          target="_blank"
          rel="noopener noreferrer"
          onClick={(e) => e.stopPropagation()}
          data-tip="opens in a new tab"
        >
          {text}
        </a>
      ) : (
        text
      )}
      {unit ? <span className="muted"> {unit}</span> : null}
    </>
  );
}
