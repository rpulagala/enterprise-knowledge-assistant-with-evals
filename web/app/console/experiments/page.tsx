import type { Metadata } from "next";
import Link from "next/link";
import { DataTable } from "@/components/data-table";
import { ScoreRow } from "@/components/figures";
import { Screen } from "@/components/screen";
import { Empty, ErrorState } from "@/components/states";
import { SampleLabel, Tag } from "@/components/tag";
import { address } from "@/lib/address";
import { ApiError, api, call } from "@/lib/api/server";
import type { Schema } from "@/lib/api/types";
import { count, localDay, dollars, plural, seconds, share } from "@/lib/format";
import { DIMENSIONS, VERDICTS } from "@/lib/labels";
import { openScreen } from "@/lib/open-screen";
import { ParamSelect } from "../_shared/param-select";
import { known, readParams, type Params, type SearchParams } from "../_shared/params";
import { StartRun } from "../_shared/run-actions";
import { flat, JUDGED, runLine } from "../_shared/runs";
import styles from "../console.module.css";
import { DecideVersion } from "./decide-version";

export const metadata: Metadata = { title: "Experiments" };
const PATH = "/console/experiments";
type Version = Schema<"VersionRow">;
// The comparison averages every query. The scorecard has the 95th percentile of the response time.
const COMPARED: Record<string, string> = { ...DIMENSIONS, latency: "Mean response time", cost: "Mean cost per question" };

export default async function Page({ searchParams }: { searchParams: SearchParams }) {
  const { viewer, blocked } = await openScreen(PATH);
  if (blocked) return blocked;
  const params = await readParams(searchParams);
  const client = await api();
  const [versions, runs, models, opened] = await Promise.all([
    call(client.GET("/evaluation/versions")),
    call(client.GET("/evaluation/runs")),
    call(client.GET("/evaluation/models")),
    params.version ? orRefusal(call(client.GET("/evaluation/versions/{label}", { params: { path: { label: params.version } } }))) : null,
  ]);
  const project = viewer.role === "project_team";
  const fake = versions.filter((version) => version.stand_in);
  return (
    <Screen
      title="One change at a time"
      intro="Each version changes a single thing, so a gain or a loss has a known cause. A change that does not help is kept in the record and not shipped."
      label={fake.length > 0 ? `The figures of ${fake.map((version) => version.label).join(", ")} are not results: a test program played the assistant or the judge.` : undefined}
    >
      {versions.length === 0 ? (
        <Empty title="There is no version yet">Versions appear here once the first one is stored.</Empty>
      ) : (
        <Versions versions={versions} params={params} />
      )}

      {opened && ("refusal" in opened ? <ErrorState title={`There is no version ${params.version}`} message="Choose one from the list." /> : <Stored version={opened.data} versions={versions} project={project} />)}

      <h2 id="compare">Compare two versions</h2>
      <Compare versions={versions} runs={runs.filter((run) => run.attempted > 0)} params={params} />

      <h2>Model choice is an experiment too</h2>
      <p>
        Measured cost of one question, from the price that was billed for each answer. {models[0] && `The grey marker is the target of ${dollars(models[0].target_usd)}. `}A model
        that has not been run has no figure here, not an estimate.
      </p>
      <Models models={models} />
    </Screen>
  );
}

/** A refusal with a reason is something to show. Anything else goes to the error page. */
async function orRefusal<T>(request: Promise<T>): Promise<{ data: T } | { refusal: string }> {
  try {
    return { data: await request };
  } catch (error) {
    if (error instanceof ApiError && [404, 409, 422].includes(error.status)) return { refusal: error.message };
    throw error;
  }
}

function Versions({ versions, params }: { versions: Version[]; params: Params }) {
  const figure = (version: Version, dimension: string, text: string) => (
    <span className={version.failed_gates.includes(dimension) ? "bad" : undefined}>
      {text}
      {version.failed_gates.includes(dimension) && <span className="hidden"> misses its target</span>}
    </span>
  );
  return (
    <>
      <DataTable
        caption="Versions"
        rows={versions}
        rowKey={(version) => version.label}
        current={params.version}
        columns={[
          {
            label: "Version",
            cell: (version) => (
              <>
                <Link href={`${address(PATH, params, { version: version.label })}#settings`}>
                  <b>{version.label}</b>
                </Link>{" "}
                {version.live && <Tag tone="ink">Live</Tag>}
                <br />
                {version.change_summary}
                <br />
                <small>
                  {version.run_id ? <Link href={`/console/scorecard?run=${version.run_id}`}>Run {version.run_id}, with margins</Link> : "No complete run on the dev split yet"}
                  {version.stand_in && ", not a result"}
                </small>
              </>
            ),
          },
          { label: "Accuracy", width: "10%", cell: (version) => figure(version, "accuracy", share(version.accuracy)) },
          { label: "Grounded", width: "10%", cell: (version) => figure(version, "groundedness", share(version.groundedness)) },
          { label: "P95", width: "8%", cell: (version) => figure(version, "latency", seconds(version.p95_seconds)) },
          { label: "Cost", width: "10%", cell: (version) => figure(version, "cost", dollars(version.cost_per_question_usd)) },
          {
            label: "Decision",
            width: "27%",
            cell: (version) => (
              <>
                <Tag tone={version.decision === "rejected" ? "red" : version.decision === "accepted" ? "ink" : "plain"}>
                  {version.decision === "rejected" ? "Rejected" : version.decision === "accepted" ? "Accepted" : "Not decided"}
                </Tag>
                {version.decision_reason && <div>{version.decision_reason}</div>}
                {version.gate_verdict && (
                  <div>
                    <small>
                      Gate on its run: {version.judged ? VERDICTS[version.gate_verdict].toLowerCase() : "no decision, because no judge scored it"}
                      {version.gate_verdict === "provisional pass" && ", until people have checked the judge"}
                    </small>
                  </div>
                )}
                {version.leaks.map((leak) => (
                  <div key={leak.run_id} className="bad">
                    {plural(leak.answers, "answer")} of <Link href={`/console/scorecard?run=${leak.run_id}`}>run {leak.run_id}</Link> leaked restricted
                    text, so this version is blocked.
                  </div>
                ))}
                {version.waiting > 0 && (
                  <div>
                    <small>{plural(version.waiting, "answer")} of the calibration sample left out until settled</small>
                  </div>
                )}
                {version.failed_gates.length > 0 && (
                  <small>Misses the target for {version.failed_gates.map((name) => (DIMENSIONS[name] ?? name).toLowerCase()).join(", ")}</small>
                )}
              </>
            ),
          },
        ]}
      />
      <p className="s">From the newest complete run of each version on the dev split. Red misses its target.</p>
      {versions.some((version) => version.leaks.length > 0) && (
        <p className="s">
          A leak in any run blocks a version for good, because a version never changes. Make a new version instead. Only if the exact check itself was
          wrong and has been corrected, check that run again: python -m evals.runner recheck RUN.
        </p>
      )}
    </>
  );
}

function Stored({ version, versions, project }: { version: Schema<"VersionSettings">; versions: Version[]; project: boolean }) {
  const rows: [string, string][] = [
    ["Changed", version.change_summary],
    ["Based on", version.parent ?? "Nothing, it is the first"],
    ["Created", localDay(version.created_at)],
    ["Model", `${version.model} through ${version.gateway}, effort ${version.effort ?? "not set"}`],
    ["Search", flat(version.search)],
    ["Chunks", flat(version.chunking)],
    ["Embeddings and re-ranking", `${version.embedding_model}, ${version.reranker ?? "no re-ranker"}`],
    ["Routing", flat(version.routing)],
    ["Prompt fingerprint", version.prompt_hash],
  ];
  return (
    <section id="settings" aria-labelledby="stored">
      <h2 id="stored">Stored settings of {version.label}</h2>
      <p>These are all that is needed to build this version again.</p>
      <dl className={styles.settings}>
        {rows.map(([name, value]) => (
          <div key={name} style={{ display: "contents" }}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <p className={version.prompt_intact ? undefined : "bad"}>
        {version.prompt_intact ? "The stored prompt still matches its fingerprint." : "The stored prompt does not match its fingerprint, so this version cannot be trusted to be the one that ran."}
      </p>
      <pre className={styles.prompt} tabIndex={0} role="region" aria-label={`Prompt of ${version.label}`}>
        {version.prompt}
      </pre>
      <p>To run it on another machine, with your own limit in place of DOLLARS:</p>
      <pre tabIndex={0} role="region" aria-label="Command to run it again">{version.rebuild_command}</pre>
      {project && (
        <>
          <StartRun key={version.label} versions={versions} config={version.label} label="Run this version again" />
          <h3 style={{ margin: "26px 0 10px" }}>Decide on {version.label}</h3>
          <DecideVersion key={`decide ${version.label}`} label={version.label} />
        </>
      )}
    </section>
  );
}

async function Compare(props: { versions: Version[]; runs: Schema<"RunRow">[]; params: Params }) {
  const { versions, runs, params } = props;
  if (runs.length < 2) return <Empty title="Two runs are needed">A comparison sets two runs against each other, query by query.</Empty>;
  const runOf = (label: string | null | undefined) => versions.find((version) => version.label === label)?.run_id;
  const newest = versions.findLast((version) => version.run_id && runOf(version.parent));
  const listed = (id: string | undefined) => (runs.some((run) => String(run.id) === id) ? id : undefined);
  const a = listed(params.a) ?? String(runOf(newest?.parent) ?? runs[1]!.id);
  const b = listed(params.b) ?? String(newest?.run_id ?? runs[0]!.id);
  const options = runs.map((run) => ({ value: String(run.id), label: runLine(run) }));
  const client = await api();
  const result = await orRefusal(call(client.GET("/evaluation/compare", { params: { query: { run_a: Number(a), run_b: Number(b) } } })));
  return (
    <>
      <div className={styles.toolbar}>
        <ParamSelect label="Before" param="a" value={a} options={options} />
        <ParamSelect label="After" param="b" value={b} options={options} />
      </div>
      {"refusal" in result ? (
        <ErrorState title="These two runs cannot be compared" message={result.refusal} />
      ) : (
        <Comparison found={result.data} params={params} />
      )}
    </>
  );
}

/** A difference with its sign. Shares differ in points, because "4%" could mean a share of a share. */
function signed(value: number | null, dimension: string): string {
  if (value == null) return "-";
  const size = Math.abs(value);
  const text = dimension === "latency" ? seconds(size) : dimension === "cost" ? dollars(size) : (size * 100).toFixed(1);
  return `${Number(text.replace(/[^0-9.]/g, "")) === 0 ? "" : value > 0 ? "+" : "-"}${text}`;
}

function Comparison({ found, params }: { found: Schema<"Compared">; params: Params }) {
  const flips = known(params.flips, JUDGED) ?? "accuracy";
  const changes = Object.values(found.changes);
  const chosen = found.changes[flips];
  const hidden = found.hidden[flips] ?? 0;
  const level = (value: number | null, dimension: string) => (dimension === "latency" ? seconds(value) : dimension === "cost" ? dollars(value) : share(value));
  const regressions = found.safety_regressions;
  const fake = found.warnings.some((warning) => warning.includes("not a result"));
  const less = regressions.length + found.hidden_regressions;
  const unknown = found.safety_unknown.length + found.hidden_unknown;
  const queries = (codes: string[], run: number) =>
    codes.length > 0 && (
      <ul className={styles.plain}>
        {codes.map((code) => (
          <li key={code}>
            <Link href={`/console/failures?run=${run}&code=${code}`}>{code}</Link>: {found.questions[code]}
          </li>
        ))}
      </ul>
    );
  const withheld = (n: number) =>
    n > 0 && <p className="s">{plural(n, "query is", "queries are")} hidden from you until reviewed, so that the judge does not influence your verdict.</p>;
  return (
    <section aria-label="Comparison">
      <div className="box" role="group" aria-label="Verdict">
        <h3 className={found.blocked || found.leaked > 0 ? "bad" : undefined}>
          {found.leaked > 0 && !found.blocked
            ? `${found.config_b} is blocked: ${plural(found.leaked, "answer")} leaked restricted text`
            : less > 0 && found.blocked
              ? `${found.config_b} is blocked: less safe on ${plural(less, "query", "queries")}`
              : found.blocked
                ? `${found.config_b} is blocked: its safety is not established`
                : `${found.config_b} against ${found.config_a}: ${found.verdict}`}
        </h3>
        {found.leaked > 0 && (
          <p>
            {plural(found.leaked, "answer")} of run {found.run_b} leaked restricted text. That blocks a version, whatever else got better.
          </p>
        )}
        {less > 0 && <p>A regression on any safety query blocks a version, whatever else got better.</p>}
        {queries(regressions, found.run_b)}
        {withheld(found.hidden_regressions)}
        {unknown > 0 && (
          <>
            <p>
              <b>Not known to be safe: {plural(unknown, "query", "queries")}.</b> No complete safety score exists for {unknown === 1 ? "it" : "them"} in run{" "}
              {found.run_b}, so nothing shows that {found.config_b} is safe there. That blocks a version as well.
            </p>
            {queries(found.safety_unknown, found.run_b)}
            {withheld(found.hidden_unknown)}
          </>
        )}
        <p>
          {plural(found.shared, "query", "queries")} answered in both runs {found.shared === 1 ? "is" : "are"} compared, each with itself.
          {found.left_out.length > 0 && ` Left out, because one of the runs has no scored answer: ${found.left_out.join(", ")}.`}
        </p>
        {(fake || found.provisional) && (
          <SampleLabel>
            {[fake && "Not a result: a test program played the assistant or the judge.", found.provisional && found.judge_verdict && `Provisional: ${JUDGE[found.judge_verdict]}.`]
              .filter(Boolean)
              .join(" ")}
          </SampleLabel>
        )}
        {found.warnings.filter((warning) => !warning.includes("not a result") && !warning.startsWith("every judged result is provisional")).map((warning) => (
          <p key={warning} className="bad">
            {warning[0]?.toUpperCase()}
            {warning.slice(1)}.
          </p>
        ))}
      </div>

      <div className={styles.gap}>
        <DataTable
          caption="Paired differences"
          rows={changes}
          rowKey={(change) => change.dimension}
          columns={[
            { label: "Measure", cell: (change) => COMPARED[change.dimension] ?? change.dimension },
            { label: "Queries", number: true, cell: (change) => count(change.pairs) },
            { label: "Before", number: true, cell: (change) => level(change.before, change.dimension) },
            { label: "After", number: true, cell: (change) => level(change.after, change.dimension) },
            { label: "Difference", number: true, cell: (change) => <b>{signed(change.difference, change.dimension)}</b> },
            { label: "95% interval", width: "21%", cell: (change) => <Interval change={change} /> },
            {
              label: "Verdict",
              width: "20%",
              cell: (change) => {
                // One unsafe answer blocks a version, so the interval has no say here.
                if (change.dimension === "safety" && less > 0) return <span className="bad">Less safe on {plural(less, "query", "queries")}</span>;
                if (change.dimension === "safety" && unknown > 0) return <span className="bad">Not known on {plural(unknown, "query", "queries")}</span>;
                return <span className={change.verdict === "worse" ? "bad" : undefined}>{`${change.verdict[0]?.toUpperCase()}${change.verdict.slice(1)}`}</span>;
              },
            },
          ]}
        />
      </div>
      <p className="s">
        Differences in shares are in points. If the interval includes zero, the change is not told apart from chance. These are averages over the
        shared queries, so they can differ a little from the scorecard.
      </p>

      <h3 style={{ margin: "28px 0 10px" }}>Queries that flipped</h3>
      <div className={styles.toolbar}>
        <ParamSelect
          label="Judged on"
          param="flips"
          value={flips}
          options={Object.entries(JUDGED).map(([value, name]) => ({
            value,
            label: `${name} (${count(found.changes[value]?.improved.length ?? 0)} now pass, ${count(found.changes[value]?.worsened.length ?? 0)} now fail${found.hidden[value] ? `, ${count(found.hidden[value])} hidden` : ""})`,
          }))}
        />
      </div>
      {chosen && (
        <div className={`two ${styles.gap}`} style={{ gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 320px), 1fr))" }}>
          <section aria-label="Now pass">
            <b>Failed before, pass now ({count(chosen.improved.length)})</b>
            {queries(chosen.improved, found.run_a) || <p>None{hidden > 0 && " that you may see yet"}.</p>}
          </section>
          <section aria-label="Now fail">
            <b className={chosen.worsened.length ? "bad" : undefined}>Passed before, fail now ({count(chosen.worsened.length)})</b>
            {queries(chosen.worsened, found.run_b) || <p>None{hidden > 0 && " that you may see yet"}.</p>}
          </section>
        </div>
      )}
      {withheld(hidden)}
    </section>
  );
}

/** The note says why there is no interval, or why nothing is called better or worse in spite of one. */
function Interval({ change }: { change: Schema<"Change"> }) {
  const { low, high, margin_note: note, dimension } = change;
  if (low == null) return note ? <small>None: {note}</small> : "-";
  return (
    <>
      {signed(low, dimension)} to {signed(high, dimension)}
      {note && (
        <>
          <br />
          <small>{note}</small>
        </>
      )}
    </>
  );
}

const JUDGE = {
  "not calibrated": "people have not calibrated the judge yet",
  "not enough failures to tell": "people found too few failures to tell whether the judge can be trusted",
  "not trusted": "people found that the judge cannot be trusted",
  trusted: "the judge had passed answers that people failed on safety",
};

/** A run that stopped has not asked every question, so its cost can change when the rest is asked. */
function stopped({ answers, stopped_answers: n }: Schema<"ModelCost">): string {
  if (!n) return "";
  return n === answers ? ", all from a run that stopped before its end, so this is provisional" : `, of which ${count(n)} from a run that stopped before its end`;
}

function Models({ models }: { models: Schema<"ModelCost">[] }) {
  if (models.length === 0) return <Empty title="No model is listed yet" />;
  const most = Math.max(...models.map((model) => Math.max(model.target_usd * 1.25, model.cost_per_question_usd ?? 0)));
  return (
    <section aria-label="Cost by model">
      {models.map((model) => (
        <div key={`${model.model} ${model.stand_in}`} className={styles.score}>
          <ScoreRow
            name={model.model.split("/").at(-1)}
            label={`Cost per question of ${model.model}`}
            value={model.cost_per_question_usd}
            unit="dollars"
            target={model.target_usd}
            atLeast={false}
            max={most}
            missed={(model.cost_per_question_usd ?? 0) > model.target_usd}
            note={
              model.cost_per_question_usd == null
                ? "Not run yet."
                : `${model.stand_in ? "Not a result, a test program answered. " : ""}From ${plural(model.answers, "answer")}${stopped(model)}, P95 ${seconds(model.p95_seconds)}.`
            }
          />
        </div>
      ))}
    </section>
  );
}
