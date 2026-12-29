import type { Metadata } from "next";
import { DataTable } from "@/components/data-table";
import { Screen } from "@/components/screen";
import { Tag } from "@/components/tag";
import { day } from "@/lib/format";
import { openScreen } from "@/lib/open-screen";
import { AS_OF, PHASES, STEPS, type PhaseState } from "./phases";
import styles from "./plan.module.css";

export const metadata: Metadata = { title: "Plan and steps" };

const STATES: Record<PhaseState, { label: string; tone: "plain" | "ink" | "red" }> = {
  built: { label: "Built", tone: "ink" },
  in_progress: { label: "In progress", tone: "red" },
  not_started: { label: "Not started", tone: "plain" },
};

export default async function Page() {
  const { blocked } = await openScreen("/plan");
  if (blocked) return blocked;
  return (
    <Screen
      title="Eight phases, each ending in something you can check"
      intro="The order is deliberate: data model, then evaluation, then improvement, then screens. The scoring exists before the assistant is tuned, so every improvement can be measured."
    >
      <p className="s">State on {day(AS_OF)}. Built means that the code is there and its own tests pass. A first evaluation run stopped at 150 of 199 dev queries. What it measured is partial and provisional, so no scores are given here.</p>
      <ol className={styles.phases} aria-label="Phases">
        {PHASES.map((phase, number) => (
          <li key={phase.name}>
            <span className={`num ${styles.number}${phase.state === "in_progress" ? " bad" : ""}`}>{number}</span>
            <div>
              <h2>{phase.name}</h2>
              <p>{phase.work}</p>
              <small>Finished when: {phase.finish}</small>
              {phase.now && <small>Now: {phase.now}</small>}
            </div>
            <div>
              <Tag tone={STATES[phase.state].tone}>{STATES[phase.state].label}</Tag>
            </div>
          </li>
        ))}
      </ol>
      <h2>How the five evaluation steps map to the build</h2>
      <DataTable
        caption="Evaluation steps"
        rows={STEPS}
        rowKey={(row) => row.step}
        columns={[
          { label: "Step", width: "28%", cell: (row) => row.step },
          { label: "What is done here", cell: (row) => row.here },
          { label: "Phase", width: "24%", cell: (row) => `${row.phase}, ${PHASES[row.phase]?.name}` },
        ]}
      />
    </Screen>
  );
}
