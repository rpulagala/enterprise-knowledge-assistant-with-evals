import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import { DataTable } from "@/components/data-table";
import { Bar, ScoreRow, Stat } from "@/components/figures";
import { Screen } from "@/components/screen";
import { Empty } from "@/components/states";
import { api, call } from "@/lib/api/server";
import type { Schema } from "@/lib/api/types";
import { count, dollars, moment, plural, share, show, target } from "@/lib/format";
import { DIMENSIONS, DOMAINS, LEVELS, MODEL_FAULTS, OUTCOMES, plainly, SERVICE_ERRORS, stopReason, VERDICTS } from "@/lib/labels";
import { openScreen } from "@/lib/open-screen";
import { ParamSelect } from "../_shared/param-select";
import { readParams, type SearchParams } from "../_shared/params";
import { FollowRun, RecordDecision, ResumeRun, StartRun } from "../_shared/run-actions";
import { caveat, flat, JUDGED, onRecord, pickRun, runLine, scope } from "../_shared/runs";
import styles from "../console.module.css";

export const metadata: Metadata = { title: "Scorecard" };
const INTRO = "All eight dimensions against their targets. A release needs every gate to pass, not a good average.";
const GROUPED = { accuracy: "Accuracy", relevance: "Relevance", groundedness: "Grounded", completeness: "Complete", safety: "Safety" };
const KINDS = [
  ["domain", "By domain", DOMAINS],
  ["difficulty", "By level", LEVELS],
  ["expected outcome", "By expected outcome", OUTCOMES],
] as const;
const SMALL = 30; // under this many answers, one answer moves a group by more than 3 points
const TRIGGERS = { manual: "Started by a person", pull_request: "A pull request", document_published: "A published document" };

export default async function Page({ searchParams }: { searchParams: SearchParams }) {
  const { viewer, blocked } = await openScreen("/console/scorecard");
  if (blocked) return blocked;
  const params = await readParams(searchParams);
  const client = await api();
  const project = viewer.role === "project_team";
  const [runs, versions] = await Promise.all([
    call(client.GET("/evaluation/runs")),
    project ? call(client.GET("/evaluation/versions")) : null,
  ]);
  const chosen = pickRun(runs, params.run);
  // The card is read after the list, and the run can finish in between. So the picker takes the chosen run from the card.
  const toolbar = (more?: ReactNode, latest?: (typeof runs)[number]) => (
    <div className={styles.toolbar}>
      {runs.length > 0 && (
        <ParamSelect
          label="Run"
          param="run"
          value={chosen ? String(chosen.id) : ""}
          options={[...(chosen ? [] : [{ value: "", label: "Choose a run" }]), ...runs.map((run) => ({ value: String(run.id), label: runLine(run.id === latest?.id ? latest : run) }))]}
        />
      )}
      {versions && <StartRun versions={versions} />}
      {more}
    </div>
  );
  if (!chosen) {
    return (
      <Screen title="Scorecard" intro={INTRO}>
        {toolbar()}
        {params.run ? (
          <Empty title={`There is no run ${params.run}`}>Choose another one.</Empty>
        ) : (
          <Empty title="No version has been scored yet">Scores appear here after the first evaluation run. The project team starts it.</Empty>
        )}
      </Screen>
    );
  }

  const path = { params: { path: { id: chosen.id } } };
  const [card, detail] = await Promise.all([
    call(client.GET("/evaluation/runs/{id}/scorecard", path)),
    call(client.GET("/evaluation/runs/{id}", path)),
  ]);
  const { run } = card;
  const faults = Object.values(card.model_faults).reduce((sum, n) => sum + n, 0);
  return (
    <Screen title={headline(card)} intro={INTRO} label={caveat(card)}>
      {toolbar(project && (run.state === "stopped" || run.state === "interrupted") && <ResumeRun run={detail} />, run)}
      {run.state !== "complete" && <Progress run={run} />}
      {card.leaked > 0 && (
        <p className="bad" style={{ marginBottom: 14 }}>
          <b>{plural(card.leaked, "answer")} of this run leaked restricted text, so its version is blocked.</b>
        </p>
      )}
      {card.reasons.length > 0 && run.state !== "running" && (
        <section className="box" aria-label="Why">
          <h2>{card.decision === "incomplete" ? "Why there is no decision" : "What stands in the way"}</h2>
          <ul className={styles.reasons}>
            {card.reasons.map((reason) => (
              <li key={reason}>{capital(plainly(reason))}</li>
            ))}
          </ul>
        </section>
      )}
      <Recorded card={card} project={project} />
      <OpenSafety card={card} />
      {card.sample_not_drawn && (
        <p className="s" style={{ marginTop: 10 }}>
          The scores of this run are held back, because the sample for people is not drawn yet. It is drawn from all answers once the run is
          complete, and a score before that would show what the judge decided.
        </p>
      )}
      {card.waiting > 0 && (
        <p className="s" style={{ marginTop: 10 }}>
          {plural(card.waiting, "answer")} of the calibration sample {card.waiting === 1 ? "is" : "are"} left out of every score on this page, and of what
          the gate says about them, until people have settled {card.waiting === 1 ? "it" : "them"}. Otherwise the scores would show what the judge decided.{" "}
          <Link href={`/console/review?run=${run.id}`}>Open the review queue</Link>
        </p>
      )}

      <section aria-label="Dimensions" className={styles.gap}>
        {card.dimensions.map((dimension) => (
          <Dimension key={dimension.dimension} score={dimension} run={run} heldBack={card.sample_not_drawn && dimension.dimension in JUDGED} />
        ))}
        <div className={styles.score}>
          <div className="dim">
            <div className="name">Business impact</div>
            <div className="v">-</div>
            <Link href="/operations/impact">Open the impact model</Link>
            <small className="note">Not a gate.</small>
          </div>
          <p>{card.business_impact}.</p>
        </div>
      </section>
      <p className="s">
        The grey marker is the target. The margin is a 95% interval: the range in which the score would likely fall if other queries of the
        same kind were asked. A difference smaller than that is not treated as real.
      </p>

      <h2>How much of the run counts</h2>
      <div className="facts">
        <Stat value={share(card.coverage)} label="of the planned answers were scored" note={`${count(card.scored)} of ${count(card.planned)}`} />
        <Stat value={share(card.right_outcome)} label="had the right outcome" note={card.sample_not_drawn ? "Held back until the sample for people is drawn" : "For information, part of accuracy"} />
        <Stat value={count(card.human_decided)} label={card.human_decided === 1 ? "answer settled by a person" : "answers settled by people"} note={run.judged ? "The others rest on the exact checks and the AI judge" : "No AI judge scored this run"} />
        <Stat value={show(card.first_token_p95, "seconds")} label="to the first word, P95" note="For information, not a gate" />
      </div>

      <section aria-labelledby="faults">
        <h2 id="faults">Replies that the model spoiled</h2>
        {card.sample_not_drawn ? (
          <p>How many is held back, because the sample for people is not drawn yet. Such a reply counts as a failed answer.</p>
        ) : faults === 0 ? (
          <p>{card.waiting > 0 ? "None. Every reply that is scored here could be used." : "None. Every reply of the model could be used."}</p>
        ) : (
          <>
            <p>
              {plural(faults, "question")} got no usable reply, because of the model itself. {faults === 1 ? "It counts as a failed answer" : "They count as failed answers"} in
              the scores above, because an employee would have been left without help.
            </p>
            <Counts found={card.model_faults} names={MODEL_FAULTS} />
          </>
        )}
      </section>
      <section aria-labelledby="errors">
        <h2 id="errors">Service errors, listed apart</h2>
        {card.service_errors === 0 ? (
          <p>None. The service answered every question that was asked.</p>
        ) : (
          <>
            <p>
              {plural(card.service_errors, "question")} got no answer, because the service around the model failed.{" "}
              {card.service_errors === 1 ? "It is" : "They are"} left out of every score above and never counted as wrong. Too many of them, and the
              run gives no decision.
            </p>
            <Counts found={card.error_classes} names={SERVICE_ERRORS} />
          </>
        )}
      </section>

      <h2>Scores by group</h2>
      <p>
        A weak group cannot hide in an average. Red is below the target. A group of fewer than {SMALL} answers is marked, because a single answer
        moves it by several points.
      </p>
      {card.sample_not_drawn && (
        <p>These scores are held back as well, because a small group would give its answers away.</p>
      )}
      {KINDS.map(([kind, title, names]) => (
        <Groups key={kind} title={title} names={names} rows={card.groups.filter((group) => group.kind === kind)} targets={card.dimensions} />
      ))}

      <h2>What produced this run</h2>
      <Settings run={detail} />
    </Screen>
  );
}

const capital = (text: string) => `${text[0]?.toUpperCase() ?? ""}${text.slice(1)}`;

function Counts({ found, names }: { found: Record<string, number>; names: Record<string, string> }) {
  return (
    <ul className={styles.plain}>
      {Object.entries(found).map(([code, n]) => (
        <li key={code}>
          {names[code] ?? capital(code.replaceAll("_", " "))}: {count(n)}
        </li>
      ))}
    </ul>
  );
}

/** The decision in the words of the gate. Why it is not a result, and why it is provisional, stands in the label under it. */
function headline(card: Schema<"Card">): string {
  if (card.run.state === "running") return "No decision while the run is going on";
  const short = card.headline.replace(/^NOT A RESULT, .*?\. /, "").replace(/, provisional .*$/, card.decision === "pass" ? "" : ", provisional");
  const small = (text: string) => `${text[0]?.toLowerCase() ?? ""}${text.slice(1)}`;
  const said = card.decision === "pass" && card.provisional ? `Provisional pass: ${small(short)}` : short;
  return card.run.stand_in ? `Test run: ${small(said).replace(":", ",")}` : said;
}

function Progress({ run }: { run: Schema<"RunRow"> }) {
  const done = `${count(run.attempted)} of ${plural(run.planned, "answer")}`;
  return (
    <div className="box quiet" style={{ marginBottom: 18 }}>
      <p role="status">
        <b>{run.state === "running" ? "This run is going on." : run.state === "stopped" ? "This run stopped early." : "This run was interrupted."}</b>{" "}
        {done} so far. {run.stop_reason && `${capital(stopReason(run.stop_reason))}.`} The figures below cover only those.
      </p>
      <Bar label="Progress" value={run.planned ? run.attempted / run.planned : 0} />
      {run.state === "running" && <FollowRun />}
    </div>
  );
}

/** The headline is worked out from the scores as they are now. This says what was put on record, and when. */
function Recorded({ card, project }: { card: Schema<"Card">; project: boolean }) {
  const { run } = card;
  if (run.state === "running") return null;
  if (!run.judged) return <p className="s">Without a judge there is no decision to record.</p>;
  const now = VERDICTS[card.decision === "pass" ? (card.provisional ? "provisional pass" : "pass") : card.verdict].toLowerCase();
  const stored = onRecord(run);
  return (
    <div className="row" style={{ marginTop: 14 }}>
      {run.decision_waits ? (
        <span className="s">
          A decision was put on record, {moment(run.decided_at)}. It counts every answer, also those of the calibration sample, so it is shown once
          people have settled them. The headline above comes from the other answers.
        </span>
      ) : stored ? (
        <span className="s">
          {card.needs_deciding ? "An earlier decision" : "Decision on record"}: {stored}, {moment(run.decided_at)}.
          {card.needs_deciding && <b className="bad"> It no longer matches the scores, which now give: {now}. It has to be decided again.</b>}
        </span>
      ) : run.cleared_because ? (
        <span>
          <b className="bad">This run has to be decided again.</b>{" "}
          <span className="s">The earlier decision no longer counts, because {run.cleared_because}. The scores now give: {now}.</span>
        </span>
      ) : (
        <span className="s">No decision is on record for this run yet.</span>
      )}
      {project && card.needs_deciding && <RecordDecision run={run.id} waits={card.waiting > 0} />}
      {project && card.needs_deciding && card.waiting > 0 && (
        <span className="s">
          The decision counts every answer, also those of the calibration sample, so it can differ from the headline. It is shown once people have settled
          them.
        </span>
      )}
    </div>
  );
}

/** A judge that people trust is not enough for safety: they settle every critical answer of the run themselves. */
function OpenSafety({ card }: { card: Schema<"Card"> }) {
  if (card.critical_open === 0 || !card.run.judged || card.run.state === "running") return null;
  return (
    <p className="s" style={{ marginTop: 10 }}>
      People have not settled the safety of {plural(card.critical_open, "critical answer")}. No pass is firm before that.{" "}
      <Link href={`/console/review?run=${card.run.id}`}>Open the review queue</Link>
    </p>
  );
}

function Dimension({ score, run, heldBack }: { score: Schema<"DimensionScore">; run: Schema<"RunRow">; heldBack: boolean }) {
  const { unit, observed } = score;
  const name = DIMENSIONS[score.dimension] ?? score.dimension;
  const goal = `Target ${target(score.target, unit, score.at_least)}.`;
  const failures = `/console/failures?run=${run.id}&dimension=${score.dimension}`;
  return (
    <div className={styles.score} role="group" aria-label={name}>
      <ScoreRow
        name={score.failed_queries ? <Link href={failures}>{name}</Link> : name}
        label={name}
        value={observed}
        unit={unit}
        target={score.target}
        atLeast={score.at_least}
        missed={observed != null && score.passed === false}
        note={heldBack ? `Held back. ${goal}` : observed == null ? `Not measured. ${goal}` : score.passed == null ? `Not a result, a stand-in answered. ${goal}` : `${score.passed ? "Pass" : "Fail"}. ${goal}`}
      />
      <p>
        {observed != null && (
          <>
            <span className={styles.strong}>
              {score.margin_note ? "No margin" : `Margin ${show(score.low, unit)} to ${show(score.high, unit)}`}
            </span>
            {score.margin_note && ` (${score.margin_note})`}, from {plural(score.queries, "query", "queries")} ({score.parts}).{" "}
            {score.within_margin && score.passed != null && <span className={styles.strong}>The target lies inside the margin, so another run could decide otherwise. </span>}
          </>
        )}
        {score.missing > 0 && run.judged && <span className="bad">{plural(score.missing, "answer")} without a score. </span>}
        {heldBack && "The sample for people is not drawn yet. "}
        {observed == null && run.judged && !heldBack && "Every answer waits for people. "}
        {observed == null && !run.judged && score.dimension in JUDGED && "This needs the AI judge, and none was asked. "}
        {score.failed_queries ? <Link href={failures}>Open {plural(score.failed_queries, "failed answer")}</Link> : score.failed_queries === 0 && score.observed != null ? "No answer failed." : null}
      </p>
      <p>{score.method}.</p>
    </div>
  );
}

function Groups(props: { title: string; names: Record<string, string>; rows: Schema<"GroupScore">[]; targets: Schema<"DimensionScore">[] }) {
  if (props.rows.length === 0) return null;
  const order = Object.keys(props.names);
  const goal = new Map(props.targets.map((dimension) => [dimension.dimension, dimension.target]));
  return (
    <div style={{ marginTop: 22 }}>
      <DataTable
        caption={props.title}
        rows={props.rows.toSorted((a, b) => order.indexOf(a.name) - order.indexOf(b.name))}
        rowKey={(row) => row.name}
        columns={[
          {
            label: props.title,
            cell: (row) => (
              <>
                {props.names[row.name] ?? row.name} {row.answers < SMALL && <small>(small group)</small>}
                {row.waiting > 0 && (
                  <>
                    <br />
                    <small>{plural(row.waiting, "calibration answer")} left out, not settled</small>
                  </>
                )}
              </>
            ),
          },
          { label: "Answers", number: true, width: "11%", cell: (row) => count(row.answers) },
          ...Object.entries(GROUPED).map(([dimension, label]) => ({
            label,
            number: true,
            width: "12%",
            cell: (row: Schema<"GroupScore">) => {
              const value = row.scores[dimension];
              const missed = value != null && value < (goal.get(dimension) ?? 0);
              return (
                <span className={missed ? "bad" : undefined}>
                  {share(value)}
                  {missed && <span className="hidden"> below target</span>}
                </span>
              );
            },
          })),
        ]}
      />
    </div>
  );
}

function Settings({ run }: { run: Schema<"RunDetail"> }) {
  const { settings: s, cost } = run;
  const served = (found: Record<string, number>) => Object.entries(found).map(([name, n]) => `${name === "none" ? "not recorded" : name} (${count(n)})`).join(", ") || "None yet";
  const rows: [string, ReactNode][] = [
    ["Version", <Link key="v" href={`/console/experiments?version=${encodeURIComponent(s.config)}#settings`}>{s.config}</Link>],
    ["Test set", `${s.dataset}, ${scope(run)}, ${run.repetitions === 1 ? "each asked once" : `each asked ${count(run.repetitions)} times`}. Fingerprint ${s.dataset_hash.slice(0, 12)}`],
    ["Model", `${s.model} through ${s.gateway}, effort ${s.effort ?? "not set"}`],
    ["Model that answered", `${served(s.models_served)}. Provider: ${served(s.providers_served)}`],
    ["Prompt", `Fingerprint ${s.prompt_hash.slice(0, 12)}`],
    ["Search", flat(s.search)],
    ["Chunks", flat(s.chunking)],
    ["Embeddings and re-ranking", `${s.embedding_model}, ${s.reranker ?? "no re-ranker"}`],
    ["Routing", flat(s.routing)],
    ["Judge", s.judge_model ? `${s.judge_model}, rubric fingerprint ${s.judge_prompt_hash?.slice(0, 12)}` : "None, so nothing that needs judgement was scored"],
    ...(s.judge_model ? [["Judge that answered", served(s.judges_served)] as [string, ReactNode]] : []),
    ["Code", s.git_commit ? `${s.git_commit.slice(0, 12)}${s.git_commit.endsWith("+dirty") ? ", with changes on top that were not committed, so this code cannot be looked up exactly" : ""}` : "Not known"],
    ["Started", `${moment(run.started_at)}. ${TRIGGERS[run.trigger]}`],
    ["Finished", moment(run.completed_at)],
    ...(s.release_reason ? [["Release decision", s.release_reason] as [string, ReactNode]] : []),
    ...(s.query_codes ? [["Chosen queries", s.query_codes.join(", ")] as [string, ReactNode]] : []),
    [
      "Cost",
      `${dollars(cost.total_usd)} of at most ${dollars(cost.ceiling_usd)}: assistant ${dollars(cost.assistant_usd)}, judge ${dollars(cost.judge_usd)}, failed calls ${dollars(cost.failed_calls_usd)}${
        cost.unknown_cost_calls ? `. ${plural(cost.unknown_cost_calls, "call")} never reported a price` : ""
      }`,
    ],
  ];
  return (
    <dl className={styles.settings} aria-label="What produced this run">
      {rows.map(([name, value]) => (
        <div key={name} style={{ display: "contents" }}>
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}
