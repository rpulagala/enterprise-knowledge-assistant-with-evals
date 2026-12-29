"use client";
import { Fragment, useEffect, useRef, useState } from "react";
import { Loading } from "@/components/states";
import { OutcomeTag, SampleLabel } from "@/components/tag";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { COUNTRIES } from "@/lib/labels";
import { STANDING } from "@/lib/standing";
import styles from "./ask.module.css";
import { Feedback } from "./feedback";
import { bySection, type Cited } from "./source";

export type Turn = {
  key: number;
  question: string;
  notice: string | null;
  waiting: boolean;
  answer: Schema<"Answer"> | null;
  problem: { message: string; signedOut: boolean; notice: string | null } | null;
  failed: number | null; // the stored question whose last answer was a service error. A new try answers that one
  sent: Schema<"Escalation"> | null; // stays when the question is tried again. After a reload the API returns the same case
};

const STAND_IN = "[Stand-in reply, no model was used]"; // engine/standin.py puts it into the text. Here it is a label
const SLOW = 5_000; // ms

/** One question and what came back. Policy text and model text are only ever rendered as text. */
export function TurnView(props: {
  turn: Turn;
  newest: boolean;
  current: number | null;
  onOpen: (cited: Cited) => void;
  onRetry: () => void;
  onSent: (sent: Schema<"Escalation">) => void;
  onEdit: () => void;
  onSlow: () => void;
}) {
  const { turn, newest, current, onOpen, onRetry, onSent, onEdit, onSlow } = props;
  const { answer, problem } = turn;
  const top = useRef<HTMLElement>(null);
  useEffect(() => {
    // Show the new question, and later the start of its answer. An older turn never moves the page.
    if (newest && top.current && top.current.getBoundingClientRect().bottom > window.innerHeight) top.current.scrollIntoView({ block: "start" });
  }, [newest, turn.waiting]);
  // A case that was sent before there was an answer gets the sources of the answer that came later.
  const { sent } = turn;
  const attached = useRef<number | null>(null);
  useEffect(() => {
    if (!sent || sent.sources.length || !answer?.id || !answer.citations.length || answer.question_id !== sent.question_id) return;
    if (attached.current === answer.id) return;
    attached.current = answer.id;
    call(api.POST("/escalations", { body: { question_id: sent.question_id, answer_id: answer.id } })).then(onSent, () => {});
  }, [answer, sent, onSent]);
  const { notice, text } = split(turn);
  return (
    <article ref={top} className={styles.turn} aria-label={`Question ${turn.key}`}>
      <div className={styles.question}>
        <span className="hidden">You asked: </span>
        {turn.question}
      </div>
      <div role="alert">{notice && <p className={styles.notice}>{withLinks(notice)}</p>}</div>
      {turn.waiting && <Waiting onSlow={onSlow} />}
      {answer && (
        <>
          <div className={`row ${styles.kind}`}>
            <OutcomeTag outcome={answer.outcome} />
            {answer.stand_in && <SampleLabel>Stand-in reply, no model was used</SampleLabel>}
          </div>
          {text && <p className={styles.text}>{text}</p>}
          {answer.outcome !== "service_error" && <Sources answer={answer} current={current} onOpen={onOpen} />}
          {answer.outcome === "clarify" && (
            <p>
              <small>Each question is answered on its own, so ask the whole question again with the detail in it.</small>
            </p>
          )}
          {answer.outcome === "escalate_human" && !turn.sent && (
            <p>
              <small>Sending this opens a case with your question in it. It is not anonymous.</small>
            </p>
          )}
        </>
      )}
      {problem && (
        <>
          <OutcomeTag outcome="service_error" />
          <p className={styles.text}>I have no answer to give you. {problem.message}</p>
          {text && <p>{text}</p>}
          {!notice && <p>{problem.notice ?? STANDING}</p>}
        </>
      )}
      {!turn.waiting && (
        <Actions
          key={answer?.id ?? "none"}
          turn={turn}
          onRetry={onRetry}
          onSent={onSent}
          onEdit={onEdit}
        />
      )}
    </article>
  );
}

/** When an answer is urgent, the engine puts the fixed notice in front of its text. It may be a stronger one than the words
 *  of the question brought, so it replaces that one. */
function split({ answer, notice, problem }: Turn): { notice: string | null; text: string } {
  if (!answer) {
    // An error brings the numbers too, in case the request for them has failed. If the words signal danger, a second part follows.
    const [numbers, advice] = problem?.notice?.split("\n\n") ?? [];
    return advice ? { notice: notice ?? numbers!, text: advice } : { notice, text: "" };
  }
  let text = answer.text;
  if (answer.urgent) {
    const end = text.indexOf("\n\n");
    notice = end < 0 ? text : text.slice(0, end);
    text = end < 0 ? "" : text.slice(end + 2);
  }
  return { notice, text: answer.stand_in ? text.replace(STAND_IN, "").trim() : text };
}

/** Phone numbers of the fixed notice can be tapped. */
function withLinks(notice: string) {
  return notice.split(/\b(911|112|988|14416)\b/).map((part, index) =>
    index % 2 ? (
      <a key={index} href={`tel:${part}`}>
        {part}
      </a>
    ) : (
      <Fragment key={index}>{part}</Fragment>
    ),
  );
}

function Waiting({ onSlow }: { onSlow: () => void }) {
  const [slow, setSlow] = useState(false);
  const tell = useRef(onSlow);
  useEffect(() => {
    const timer = setTimeout(() => {
      setSlow(true);
      tell.current();
    }, SLOW);
    return () => clearTimeout(timer);
  }, []);
  return (
    <>
      <p>{slow ? "Still looking. This is taking longer than usual." : "Looking in the policies."}</p>
      <Loading label="Waiting for the answer" />
    </>
  );
}

function Sources({ answer, current, onOpen }: { answer: Schema<"Answer">; current: number | null; onOpen: (cited: Cited) => void }) {
  const sources = bySection(answer.citations);
  if (!sources.length) {
    return (
      <p>
        <small>No policy text was used for this reply.</small>
      </p>
    );
  }
  const country = answer.country_used;
  return (
    <>
      <div className="row" role="group" aria-label="Sources">
        {sources.map((cited) => (
          <button
            key={cited.section_id}
            type="button"
            className={styles.cite}
            aria-pressed={current === cited.section_id}
            onClick={() => onOpen(cited)}
          >
            {cited.document_title}, {cited.heading}
          </button>
        ))}
      </div>
      <p>
        <small>
          {country
            ? `Country used: ${COUNTRIES[country] ?? country}, from your profile.`
            : "Your profile has no country. If the rule differs by country, use the one for yours."}
        </small>
      </p>
    </>
  );
}

function Actions({ turn, onRetry, onSent, onEdit }: { turn: Turn; onRetry: () => void; onSent: (sent: Schema<"Escalation">) => void; onEdit: () => void }) {
  const { answer, problem, sent } = turn;
  const [trouble, setTrouble] = useState("");
  const busy = useRef(false);
  const failed = !!problem || answer?.outcome === "service_error";
  const question = answer?.question_id;

  async function send() {
    if (busy.current || sent || !question) return;
    busy.current = true;
    setTrouble("");
    try {
      onSent(await call(api.POST("/escalations", { body: { question_id: question, answer_id: failed ? null : answer.id } })));
    } catch (error) {
      setTrouble(`This was not sent. ${messageOf(error)}`);
    }
    busy.current = false;
  }

  const person = (question || sent) && (
    <button type="button" className={answer?.outcome === "escalate_human" && !sent ? "go" : undefined} aria-disabled={sent ? true : undefined} onClick={send}>
      {sent ? "Sent to a person" : "Send to a person"}
    </button>
  );
  return (
    <>
      {failed ? (
        <div className={`row ${styles.actions}`}>
          <button type="button" className="go" onClick={onRetry}>
            Try again
          </button>
          {problem?.signedOut && (
            <a className="button" href="/ask" target="_blank">
              Sign in, in a new tab
            </a>
          )}
          {person}
        </div>
      ) : (
        <Feedback answerId={answer?.id ?? null}>
          {answer?.outcome === "clarify" && (
            <button type="button" className="go" onClick={onEdit}>
              Edit my question
            </button>
          )}
          {person}
        </Feedback>
      )}
      <div role="status">
        {sent && (
          <div className={`box quiet ${styles.case}`}>
            <p>
              <b>
                Case {sent.id} is open with {sent.team}.
              </b>
            </p>
            <p>They have your question: {sent.question}</p>
            <p>
              {sent.sources.length
                ? `Sources attached: ${bySection(sent.sources)
                    .map((source) => `${source.document_title}, ${source.heading}`)
                    .join("; ")}.`
                : "There was no source to attach."}
            </p>
          </div>
        )}
      </div>
      {trouble && (
        <p className="bad" role="alert">
          {trouble}
        </p>
      )}
    </>
  );
}
