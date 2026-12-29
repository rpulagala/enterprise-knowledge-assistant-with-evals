"use client";
import Link from "next/link";
import { useState } from "react";
import { DataTable } from "@/components/data-table";
import { SpendDialog } from "@/components/dialog";
import { Screen } from "@/components/screen";
import { Empty, ErrorState } from "@/components/states";
import { Tag } from "@/components/tag";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { count, moment, plural, share, show, target } from "@/lib/format";
import { feedbackReason } from "@/lib/labels";
import { Measures } from "./measures";
import styles from "./monitoring.module.css";
import { type Loaded, periodFrom, PERIODS } from "./period";
import { RequestDialog } from "./request-dialog";
import { ResponseTime } from "./response-time";

const SHOWN = 10;

export function MonitoringView({ initial, mayChange, sample }: { initial: Loaded; mayChange: boolean; sample: boolean }) {
  const [loaded, setLoaded] = useState(initial);
  const [wanted, setWanted] = useState(initial.use.days);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [sampling, setSampling] = useState(false);
  const [remark, setRemark] = useState("");
  const { use, alerts, gaps, review } = loaded;

  async function load(days: number) {
    setWanted(days);
    setBusy(true);
    try {
      const [use, alerts, gaps, review] = await Promise.all([
        call(api.GET("/operations/monitoring", { params: { query: { days } } })),
        call(api.GET("/operations/alerts")),
        call(api.GET("/operations/gaps")),
        call(api.GET("/evaluation/review/live")),
      ]);
      setLoaded({ use, alerts, gaps, review, at: new Date().toISOString() });
      setProblem("");
      window.history.replaceState(null, "", days === 7 ? window.location.pathname : `?days=${days}`);
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }

  return (
    <Screen
      title="Monitoring"
      intro="What real use says after launch, and what it feeds back into the test set."
      label={sample ? "Not a result: a test program made up this traffic. No employee asked these questions." : undefined}
    >
      <div className="filters">
        <select aria-label="Period" value={wanted} disabled={busy} onChange={(event) => void load(periodFrom(event.target.value))}>
          {PERIODS.map(([days, name]) => (
            <option key={days} value={days}>
              {name}
            </option>
          ))}
        </select>
        <button type="button" onClick={() => void load(wanted)} disabled={busy}>
          {busy ? "Loading" : "Refresh"}
        </button>
        <span className={`s ${styles.updated}`} role="status">
          Read on {moment(loaded.at)}
        </span>
      </div>
      <p className="s" style={{ marginBottom: 20 }}>
        Only questions from employees count. Evaluation runs and stand-in replies are left out of every figure.
      </p>
      {problem && (
        <ErrorState
          title="The latest figures could not be loaded"
          message={`${problem} What you see below was read on ${moment(loaded.at)}.`}
          onRetry={() => void load(wanted)}
        />
      )}
      {use.live ? (
        <>
          <Measures measures={use.measures} days={use.days} />
          {(use.service_errors > 0 || use.unknown_cost > 0) && (
            <p>
              {use.service_errors > 0 && `The service failed for ${plural(use.service_errors, "answer")}. `}
              {use.unknown_cost > 0 && `The price of ${plural(use.unknown_cost, "answer")} was never reported, so the cost leaves them out.`}
            </p>
          )}
          <p>
            Groundedness comes from a random {share(use.sample_share)} of live answers, checked claim by claim by the AI judge.{" "}
            {use.sampled ? `${count(use.sampled)} ${use.sampled === 1 ? "answer was" : "answers were"} drawn in this period.` : "None was drawn in this period."}
          </p>
          {mayChange && (
            <div className="row">
              <button type="button" onClick={() => setSampling(true)}>
                Check a live sample
              </button>
              <span role="status">{remark}</span>
            </div>
          )}
          <ResponseTime hours={use.hours} target={use.latency_target} />
        </>
      ) : (
        <Empty title="No live traffic in this period">
          No employee question was answered in the last {use.days === 1 ? "24 hours" : `${use.days} days`}, so there is nothing to measure. The six
          measures and the response time appear after the first one.
        </Empty>
      )}

      <Alerts alerts={alerts} />
      <Gaps
        gaps={gaps}
        mayChange={mayChange}
        onChange={(changed) =>
          setLoaded((before) => ({
            ...before,
            gaps: { ...before.gaps, gaps: before.gaps.gaps.map((gap) => (gap.id === changed.id ? changed : gap)) },
          }))
        }
      />
      <NotHelpful review={review} />

      <SpendDialog
        open={sampling}
        onClose={() => setSampling(false)}
        title="Check a live sample"
        startLabel="Start the check"
        loadEstimate={() => call(api.GET("/operations/monitoring/sample/estimate"))}
        onStart={async (ceiling) => {
          const started = await call(api.POST("/operations/monitoring/sample", { body: { max_cost_usd: ceiling } }));
          setRemark(
            started.waiting
              ? `The judge is checking ${plural(started.waiting, "answer")}. Refresh in a few minutes.`
              : "No answer was drawn, so nothing was spent.",
          );
        }}
      >
        <p>
          This draws {share(use.sample_share)} of last week&apos;s live answers and asks a paid model whether the cited sections support each claim.
        </p>
        <p>Answers that were drawn before and not checked are included.</p>
      </SpendDialog>
    </Screen>
  );
}

function Alerts({ alerts }: { alerts: Schema<"Alert">[] }) {
  return (
    <section className={styles.section} aria-labelledby="alerts">
      <h2 id="alerts">Alerts</h2>
      <p className="s">
        One opens when a measure misses its target for a whole hour, and is resolved when an hour is within target again. It is shown here only. No
        message goes out.
      </p>
      {alerts.length ? (
        <DataTable
          caption="Alerts"
          rows={alerts}
          rowKey={(alert) => alert.id}
          columns={[
            { label: "Measure", width: "20%", cell: (alert) => <b>{alert.label.charAt(0).toUpperCase() + alert.label.slice(1)}</b> },
            {
              label: "Observed",
              width: "26%",
              cell: (alert) => `${show(alert.observed, alert.unit)}, target ${target(alert.target, alert.unit, alert.at_least)}`,
            },
            { label: "Missed from", cell: (alert) => moment(alert.breached_at) },
            { label: "Opened", cell: (alert) => moment(alert.opened_at) },
            { label: "Resolved", cell: (alert) => (alert.resolved_at ? moment(alert.resolved_at) : <Tag tone="red">Still open</Tag>) },
          ]}
        />
      ) : (
        <Empty title="No alerts">No measure has missed its target for an hour.</Empty>
      )}
    </section>
  );
}

function Gaps({ gaps, mayChange, onChange }: { gaps: Schema<"Gaps">; mayChange: boolean; onChange: (gap: Schema<"Gap">) => void }) {
  const [open, setOpen] = useState<number | null>(null);
  const [problem, setProblem] = useState("");
  async function covered(id: number) {
    setProblem("");
    try {
      onChange(await call(api.POST("/operations/gaps/{id}/{step}", { params: { path: { id, step: "resolved" } } })));
    } catch (error) {
      setProblem(messageOf(error));
    }
  }
  return (
    <section className={styles.section} aria-labelledby="gaps">
      <h2 id="gaps">Questions the documents cannot answer</h2>
      <p className="s">Grouped by topic. A request to the owner is drafted here and sent by a person.</p>
      {gaps.gaps.length ? (
        <DataTable
          caption="Unanswered topics"
          rows={gaps.gaps}
          rowKey={(gap) => gap.id}
          columns={[
            {
              label: "Topic",
              width: "46%",
              cell: (gap) => (
                <>
                  {gap.topic}
                  {gap.examples
                    .filter((example) => example !== gap.topic)
                    .map((example, index) => (
                      <small key={index} className={styles.examples}>
                        {example}
                      </small>
                    ))}
                </>
              ),
            },
            { label: "Asked", width: "14%", cell: (gap) => (gap.asked === 1 ? "once" : `${count(gap.asked)} times`) },
            {
              label: "Next step",
              cell: (gap) => {
                if (gap.state === "resolved") return <Tag tone="ink">Covered now</Tag>;
                const status =
                  gap.state === "sent" ? (
                    <Tag tone="ink">
                      Sent to {gap.owner ?? "the owner"} by a person
                    </Tag>
                  ) : gap.state === "drafted" ? (
                    <Tag>Request drafted, not sent</Tag>
                  ) : null;
                if (!mayChange) return status ?? "Waits for the project team";
                if (!gap.readable) return status ?? "Waits for somebody who may see it";
                return (
                  <div className="row">
                    {status}
                    {gap.state === "sent" ? (
                      <button type="button" onClick={() => void covered(gap.id)} aria-label={`Mark as covered: ${gap.topic}`}>
                        Mark as covered
                      </button>
                    ) : (
                      <button type="button" onClick={() => setOpen(gap.id)} aria-label={gap.state === "drafted" ? `Open the request: ${gap.topic}` : undefined}>
                        {gap.state === "drafted" ? "Open the request" : gap.owner ? `Ask ${gap.owner} for a policy` : "Ask for a policy"}
                      </button>
                    )}
                  </div>
                );
              },
            },
          ]}
        />
      ) : (
        <Empty title="No unanswered topics">Every live question so far was covered by a document.</Empty>
      )}
      {problem && (
        <p className="bad" role="alert">
          {problem}
        </p>
      )}
      <RequestDialog gap={gaps.gaps.find((gap) => gap.id === open) ?? null} owners={gaps.owners} onClose={() => setOpen(null)} onChange={onChange} />
    </section>
  );
}

function NotHelpful({ review }: { review: Schema<"LiveQueue"> }) {
  const newest = [...review.items].sort((a, b) => Number(a.settled) - Number(b.settled) || b.queued_at.localeCompare(a.queued_at));
  const waiting = review.total - review.settled;
  return (
    <section className={styles.section} aria-labelledby="not-helpful">
      <h2 id="not-helpful">Answers marked as not helpful</h2>
      <p>
        Each one goes to <Link href="/console/review?run=live">Human review</Link>, and a failed one can become a test query.
        {review.total > 0 && ` ${count(waiting)} of ${count(review.total)} ${waiting === 1 ? "waits" : "wait"} for a reviewer.`}
      </p>
      {newest.length ? (
        <>
          <DataTable
            caption="Answers marked as not helpful"
            rows={newest.slice(0, SHOWN)}
            rowKey={(item) => item.id}
            columns={[
              {
                label: "Question",
                width: "46%",
                cell: (item) => (
                  <>
                    {item.question} {item.stand_in && <Tag>Stand-in reply</Tag>}
                  </>
                ),
              },
              {
                label: "Reason",
                width: "26%",
                cell: (item) => (
                  <>
                    {feedbackReason(item.feedback_reason)}
                    {item.feedback_note && <small className={styles.examples}>{item.feedback_note}</small>}
                  </>
                ),
              },
              {
                label: "Review",
                cell: (item) =>
                  !item.settled ? (
                    <Tag>{item.taken ? "Being reviewed" : item.readable ? "Waits for review" : "Waits for a reviewer who may see it"}</Tag>
                  ) : (
                    <>
                      <Tag tone={item.failed ? "red" : "ink"}>{item.failed ? "Failed review" : "Passed review"}</Tag>
                      {item.test_query && <Tag>Test query {item.test_query}</Tag>}
                    </>
                  ),
              },
            ]}
          />
          {newest.length > SHOWN && <p className="s">{plural(newest.length - SHOWN, "older one", "older ones")} in <Link href="/console/review?run=live">Human review</Link>.</p>}
        </>
      ) : (
        <Empty title="No answer was marked as not helpful">They appear here as soon as an employee marks one.</Empty>
      )}
    </section>
  );
}
