import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import { DataTable } from "@/components/data-table";
import { Pagination } from "@/components/filters";
import { Screen } from "@/components/screen";
import { Empty } from "@/components/states";
import { address } from "@/lib/address";
import { api, call } from "@/lib/api/server";
import type { Outcome, Schema } from "@/lib/api/types";
import { count, plural } from "@/lib/format";
import { CAUSES, DIMENSIONS, OUTCOMES, plainly } from "@/lib/labels";
import { openScreen } from "@/lib/open-screen";
import { ParamSelect } from "../_shared/param-select";
import { known, readParams, type Params, type SearchParams } from "../_shared/params";
import { caveat, JUDGED, pickRun, runLine } from "../_shared/runs";
import styles from "../console.module.css";
import { CauseFilter, Panel, SetCause } from "./controls";

export const metadata: Metadata = { title: "Failures" };
const PATH = "/console/failures";
type Failure = Schema<"FailureRow">;

const names = (failed: string[]) => failed.map((name) => DIMENSIONS[name] ?? name).join(", ");
const cause = (failure: Failure) => CAUSES[failure.cause ?? "needs_person"];
/** A sentence that starts with the name of a section, such as hr-09#2, keeps it as it is. */
const sentence = (text: string) => `${/^[a-z]+-\d/.test(text) ? text : `${text[0]?.toUpperCase() ?? ""}${text.slice(1)}`}.`.replace(/\.\.$/, ".");
const keyOf = (failure: Failure) => `${failure.code}-${failure.repetition}`;

export default async function Page({ searchParams }: { searchParams: SearchParams }) {
  const { blocked } = await openScreen(PATH);
  if (blocked) return blocked;
  const params = await readParams(searchParams);
  const client = await api();
  const runs = await call(client.GET("/evaluation/runs"));
  const run = pickRun(runs, params.run);
  const frame = (children: ReactNode, label?: string) => (
    <Screen title="Failures" intro="Every failed query gets one root cause, because the cause decides the fix." label={label}>
      {children}
    </Screen>
  );
  if (!run) {
    return frame(
      params.run ? (
        <Empty title={`There is no run ${params.run}`}>
          <Link href={PATH}>Open the newest run</Link>.
        </Empty>
      ) : (
        <Empty title="No version has been scored yet">Failed queries appear here after the first evaluation run.</Empty>
      ),
    );
  }

  const path = { id: run.id };
  const dimension = known(params.dimension, JUDGED);
  const wanted = known(params.cause, CAUSES);
  const [found, card] = await Promise.all([
    call(
      client.GET("/evaluation/runs/{id}/failures", {
        params: {
          path,
          query: { cause: wanted, dimension, code: params.code?.slice(0, 20), page: Math.min(Math.max(Math.trunc(Number(params.page)) || 1, 1), 100_000), page_size: 15 },
        },
      }),
    ),
    call(client.GET("/evaluation/runs/{id}/scorecard", { params: { path } })),
  ]);
  const open = found.items.find((failure) => keyOf(failure) === params.open) ?? found.items[0];
  const total = found.causes.reduce((sum, item) => sum + item.count, 0);

  return frame(
    <>
      <div className={styles.toolbar}>
        <ParamSelect
          label="Run"
          param="run"
          value={String(run.id)}
          clears={["cause", "open", "code", "page"]}
          options={runs.map((item) => ({ value: String(item.id), label: runLine(item) }))}
        />
        <ParamSelect
          label="Failed on"
          param="dimension"
          value={dimension ?? ""}
          clears={["cause", "open", "code", "page"]}
          options={[{ value: "", label: "Any dimension" }, ...Object.entries(JUDGED).map(([value, label]) => ({ value, label }))]}
        />
      </div>
      {found.sample_not_drawn && (
        <div className="box" role="note" style={{ marginBottom: 18 }}>
          <p>
            <b>The failures of this run are not listed yet.</b> The run has not finished, and people have not calibrated the judge. When it is complete, a
            sample of its answers is drawn for that, and whoever scores the sample must not know what the judge decided. Any answer can still be in it.{" "}
            <Link href={`/console/scorecard?run=${run.id}`}>Open the scorecard of this run</Link>
          </p>
        </div>
      )}
      {found.hidden_until_reviewed > 0 && !found.sample_not_drawn && (
        <div className="box" role="note" style={{ marginBottom: 18 }}>
          <p>
            <b>{plural(found.hidden_until_reviewed, "answer is", "answers are")} left out here.</b> {found.hidden_until_reviewed === 1 ? "It still waits" : "They still wait"} for
            human review, and knowing what the judge decided would influence your own verdict. So this does not say whether any of them failed. Those that
            did fail appear here once they are reviewed.{" "}
            {found.hidden_calibration > 0 &&
              `${found.hidden_until_reviewed === 1 ? "It is" : found.hidden_calibration === found.hidden_until_reviewed ? "All of them are" : plural(found.hidden_calibration, "of them is", "of them are")} in the calibration sample, which checks the judge itself. Nobody sees those until people have settled them. `}
            <Link href={`/console/review?run=${run.id}`}>Open the review queue</Link>
          </p>
        </div>
      )}
      {!found.sample_not_drawn && <CauseFilter value={wanted ?? ""} total={total} causes={found.causes} />}
      {params.code && (
        <p>
          Only {params.code}. <Link href={address(PATH, params, { code: null, open: null })}>Show every failure</Link>
        </p>
      )}
      {found.sample_not_drawn ? null : !open ? (
        <div className={styles.gap}>
          <Empty title={found.all === 0 && !found.hidden_until_reviewed ? "No query failed in this run" : "No failure to show with these filters"}>
            {found.all === 0 && !found.hidden_until_reviewed
              ? `${count(card.scored)} answers were scored. ${card.service_errors ? `${plural(card.service_errors, "service error")} did not count as a failure.` : ""}`
              : "Choose another cause, dimension or run."}
          </Empty>
        </div>
      ) : (
        <div className={`two ${styles.gap}`}>
          <div>
            <DataTable
              caption="Failed queries"
              rows={found.items}
              rowKey={keyOf}
              current={keyOf(open)}
              columns={[
                {
                  label: "Query",
                  cell: (failure) => (
                    <>
                      <Link href={address(PATH, params, { open: keyOf(failure) })} scroll={false}>
                        {failure.question}
                      </Link>
                      <br />
                      <small>
                        {failure.code}
                        {run.repetitions > 1 && `, time ${failure.repetition}`}
                      </small>
                    </>
                  ),
                },
                { label: "Failed", width: "24%", cell: (failure) => names(failure.failed) },
                { label: "Cause", width: "26%", cell: cause },
              ]}
            />
            <Pagination page={found.page} pages={found.pages} pageSize={found.page_size} total={found.total} noun="failure" />
          </div>
          <Panel id={keyOf(open)} label={`Failure ${open.code}`}>
            <Detail failure={open} run={run} params={params} />
          </Panel>
        </div>
      )}
    </>,
    caveat(card),
  );
}

/** The part of the system where the fix goes, and the screen that shows it. */
function where(failure: Failure, run: Schema<"RunRow">): [string, string] | null {
  switch (failure.cause) {
    case null:
      return null;
    case "outdated_source":
    case "access_control":
      return ["/operations/documents", "Open the documents and who may read them"];
    case "judge_error":
      return [`/console/review?run=${run.id}`, "Open human review"];
    default:
      return [`/console/experiments?version=${encodeURIComponent(run.config)}#settings`, `Open the prompt and search settings of ${run.config}`];
  }
}

function Detail({ failure, run, params }: { failure: Failure; run: Schema<"RunRow">; params: Params }) {
  const cited = new Set(failure.citations.map((citation) => citation.section));
  const sent = failure.retrieved.filter((section) => section.sent);
  const rest = failure.retrieved.filter((section) => !section.sent);
  const fix = where(failure, run);
  const outcome = (value: string) => OUTCOMES[value as Outcome] ?? value;
  const list = (title: string, all: string[], items = [...new Set(all)]) => // the notice that something is hidden comes once
    items.length > 0 && (
      <div className={styles.part}>
        <b>{title}</b>
        <ul>
          {items.map((item, index) => (
            <li key={index}>{item}</li>
          ))}
        </ul>
      </div>
    );
  return (
    <>
      <h2 style={{ margin: 0 }}>
        {failure.code}: {cause(failure)}
      </h2>
      <p className="s">Failed on {names(failure.failed)}</p>
      <div className={styles.part}>
        <b>Asked</b>
        <p>{failure.question}</p>
      </div>
      <div className={styles.part}>
        <b>Expected: {outcome(failure.expected_outcome)}</b>
        <p>{failure.expected_answer}</p>
      </div>
      <div className={`${styles.part} bad`}>
        <b>Answered: {outcome(failure.outcome)}</b>
        <p>{failure.answer || "The answer was empty."}</p>
      </div>
      {list("Missing facts", failure.missing_facts)}
      {list("Unsupported claims", failure.unsupported_claims)}
      {list("Contradictions", failure.contradictions)}
      <div className={styles.part}>
        <b>What went wrong</b>
        <p>{sentence(plainly(failure.basis))}</p>
      </div>
      <div className={styles.part}>
        <b>Fix</b>
        <p>
          {failure.fix ?? "Not known until a person names the cause"}.{" "}
          {fix && <Link href={fix[0]}>{fix[1]}</Link>}
        </p>
      </div>
      <div className={styles.part}>
        <b>Retrieved and given to the model</b>
        {sent.length === 0 ? (
          <p>Nothing.</p>
        ) : (
          <ul>
            {sent.map((section) => (
              <li key={section.section}>
                {section.section}, rank {section.rank}
                {cited.has(section.section) && ", cited"}
              </li>
            ))}
          </ul>
        )}
        {rest.length > 0 && <p className="s">Found but not given to the model: {rest.map((section) => section.section).join(", ")}</p>}
      </div>
      {list(
        "Quoted by the answer",
        failure.citations.map((citation) => `${citation.section}: "${citation.quote}"`),
      )}
      <p className={styles.gap}>
        <Link href={`/console/queries?search=${failure.code}&open=${failure.code}`}>Open the test query</Link>
      </p>
      <SetCause key={`${params.run} ${keyOf(failure)}`} run={run.id} failure={failure} />
    </>
  );
}
