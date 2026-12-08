import type { ReactNode } from "react";

// The little Markdown Plenum shows: the help files and a building's wiki page.

// **bold**, *italic*, `code`
function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    if (t.startsWith("**")) out.push(<b key={m.index}>{t.slice(2, -2)}</b>);
    else if (t.startsWith("`")) out.push(<code key={m.index}>{t.slice(1, -1)}</code>);
    else out.push(<i key={m.index}>{t.slice(1, -1)}</i>);
    last = m.index + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

// The Markdown the help files use: headings, paragraphs, bullet and numbered
// lists (one level of nesting), and simple tables. Nothing else: no HTML and
// no links, so text a person typed (a wiki page) is safe to show with it.
export function renderMarkdown(md: string): ReactNode[] {
  const lines = md.split("\n");
  const out: ReactNode[] = [];
  let i = 0;
  const key = () => out.length;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    const h = /^(#{1,3}) (.*)$/.exec(line);
    if (h) {
      const Tag = (["h1", "h2", "h3"] as const)[h[1].length - 1];
      out.push(<Tag key={key()}>{inline(h[2])}</Tag>);
      i++;
      continue;
    }
    if (line.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        const cells = lines[i].split("|").slice(1, -1).map((c) => c.trim());
        if (!cells.every((c) => /^:?-+:?$/.test(c))) rows.push(cells);
        i++;
      }
      out.push(
        <table key={key()} className="checks thin">
          <thead>
            <tr>{rows[0].map((c, j) => <th key={j}>{inline(c)}</th>)}</tr>
          </thead>
          <tbody>
            {rows.slice(1).map((r, k) => (
              <tr key={k}>{r.map((c, j) => <td key={j}>{inline(c)}</td>)}</tr>
            ))}
          </tbody>
        </table>,
      );
      continue;
    }
    const item = /^(\s*)(-|\d+\.) (.*)$/;
    if (item.test(line)) {
      const ordered = /^\d+\./.test(line.trim());
      const items: { text: string; sub: string[] }[] = [];
      while (i < lines.length && item.test(lines[i])) {
        const m = item.exec(lines[i])!;
        if (m[1].length >= 2 && items.length) items[items.length - 1].sub.push(m[3]);
        else items.push({ text: m[3], sub: [] });
        i++;
      }
      const List = ordered ? "ol" : "ul";
      out.push(
        <List key={key()}>
          {items.map((it, k) => (
            <li key={k}>
              {inline(it.text)}
              {it.sub.length ? <ul>{it.sub.map((s, j) => <li key={j}>{inline(s)}</li>)}</ul> : null}
            </li>
          ))}
        </List>,
      );
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,3} |\||\s*(-|\d+\.) )/.test(lines[i])) para.push(lines[i++]);
    out.push(<p key={key()}>{inline(para.join(" "))}</p>);
  }
  return out;
}
