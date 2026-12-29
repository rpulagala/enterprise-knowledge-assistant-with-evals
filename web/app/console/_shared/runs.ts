import type { Schema } from "@/lib/api/types";
import { localDay } from "@/lib/format";
import { DIMENSIONS, SPLITS, VERDICTS } from "@/lib/labels";

type Run = Schema<"RunRow">;

/** The dimensions on which a single answer can fail. Speed and cost belong to a whole run. */
export type Judged = "accuracy" | "relevance" | "groundedness" | "completeness" | "safety";
export const JUDGED = Object.fromEntries(
  (["accuracy", "relevance", "groundedness", "completeness", "safety"] as const).map((name) => [name, DIMENSIONS[name]]),
) as Record<Judged, string>;

/** The decision on record, unless it waits for people to settle the calibration sample. A pass that waits for people to check the judge is never called a pass. */
export function onRecord(run: Run): string | null {
  if (!run.decision) return null;
  return VERDICTS[run.decision === "pass" ? (run.provisional ? "provisional pass" : "pass") : run.decision === "blocked" ? "blocked" : "no decision"];
}
const STATES = { complete: "not decided", running: "running", stopped: "stopped early", interrupted: "interrupted" } as const;

export const scope = (run: Run) => (run.split ? `${SPLITS[run.split]?.toLowerCase()} split` : `${run.chosen_queries} chosen queries`);

/** One line for a list of runs. A run that is not a result says so here too. */
export function runLine(run: Run): string {
  const undecided = run.cleared_because ? "has to be decided again" : run.judged || run.state !== "complete" ? STATES[run.state] : "no judge, so no decision";
  const state = run.decision_waits ? "decision waits for the calibration sample" : (onRecord(run)?.toLowerCase() ?? undecided);
  return `Run ${run.id}: ${run.config}, ${scope(run)}, ${localDay(run.started_at)}, ${state}${run.stand_in ? ", not a result" : ""}`;
}

/** The run in the address. Without one: the newest that finished a whole split, or else the newest. */
export function pickRun(runs: Run[], id: string | undefined): Run | undefined {
  if (id) return runs.find((run) => String(run.id) === id);
  return runs.find((run) => run.state === "complete" && run.split) ?? runs[0];
}

/** The engine writes "1 more critical answers". */
const single = (text: string) => text.replace(/\b1 (more critical )?answers\b/g, "1 $1answer");

/** The dashed label of everything that comes from a run. */
export function caveat(card: Pick<Schema<"Card">, "run" | "provisional" | "provisional_because">): string | undefined {
  const parts = [
    card.run.stand_in && `Not a result: ${card.run.stand_in}.`,
    card.provisional && `Provisional ${card.provisional_because.map(single).join(", and ")}.`,
  ].filter(Boolean);
  return parts.join(" ") || undefined;
}

/** Stored settings on one line: "mode hybrid, send 8". */
export function flat(settings: Record<string, unknown>): string {
  const parts = Object.entries(settings).map(([name, value]) => `${name.replaceAll("_", " ")} ${String(value)}`);
  return parts.join(", ") || "None";
}
