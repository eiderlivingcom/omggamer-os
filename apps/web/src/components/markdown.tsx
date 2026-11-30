import type { ReactNode } from "react";

/** AI descriptions as the store shows them: ## / ### headings, paragraphs, lists, tables and **bold**.
 * Rendered as React elements (never as HTML), matching app/ai/markup.py on the API. */
function inline(text: string, key: string): ReactNode[] {
  const clean = text.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1").replace(/`([^`]+)`/g, "$1");
  return clean.split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
      <strong key={`${key}-${i}`} className="font-semibold text-ink-900">{part.slice(2, -2)}</strong>
    ) : (
      part.replace(/\*\*/g, "")
    ),
  );
}

const cells = (row: string) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
const isSep = (row: string) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(row);

export function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const out: ReactNode[] = [];
  let para: string[] = [];
  let list: { tag: "ul" | "ol"; items: string[] } | null = null;
  const flush = () => {
    if (para.length) {
      out.push(<p key={`p${out.length}`}>{inline(para.join(" "), `p${out.length}`)}</p>);
      para = [];
    }
    if (list) {
      const L = list.tag;
      out.push(
        <L key={`l${out.length}`} className={L === "ul" ? "list-disc space-y-0.5 pl-5" : "list-decimal space-y-0.5 pl-5"}>
          {list.items.map((it, i) => <li key={i}>{inline(it, `li${out.length}-${i}`)}</li>)}
        </L>,
      );
      list = null;
    }
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i] ?? "";
    if (!line.trim() || /^\s*([-*_—–=]\s*)+$/.test(line)) {
      flush();
      continue;
    }
    const h = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
    if (h) {
      flush();
      const level = Math.min(4, Math.max(2, (h[1] ?? "##").length));
      const cls = level === 2 ? "text-base font-semibold text-ink-900" : level === 3 ? "text-sm font-semibold text-ink-900" : "text-sm font-medium text-ink-900";
      const H = `h${level}` as "h2" | "h3" | "h4";
      out.push(<H key={`h${out.length}`} className={cls}>{inline(h[2] ?? "", `h${out.length}`)}</H>);
      continue;
    }
    if (line.trimStart().startsWith("|")) {
      flush();
      const rows: string[] = [];
      while (i < lines.length && (lines[i] ?? "").trimStart().startsWith("|")) rows.push(lines[i++] ?? "");
      i--;
      const head = rows.length > 1 && isSep(rows[1] ?? "") ? cells(rows[0] ?? "") : null;
      const body = (head ? rows.slice(2) : rows).filter((r) => !isSep(r));
      out.push(
        <table key={`t${out.length}`} className="w-full border-collapse text-left text-xs">
          {head && (
            <thead>
              <tr>{head.map((c, k) => <th key={k} className="border border-ink-100 bg-ink-50 px-2 py-1 font-semibold">{inline(c, `th${k}`)}</th>)}</tr>
            </thead>
          )}
          <tbody>
            {body.map((r, n) => (
              <tr key={n}>{cells(r).map((c, k) => <td key={k} className="border border-ink-100 px-2 py-1">{inline(c, `td${n}-${k}`)}</td>)}</tr>
            ))}
          </tbody>
        </table>,
      );
      continue;
    }
    const b = /^\s*[-*•+–—]\s+(.*)$/.exec(line);
    const o = /^\s*\d{1,2}[.)]\s+(.*)$/.exec(line);
    if (b || o) {
      const tag = b ? "ul" : "ol";
      if (para.length) {
        out.push(<p key={`p${out.length}`}>{inline(para.join(" "), `p${out.length}`)}</p>);
        para = [];
      }
      if (list && list.tag !== tag) flush();
      if (!list) list = { tag, items: [] };
      list.items.push((b ?? o)?.[1] ?? "");
      continue;
    }
    if (list) flush();
    para.push(line.trim());
  }
  flush();
  return <div className="space-y-3 text-sm text-ink-700">{out}</div>;
}
