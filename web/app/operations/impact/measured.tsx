"use client";
import { useEffect, useState } from "react";
import { Empty, ErrorState, Loading } from "@/components/states";
import { SampleLabel } from "@/components/tag";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { count, localDay, dollars, plural } from "@/lib/format";
import styles from "./impact.module.css";

/** Measured figures. Each label says so, and none is the label of a modelled figure. Without live use there are none. */
export function Measured({ assumed, sample, onUse }: { assumed: string; sample: boolean; onUse: (cents: string) => void }) {
  const [cost, setCost] = useState<Schema<"RunningCost"> | null>(null);
  const [problem, setProblem] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let wanted = true;
    call(api.GET("/operations/running-cost")).then(
      (found) => wanted && setCost(found),
      (error) => wanted && setProblem(messageOf(error)),
    );
    return () => {
      wanted = false;
    };
  }, [attempt]);

  if (problem) {
    return (
      <ErrorState
        title="The measured cost could not be loaded"
        message={problem}
        onRetry={() => {
          setProblem("");
          setAttempt(attempt + 1);
        }}
      />
    );
  }
  if (!cost) return <Loading label="Loading the measured cost" />;
  if (!cost.live) {
    return (
      <Empty title="Nothing measured yet">
        No employee question was answered in the last {cost.days} days, so the model above keeps its assumption. Evaluation runs and stand-in replies
        do not count as use.
      </Empty>
    );
  }
  const each = cost.cost_per_question_usd;
  const cents = each == null ? null : String(Number((each * 100).toFixed(3)));
  return (
    <section className={`box quiet ${styles.measured}`} aria-label="Measured cost">
      {sample && <SampleLabel>Not a result: a test program made up this traffic</SampleLabel>}
      <p>
        From {plural(cost.questions, "question")} that employees asked since {localDay(cost.first_answer_at)}, looking back {cost.days} days.
      </p>
      <table className={styles.figures}>
        <caption className="hidden">Measured figures</caption>
        <tbody>
          {[
            ["Measured model cost per question", dollars(each)],
            ["Measured model cost so far", dollars(cost.cost_usd)],
            ["Measured pace for 30 days", cost.projected_month_usd == null ? "Needs a full day of use" : dollars(cost.projected_month_usd)],
            ["Measured cost of evaluation, kept apart", dollars(cost.evaluation_cost_usd)],
          ].map(([label, value]) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              <td>{value}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        <small>
          Model charges only. Hosting is not measured here.
          {cost.unknown_cost > 0 && ` The price of ${count(cost.unknown_cost)} more ${cost.unknown_cost === 1 ? "answer was" : "answers were"} never reported.`}
        </small>
      </p>
      {cents != null && (
        <div className="row">
          <button type="button" onClick={() => onUse(cents)}>
            Use {cents} cents in the model
          </button>
          <span role="status">{assumed === cents && `The model now assumes ${cents} cents per question.`}</span>
        </div>
      )}
    </section>
  );
}
