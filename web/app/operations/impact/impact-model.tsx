"use client";
import { useState } from "react";
import { DataTable } from "@/components/data-table";
import { Screen } from "@/components/screen";
import { SampleLabel } from "@/components/tag";
import styles from "./impact.module.css";
import { Measured } from "./measured";
import { calculate, INPUTS, type Key, read, START, whole, wholeDollars } from "./model";

const PILOT = [
  { measure: "Adoption", target: "70% of the pilot group in a month", how: "People who asked at least twice, from sign-in records" },
  { measure: "Deflection", target: "Set from the baseline", how: "Tickets on covered topics before and after, against a group without the assistant" },
  { measure: "Time saved", target: "Set from the baseline", how: "Timed sample of 30 questions answered the old way and the new way" },
  { measure: "Repeat use", target: "50% return the next week", how: "Weekly returning users" },
];

export function ImpactModel({ sample }: { sample: boolean }) {
  const [typed, setTyped] = useState(START);
  const result = calculate(typed);
  const change = (key: Key, value: string) => setTyped((before) => ({ ...before, [key]: value }));
  return (
    <Screen
      title={`About ${whole(result.hours)} ${whole(result.hours) === "1" ? "hour" : "hours"} saved a month, if the assumptions hold`}
      intro="A model, not a result. Every input is an assumption to replace with the client's own figures during discovery."
    >
      <div className="two">
        <div>
          <div className={`fields ${styles.inputs}`} role="group" aria-label="Assumptions">
            {INPUTS.map((input) => {
              const { remark } = read(input, typed[input.key]);
              return (
                <div key={input.key} className={styles.input}>
                  <label>
                    {input.label}
                    <input
                      type="number"
                      inputMode="decimal"
                      min="0"
                      max={input.most}
                      step="any"
                      value={typed[input.key]}
                      onChange={(event) => change(input.key, event.target.value)}
                      aria-invalid={remark ? true : undefined}
                      aria-describedby={remark ? `remark-${input.key}` : undefined}
                    />
                  </label>
                  {remark && (
                    <small id={`remark-${input.key}`} className={`${styles.remark} bad`}>
                      {remark}
                    </small>
                  )}
                </div>
              );
            })}
          </div>
          <p style={{ marginTop: 18 }}>
            <button type="button" onClick={() => setTyped(START)}>
              Restore starting assumptions
            </button>
          </p>
        </div>
        <section className="box" aria-label="Modelled result" aria-live="polite">
          <div className="num">{wholeDollars(result.net)}</div>
          <p>modelled net value per month</p>
          <table className={styles.figures}>
            <caption className="hidden">Modelled figures per month</caption>
            <tbody>
              {[
                ["Questions asked", whole(result.asked)],
                ["Resolved without a person", whole(result.resolved)],
                ["Value of time saved", wholeDollars(result.value)],
                ["Running cost", wholeDollars(result.cost)],
              ].map(([label, value]) => (
                <tr key={label}>
                  <th scope="row">{label}</th>
                  <td>{value}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <SampleLabel>Modelled, not measured</SampleLabel>
          <p>
            <small>Leaves out build and support cost. Time saved is worth this much only if people use it for other work.</small>
          </p>
        </section>
      </div>
      <h2>What live use really costs</h2>
      <Measured assumed={typed.cents} sample={sample} onUse={(cents) => change("cents", cents)} />
      <h2>How it is proven in a pilot</h2>
      <DataTable
        caption="Pilot measures"
        rows={PILOT}
        rowKey={(row) => row.measure}
        columns={[
          { label: "Measure", width: "18%", cell: (row) => row.measure },
          { label: "Target", width: "30%", cell: (row) => row.target },
          { label: "How it is measured", cell: (row) => row.how },
        ]}
      />
    </Screen>
  );
}
