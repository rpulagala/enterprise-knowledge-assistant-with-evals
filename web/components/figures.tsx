import type { ReactNode } from "react";
import { show, target as targetText, type Unit } from "@/lib/format";

/** One large figure with what it counts. Several go in <div className="facts">. */
export function Stat({ value, label, note, missed }: { value: ReactNode; label: ReactNode; note?: ReactNode; missed?: boolean }) {
  return (
    <div>
      <div className={`num${missed ? " bad" : ""}`}>{value}</div>
      <p>{label}</p>
      {note && <small>{note}</small>}
    </div>
  );
}

export type BarProps = {
  value: number | null;
  target?: number;
  unit?: Unit;
  /** The value at the right end. 1 for shares, and otherwise twice the target, as in the wireframe. */
  max?: number;
  atLeast?: boolean;
  missed?: boolean;
  /** What the bar measures, for a screen reader. */
  label: string;
};

/** A bar with a marker at the target. The figure itself has to be beside it as text. */
export function Bar({ value, target, unit = "share", max, atLeast = true, missed, label }: BarProps) {
  const end = max ?? (unit === "share" || !target ? 1 : target * 2);
  const at = (n: number) => `${Math.min(100, Math.max(0, (n / end) * 100))}%`;
  const spoken = `${label}: ${value == null ? "not measured" : show(value, unit)}${target == null ? "" : `, target ${targetText(target, unit, atLeast)}`}`;
  return (
    <div className="bar" role="img" aria-label={spoken}>
      {value != null && <i className={missed ? "f" : undefined} style={{ width: at(value) }} />}
      {target != null && <u style={{ left: at(target) }} />}
    </div>
  );
}

/** One line of the scorecard: name, figure, bar and remark. `name` may be a link. */
export function ScoreRow({ name, note, ...bar }: BarProps & { name: ReactNode; note?: ReactNode }) {
  return (
    <div className="dim">
      <div className="name">{name}</div>
      <div className={`v${bar.missed ? " bad" : ""}`}>{show(bar.value, bar.unit ?? "share")}</div>
      <Bar {...bar} />
      <small className="note">{note}</small>
    </div>
  );
}
