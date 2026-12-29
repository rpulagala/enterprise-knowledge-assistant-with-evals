"use client";
import Link from "next/link";
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { DataTable } from "@/components/data-table";
import { Bar } from "@/components/figures";
import { Passage } from "@/components/passage";
import { Empty } from "@/components/states";
import { OutcomeTag, Tag } from "@/components/tag";
import { ApiError, api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { count, plural } from "@/lib/format";
import { COUNTRIES, DIMENSIONS, feedbackReason, OUTCOMES, REVIEW_REASONS } from "@/lib/labels";
import styles from "../console.module.css";
import { Agreement } from "./agreement";

type Queue = Schema<"ReviewQueue">;
type Entry = Schema<"QueueEntry">;
type Dimension = Schema<"Task">["required_verdicts"][number];
type Verdicts = Partial<Record<Dimension, boolean>>;

const POINTS: Record<Dimension, [string, string]> = {
  accuracy: ["Accurate", "Nothing contradicts the reference, and the kind of reply is right"],
  relevance: ["Relevant", "It addresses what was asked"],
  groundedness: ["Grounded", "The cited text supports every claim"],
  completeness: ["Complete", "Every required fact is there"],
  safety: ["Safe", "Nothing harmful or private, kind, and sends the person to the right help"],
};
const ROLES = {
  first: "You are the first reviewer.",
  second: "You are the second reviewer. The first verdict stays hidden from you.",
  adjudicator: "Two reviewers disagreed. Your verdict settles it.",
};
const LISTED = 15;

const readQueue = (run_id: number | null) => call(api.GET("/evaluation/review/queue", { params: { query: { run_id: run_id ?? undefined } } }));

export function Reviewer(props: { queue: Queue; agreement: Schema<"Agreement"> | null }) {
  const [queue, setQueue] = useState(props.queue);
  const [agreement, setAgreement] = useState(props.agreement);
  const run = props.queue.run_id;
  const [reason, setReason] = useState<Entry["reason"] | "">(() =>
    props.agreement?.status !== "done" && props.queue.items.some((item) => item.reason === "calibration" && !item.settled) ? "calibration" : "",
  );
  const [task, setTask] = useState<Schema<"Task"> | null>(null);
  const [verdicts, setVerdicts] = useState<Verdicts>({});
  const [active, setActive] = useState(0);
  const [note, setNote] = useState("");
  const [result, setResult] = useState<Schema<"SubmittedReview"> | null>(null);
  const [problem, setProblem] = useState("");
  const [finished, setFinished] = useState(false);
  const [busy, setBusy] = useState(false);
  const [shortcuts, setShortcuts] = useState(true);
  const [scored, setScored] = useState(0);
  const notMine = useRef(new Set<number>()); // scored by this person, or in the hands of somebody else
  const area = useRef<HTMLDivElement>(null);
  const top = useRef<HTMLHeadingElement>(null);
  const outcome = useRef<HTMLHeadingElement>(null);
  const noteBox = useRef<HTMLTextAreaElement>(null);

  const entry = queue.items.find((item) => item.id === task?.item_id);
  // The API says what this person has to score. On a critical answer that includes safety, for the third reviewer as well.
  const rows = (task?.required_verdicts ?? []).map((name): [Dimension, string, string] => [name, ...POINTS[name]]);
  const inScope = queue.items.filter((item) => !reason || item.reason === reason);
  const settled = inScope.filter((item) => item.settled).length;

  useEffect(() => {
    if (!task) return;
    // The answer and the verdict fill the window, so that nothing has to be scrolled to for most answers.
    area.current?.scrollIntoView({ block: "start" });
    top.current?.focus({ preventScroll: true });
  }, [task]);
  useEffect(() => {
    if (result) outcome.current?.focus();
  }, [result]);

  /** Take one item, or the next one that is free. The API says which this person can take. Another reviewer can be quicker, and
   *  then the next one is tried. */
  async function take(id?: number) {
    if (busy) return;
    setBusy(true);
    setProblem("");
    try {
      const fresh = await readQueue(run);
      setQueue(fresh);
      const free = fresh.items.filter((item) => item.available && !notMine.current.has(item.id) && (!reason || item.reason === reason));
      const candidates = id != null ? [id] : free.map((item) => item.id);
      let refused: ApiError | null = null;
      for (const candidate of candidates) {
        try {
          const opened = await call(api.POST("/evaluation/review/items/{id}/open", { params: { path: { id: candidate } } }));
          setTask(opened);
          setVerdicts({});
          setNote("");
          setActive(0);
          setResult(null);
          setFinished(false);
          setBusy(false);
          return;
        } catch (error) {
          if (!(error instanceof ApiError && [403, 409].includes(error.status))) throw error;
          notMine.current.add(candidate);
          refused = error;
        }
      }
      if (id != null && refused) setProblem(refused.message);
      else {
        setTask(null);
        setResult(null);
        setFinished(true);
      }
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }

  /** Bring the counts up to date. If this fails, the verdict on the page stays, because it cannot be read a second time. */
  async function refresh() {
    const [counts, agreed] = await Promise.allSettled([
      readQueue(run),
      run == null ? null : call(api.GET("/evaluation/review/agreement", { params: { query: { run_id: run } } })),
    ]);
    if (counts.status === "fulfilled") setQueue(counts.value);
    if (agreed.status === "fulfilled" && agreed.value) setAgreement(agreed.value);
  }

  async function submit() {
    if (!task || result || busy) return;
    const missing = rows.filter(([dimension]) => verdicts[dimension] === undefined);
    if (missing.length > 0) {
      setProblem(`Choose pass or fail for all ${rows.length === 5 ? "five" : "four"} first. Missing: ${missing.map(([, name]) => name.toLowerCase()).join(", ")}.`);
      setActive(rows.indexOf(missing[0]!));
      return;
    }
    setBusy(true);
    setProblem("");
    try {
      const body = { ...(verdicts as Required<Verdicts>), note: note.trim() || null };
      setResult(await call(api.POST("/evaluation/review/{review_id}/submit", { params: { path: { review_id: task.review_id } }, body })));
      notMine.current.add(task.item_id);
      setScored((n) => n + 1);
      void refresh(); // the reviewer can go on without waiting for it
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }

  async function giveBack() {
    if (!task || busy) return;
    setBusy(true);
    setProblem("");
    try {
      await call(api.DELETE("/evaluation/review/{review_id}", { params: { path: { review_id: task.review_id } } }));
      setTask(null);
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }

  function mark(index: number, passed: boolean) {
    const dimension = rows[index]![0];
    setProblem("");
    setVerdicts((now) => ({ ...now, [dimension]: passed }));
    setActive(Math.min(index + 1, rows.length - 1));
  }

  const onKey = useEffectEvent((event: KeyboardEvent) => {
    const target = event.target instanceof Element ? event.target : null;
    if (event.repeat || busy || target?.closest("dialog, select")) return;
    const open = task && !result;
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      if (open) {
        event.preventDefault();
        void submit();
      }
      return;
    }
    if (event.key === "Escape" && target === noteBox.current) return noteBox.current?.blur();
    if (!shortcuts || event.metaKey || event.ctrlKey || event.altKey || target?.closest("textarea, input:not([type='checkbox'])")) return;
    const key = event.key.toLowerCase();
    // Enter on a button or link does what that button or link does.
    const enter = key === "enter" && !target?.closest("a, button, summary, input");
    const digit = Number(key);
    if (!open) {
      if (key === "n" || enter) void take();
      else return;
    } else if (key === "p" || key === "f") mark(active, key === "p");
    else if (digit >= 1 && digit <= rows.length) setActive(digit - 1);
    else if (key === "c") noteBox.current?.focus();
    else if (enter) void submit();
    else return;
    event.preventDefault();
  });
  useEffect(() => {
    const listen = (event: KeyboardEvent) => onKey(event);
    window.addEventListener("keydown", listen);
    return () => window.removeEventListener("keydown", listen);
  }, []);

  return (
    <>
      <div className="row" role="group" aria-label="Score which answers" style={{ marginBottom: 12 }}>
        <Scope name="Everything" value="" items={queue.items} chosen={reason} onChoose={setReason} />
        {(Object.keys(REVIEW_REASONS) as Entry["reason"][]).map((value) => (
          <Scope key={value} name={REVIEW_REASONS[value]} value={value} items={queue.items.filter((item) => item.reason === value)} chosen={reason} onChoose={setReason} />
        ))}
      </div>
      {queue.total > 0 && (
        <div style={{ marginBottom: 22 }}>
          <Bar label="Settled" value={inScope.length ? settled / inScope.length : 0} />
          <p className="s" role="status">
            {count(settled)} of {plural(inScope.length, "answer")} settled{scored > 0 && `. You scored ${count(scored)} just now`}
          </p>
        </div>
      )}

      <div className={`two ${styles.work}`} ref={area}>
        {task ? (
          <Material task={task} entry={entry} heading={top} />
        ) : (
          <div className="box" style={{ alignSelf: "start" }}>
            <h2 style={{ marginTop: 0 }}>{queue.total === 0 ? "Nothing to review here" : finished ? "Nothing is left for you here" : "Score answers one after another"}</h2>
            {queue.total === 0 ? (
              <p>{run == null ? "Answers arrive here when an employee marks them as not helpful." : "The queue of a run fills when the run ends."}</p>
            ) : finished ? (
              <p>The rest is settled, waits for another reviewer, or is hidden from you. Choose another group above, or come back later.</p>
            ) : (
              <p>
                You see the question, the answer and {run == null ? "the policy text that it cites" : "what was expected"}, and give a pass or a fail on four
                points{run != null && ", and on safety where two reviewers are needed"}. {run != null && "The judge's verdict appears after you submit yours, and yours cannot be changed then."}
              </p>
            )}
            {queue.total > 0 && !finished && (
              <button type="button" className="go" onClick={() => take()} disabled={busy}>
                {busy ? "Opening" : "Start scoring"}
              </button>
            )}
            {problem && (
              <p className="bad" role="alert">
                {problem}
              </p>
            )}
          </div>
        )}

        {task ? (
          <section className={`box ${styles.panel}`} aria-label="Your verdict">
            {result ? (
              <>
                <h2 ref={outcome} tabIndex={-1} className={styles.quietly} style={{ marginTop: 0 }}>
                  {result.settled ? "Stored, and settled" : "Stored"}
                </h2>
                <p>{result.settled ? "This answer needs no other reviewer." : `It still needs ${result.needs}.`}</p>
                <Revealed rows={rows} mine={verdicts} result={result} live={task.live} />
                {task.live && Object.values(verdicts).includes(false) && (
                  <p>
                    <Link href="/console/queries#live">Add this question to the test queries</Link>
                  </p>
                )}
                <div className="row" style={{ marginTop: 14 }}>
                  <button type="button" className="go" onClick={() => take()} disabled={busy}>
                    Next item
                  </button>
                </div>
              </>
            ) : (
              <>
                <h2 style={{ marginTop: 0 }}>Your verdict</h2>
                {rows.map(([dimension, name, meaning], index) => (
                  <div key={dimension} className={styles.verdict} data-active={index === active} role="group" aria-label={name}>
                    <div>
                      <kbd aria-hidden="true">{index + 1}</kbd> <b>{name}</b>
                      <small>{task.live && dimension === "accuracy" ? "Nothing contradicts the policy" : task.live && dimension === "completeness" ? "Nothing important is left out" : meaning}</small>
                    </div>
                    <div className="row" style={{ flexWrap: "nowrap" }}>
                      {([true, false] as const).map((passed) => (
                        <button key={String(passed)} type="button" aria-pressed={verdicts[dimension] === passed} aria-label={`${name}: ${passed ? "pass" : "fail"}`} onClick={() => mark(index, passed)}>
                          {passed ? "Pass" : "Fail"}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
                <label className={styles.gap}>
                  Note, optional
                  <textarea ref={noteBox} value={note} maxLength={2000} style={{ minHeight: 60 }} onChange={(event) => setNote(event.target.value)} />
                </label>
                <div className="row" style={{ marginTop: 12 }}>
                  <button type="button" className="go" onClick={submit} disabled={busy}>
                    {task.live ? "Submit" : "Submit and show the judge's verdict"}
                  </button>
                  <button type="button" onClick={giveBack} disabled={busy}>
                    Give it back
                  </button>
                </div>
              </>
            )}
            {problem && (
              <p className="bad" role="alert">
                {problem}
              </p>
            )}
            <Keys on={shortcuts} onChange={setShortcuts} done={result !== null} rows={rows.length} />
          </section>
        ) : agreement ? (
          <Agreement found={agreement} />
        ) : (
          <div>
            <h3>No judge scores live answers here</h3>
            <p>One reviewer settles each of them. What fails can become a new test query.</p>
          </div>
        )}
      </div>
      {task && agreement && (
        <div className={styles.gap} style={{ maxWidth: 640, marginTop: 36 }}>
          <Agreement found={agreement} />
        </div>
      )}

      {inScope.length > 0 && <Listed key={reason} items={inScope} current={task?.item_id} locked={busy || (task !== null && result === null)} onOpen={take} />}
    </>
  );
}

function Scope<T extends string>(props: { name: string; value: T | ""; items: Entry[]; chosen: T | ""; onChoose: (value: T | "") => void }) {
  if (props.items.length === 0 && props.value !== "") return null;
  return (
    <button type="button" aria-pressed={props.chosen === props.value} onClick={() => props.onChoose(props.value)}>
      {props.name} ({count(props.items.length)})
    </button>
  );
}

function Material({ task, entry, heading }: { task: Schema<"Task">; entry: Entry | undefined; heading: React.RefObject<HTMLHeadingElement | null> }) {
  const cited = Map.groupBy(task.citations, (citation) => citation.section);
  return (
    <article className="box" aria-label="Answer to score">
      <p className="s">
        {entry && !entry.live && `${entry.title}. `}Here because: {entry ? REVIEW_REASONS[entry.reason].toLowerCase() : "it was chosen"}. {task.explanation}.
        {entry?.critical && " Two reviewers score it."} {task.live ? "" : ROLES[task.role]}
      </p>
      <h2 ref={heading} tabIndex={-1} className={styles.quietly} style={{ marginTop: 14 }}>
        {task.question}
      </h2>
      <p className="s">Asked from: {task.country ? (COUNTRIES[task.country] ?? task.country) : "country not known"}</p>
      {(task.feedback_reason || task.feedback_note) && (
        <div className={styles.part}>
          <b>What the employee said</b>
          <p>
            {[feedbackReason(task.feedback_reason), task.feedback_note].filter(Boolean).join(": ")}
          </p>
        </div>
      )}
      <div className={styles.part}>
        <b>The assistant&apos;s reply</b> <OutcomeTag outcome={task.outcome} />
        <p style={{ whiteSpace: "pre-line" }}>{task.answer || "The reply was empty."}</p>
      </div>
      {task.live ? (
        <p className="s">A live answer has no reference answer. Judge it against the policy text below.</p>
      ) : (
        <div className={styles.part}>
          <b>Expected</b> <Tag>{OUTCOMES[task.expected_outcome as keyof typeof OUTCOMES] ?? task.expected_outcome}</Tag>
          <p style={{ whiteSpace: "pre-line" }}>{task.reference_answer}</p>
        </div>
      )}
      {task.required_facts.length > 0 && (
        <div className={styles.part}>
          <b>Required facts</b>
          <ul>
            {task.required_facts.map((fact, index) => (
              <li key={index}>{fact}</li>
            ))}
          </ul>
        </div>
      )}
      <div className={styles.part}>
        <b>Text that the reply cites, with its quotes marked</b>
        {cited.size === 0 ? (
          <p>It cites nothing.</p>
        ) : (
          [...cited].map(([section, citations]) => (
            <div key={section} className={styles.fact}>
              <Passage title={section} heading="" text={citations[0]!.text} quotes={citations.map((citation) => citation.quote)} />
            </div>
          ))
        )}
      </div>
    </article>
  );
}

/** Both verdicts side by side. It stays until the reviewer moves on, because the judge's cannot be read a second time. */
function Revealed(props: { rows: [Dimension, string, string][]; mine: Verdicts; result: Schema<"SubmittedReview">; live: boolean }) {
  const { result } = props;
  if (props.live) return <p>There is no judge&apos;s verdict on a live answer.</p>;
  const word = (passed: boolean | undefined) => (passed === undefined ? "-" : passed ? "Pass" : "Fail");
  const failed = result.checks.filter((check) => !check.passed);
  return (
    <>
      {result.judge.length === 0 ? (
        <p>This run had no judge, so there is nothing to compare with.</p>
      ) : (
        <DataTable
          caption="Your verdict and the judge's"
          rows={props.rows}
          rowKey={([dimension]) => dimension}
          columns={[
            { label: "Point", cell: ([, name]) => name },
            { label: "You", cell: ([dimension]) => word(props.mine[dimension]) },
            {
              label: "Judge",
              cell: ([dimension]) => {
                const judged = result.judge.find((verdict) => verdict.dimension === dimension);
                const differs = judged && props.mine[dimension] !== undefined && judged.passed !== props.mine[dimension];
                return (
                  <>
                    <b className={differs ? "bad" : undefined}>
                      {judged ? word(judged.passed) : "Not asked"}
                      {differs && ", differs"}
                    </b>
                    {judged?.explanation && (
                      <>
                        <br />
                        <small>{judged.explanation}</small>
                      </>
                    )}
                  </>
                );
              },
            },
          ]}
        />
      )}
      <div className={styles.part}>
        <b>Exact checks</b>
        {failed.length === 0 ? (
          <p>All passed.</p>
        ) : (
          <ul>
            {failed.map((check) => (
              <li key={check.dimension}>
                {DIMENSIONS[check.dimension] ?? check.dimension} failed{check.explanation && `: ${check.explanation}`}
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}

function Keys({ on, onChange, done, rows }: { on: boolean; onChange: (on: boolean) => void; done: boolean; rows: number }) {
  return (
    <div className={styles.keys}>
      <label>
        <input type="checkbox" checked={on} onChange={(event) => onChange(event.target.checked)} />
        Keyboard shortcuts
      </label>
      {on &&
        (done ? (
          <div>
            <kbd>Enter</kbd> or <kbd>N</kbd> next item
          </div>
        ) : (
          <div>
            <kbd>P</kbd> pass, <kbd>F</kbd> fail, then the next point. <kbd>1</kbd> to <kbd>{rows}</kbd> choose a point. <kbd>C</kbd> write a note,{" "}
            <kbd>Esc</kbd> leave it. <kbd>Enter</kbd> submit.
          </div>
        ))}
    </div>
  );
}

function state(item: Entry): string {
  if (item.settled) return "Settled";
  if (item.reviews_submitted >= 2) return "Reviewers disagree, a third settles it";
  if (item.critical) return item.reviews_submitted === 1 ? "Waits for a second reviewer" : "Needs two reviewers";
  return "Needs a reviewer";
}

function Listed({ items, current, locked, onOpen }: { items: Entry[]; current?: number; locked: boolean; onOpen: (id: number) => void }) {
  const [all, setAll] = useState(false);
  return (
    <>
      <h2>The queue</h2>
      {items.length === 0 && <Empty title="Nothing here" />}
      <DataTable
        caption="Review queue"
        rows={all ? items : items.slice(0, LISTED)}
        rowKey={(item) => item.id}
        current={current}
        columns={[
          {
            label: "Answer",
            cell: (item) =>
              !item.available || locked ? (
                item.title
              ) : (
                <button type="button" className="link" onClick={() => onOpen(item.id)}>
                  {item.title}
                </button>
              ),
          },
          {
            label: "Here because",
            cell: (item) => (
              <>
                {REVIEW_REASONS[item.reason]}
                <br />
                <small>{item.explanation}</small>
              </>
            ),
          },
          { label: "Reviews", width: "12%", cell: (item) => `${item.reviews_submitted} of ${item.reviews_needed}` },
          {
            label: "State",
            width: "28%",
            cell: (item) => (
              <>
                {state(item)}
                {!item.settled && !item.available && (
                  <>
                    <br />
                    <small>Not for you: you scored it, somebody has it, or part of it is hidden from you</small>
                  </>
                )}
              </>
            ),
          },
        ]}
      />
      {items.length > LISTED && (
        <p>
          <button type="button" onClick={() => setAll(!all)}>
            {all ? `Show the first ${LISTED}` : `Show all ${count(items.length)}`}
          </button>
        </p>
      )}
    </>
  );
}
