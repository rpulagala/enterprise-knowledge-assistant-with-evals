import { Stat } from "@/components/figures";
import type { Schema } from "@/lib/api/types";
import { plural, show, target } from "@/lib/format";
import styles from "./monitoring.module.css";

type Measure = Schema<"LiveMeasure">;
const SAMPLES: Record<Measure["name"], [string, string] | null> = {
  questions: null,
  p95_seconds: ["answer", "answers"],
  positive_feedback: ["rating", "ratings"],
  referrals: ["question", "questions"],
  cost_per_question_usd: ["question", "questions"],
  groundedness: ["claim", "claims"],
};

function note(measure: Measure): string {
  const parts = [];
  if (measure.met != null) parts.push(measure.met ? "Within target" : "Misses the target");
  if (measure.target != null) parts.push(`${measure.met == null ? "Target " : ""}${target(measure.target, measure.unit, !!measure.at_least)}`);
  const sample = SAMPLES[measure.name];
  const from = measure.value == null ? "Not measured yet." : sample ? `From ${plural(measure.sample, ...sample)}.` : "";
  const start = measure.target_source === "starting value" ? "The target is a starting value for the pilot to replace." : "";
  return [parts.length ? `${parts.join(", ")}.` : "", from, start].filter(Boolean).join(" ");
}

export function Measures({ measures, days }: { measures: Measure[]; days: number }) {
  return (
    <section className={`facts ${styles.six}`} aria-label="Measures">
      {measures.map((measure) => (
        <div key={measure.name} role="group" aria-label={measure.label}>
          <Stat
            value={show(measure.value, measure.unit)}
            label={measure.name === "questions" ? `questions in the last ${days === 1 ? "24 hours" : `${days} days`}` : measure.label}
            note={note(measure)}
            missed={measure.met === false}
          />
        </div>
      ))}
    </section>
  );
}
