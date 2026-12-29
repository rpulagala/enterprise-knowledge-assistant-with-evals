import type { ReactNode } from "react";

/** A policy section with the quoted sentences marked. Line breaks and spacing may differ between quote and text. */
export function Passage(props: { title: string; heading: string; text: string; quotes?: string[]; note?: ReactNode }) {
  return (
    <div className="passage">
      <b>{props.title}</b>
      <div>{props.heading}</div>
      <p>{highlight(props.text, props.quotes ?? [])}</p>
      {props.note && <small>{props.note}</small>}
    </div>
  );
}

export function highlight(text: string, quotes: string[]): ReactNode[] {
  const spans: [number, number][] = [];
  for (const quote of quotes) {
    const words = quote.trim().split(/\s+/).filter(Boolean);
    if (!words.length) continue;
    const found = new RegExp(words.map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+")).exec(text);
    if (found) spans.push([found.index, found.index + found[0].length]);
  }
  spans.sort((a, b) => a[0] - b[0]);
  const parts: ReactNode[] = [];
  let end = 0;
  for (const [from, to] of spans) {
    if (to <= end) continue; // inside the one before
    const start = Math.max(from, end);
    parts.push(text.slice(end, start), <mark key={start}>{text.slice(start, to)}</mark>);
    end = to;
  }
  return [...parts, text.slice(end)];
}
