import type { Metadata } from "next";
import { Screen } from "@/components/screen";
import { Empty } from "@/components/states";
import { api, call } from "@/lib/api/server";
import { openScreen } from "@/lib/open-screen";
import { ParamSelect } from "../_shared/param-select";
import { readParams, type SearchParams } from "../_shared/params";
import { pickRun, runLine } from "../_shared/runs";
import styles from "../console.module.css";
import { Reviewer } from "./reviewer";

export const metadata: Metadata = { title: "Human review" };
const LIVE = "live";

/** Nothing that this page loads says how the judge scored an answer. The verdict comes only with the reply to a submitted review. */
export default async function Page({ searchParams }: { searchParams: SearchParams }) {
  const { blocked } = await openScreen("/console/review");
  if (blocked) return blocked;
  const params = await readParams(searchParams);
  const client = await api();
  const runs = await call(client.GET("/evaluation/runs"));
  const agreementOf = (run_id: number) => call(client.GET("/evaluation/review/agreement", { params: { query: { run_id } } }));

  const live = params.run === LIVE;
  let run = live ? undefined : pickRun(runs, params.run);
  let agreement = run ? await agreementOf(run.id) : null;
  if (!params.run && agreement?.run_id && agreement.run_id !== run?.id) {
    // The judge is calibrated on the sample of one run. Start there, because that work is what makes the scores count.
    run = runs.find((item) => item.id === agreement?.run_id) ?? run;
    agreement = run ? await agreementOf(run.id) : null;
  }
  const queue = live || run ? await call(client.GET("/evaluation/review/queue", { params: { query: { run_id: run?.id } } })) : null;

  return (
    <Screen
      title="Human review"
      intro="People score a sample without seeing the AI judge's verdict. Their agreement shows whether the judge can be trusted."
      label={run?.stand_in ? `Not a result: ${run.stand_in}.` : undefined}
    >
      <div className={styles.toolbar}>
        <ParamSelect
          label="Answers from"
          param="run"
          value={live ? LIVE : run ? String(run.id) : ""}
          options={[
            ...(live || run ? [] : [{ value: "", label: "Choose" }]),
            ...runs.map((item) => ({ value: String(item.id), label: runLine(item) })),
            { value: LIVE, label: "Employees, marked as not helpful" },
          ]}
        />
      </div>
      {queue ? (
        <Reviewer key={queue.run_id ?? LIVE} queue={queue} agreement={agreement} />
      ) : (
        <Empty title={params.run ? `There is no run ${params.run}` : "Nothing to review yet"}>
          The queue fills when a run ends, and when an employee marks an answer as not helpful.
        </Empty>
      )}
    </Screen>
  );
}
