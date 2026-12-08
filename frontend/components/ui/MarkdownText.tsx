"use client";

import type { ReactNode } from "react";

/**
 * Renders the Markdown that Apex generates (memos and IC report sections): headings, bullet lists, block quotes,
 * tables, **bold**, _italic_, `code` and evidence citations such as [E12]. It builds React elements only (no HTML
 * injection), so text from documents is always shown as text.
 */
const CITE = /\[([EFCQDKRXUTP]\d+)\]/;
const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|(?<![\w])_[^_]+_(?![\w])|\[[EFCQDKRXUTP]\d+\])/g;

function inline(text: string, key: string, onCite?: (id: string) => void): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let n = 0;
  for (const m of text.matchAll(INLINE)) {
    const t = m[0];
    const at = m.index ?? 0;
    if (at > last) out.push(text.slice(last, at));
    const k = `${key}-${n++}`;
    if (t.startsWith("**")) out.push(<strong key={k}>{inline(t.slice(2, -2), k, onCite)}</strong>);
    else if (t.startsWith("`")) out.push(<code key={k} className="rounded bg-gray-100 px-1 text-xs">{t.slice(1, -1)}</code>);
    else if (t.startsWith("_")) out.push(<em key={k} className="text-gray-600">{inline(t.slice(1, -1), k, onCite)}</em>);
    else {
      const id = (CITE.exec(t) ?? [])[1];
      out.push(onCite && id
        ? <button key={k} type="button" className="text-blue-700 underline" onClick={() => onCite(id)}>[{id}]</button>
        : <span key={k} className="text-blue-700">[{id}]</span>);
    }
    last = at + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function cells(row: string): string[] {
  return row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

export function MarkdownText({ text, onCite, className = "" }: {
  text: string; onCite?: (id: string) => void; className?: string;
}) {
  const lines = text.split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const k = `b${i}`;
    const h = /^(#{1,4})\s+(.*)$/.exec(line);
    if (h) {
      const size = ["text-lg", "text-base", "text-sm", "text-sm"][h[1].length - 1];
      blocks.push(<p key={k} role="heading" aria-level={h[1].length + 2}
                     className={`${size} mt-3 font-semibold`}>{inline(h[2], k, onCite)}</p>);
      i++;
    } else if (line.trim().startsWith("|")) {
      const rows: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) rows.push(lines[i++]);
      const body = rows.filter((r) => !/^\|?\s*:?-{3,}/.test(r.trim().replace(/^\|/, "")));
      const [head, ...rest] = body;
      blocks.push(
        <div key={k} className="overflow-x-auto">
          <table className="my-2 w-full border-collapse text-xs">
            <thead><tr>{cells(head).map((c, j) => <th key={j} className="border px-1 text-left">{inline(c, `${k}h${j}`, onCite)}</th>)}</tr></thead>
            <tbody>{rest.map((r, ri) => (
              <tr key={ri}>{cells(r).map((c, j) => <td key={j} className="border px-1 align-top">{inline(c, `${k}r${ri}c${j}`, onCite)}</td>)}</tr>
            ))}</tbody>
          </table>
        </div>);
    } else if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*[-*]\s+/, ""));
      blocks.push(<ul key={k} className="my-1 list-disc space-y-0.5 pl-5">
        {items.map((it, j) => <li key={j}>{inline(it, `${k}-${j}`, onCite)}</li>)}</ul>);
    } else if (line.startsWith(">")) {
      blocks.push(<p key={k} className="my-1 border-l-4 border-red-700 pl-2 font-semibold text-red-800">
        {inline(line.replace(/^>\s?/, ""), k, onCite)}</p>);
      i++;
    } else if (line.trim() === "") {
      i++;
    } else {
      blocks.push(<p key={k} className="my-1">{inline(line, k, onCite)}</p>);
      i++;
    }
  }
  return <div className={`text-sm leading-relaxed ${className}`} data-testid="markdown">{blocks}</div>;
}
