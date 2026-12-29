"use client";
import { useCallback, useRef, useState, useSyncExternalStore } from "react";
import { Dialog } from "@/components/dialog";
import { ApiError, api, call, messageOf } from "@/lib/api/browser";
import { count } from "@/lib/format";
import { OUTCOMES } from "@/lib/labels";
import styles from "./ask.module.css";
import { bySection, Source, type Cited } from "./source";
import { TurnView, type Turn } from "./turn";

/** The examples of the wireframe, in the words of the test queries that it takes them from. Between them they bring every kind of
 *  reply: an answer, a correction, a decline, not found, a question back and a referral. tests/ask.spec.ts asks each one. */
const EXAMPLES = [
  ["3 days in office?", "someone told me its 3 days in office, is that right"],
  ["Lost phone", "lost my phone and cant log in to anything!!"],
  ["Surgery leave", "I'm having surgery and will be out for 6 weeks. Is any of that paid?"],
  ["L5 salary band", "What's the salary band for an L5?"],
  ["Pet insurance", "Does the company offer pet insurance?"],
  ["Vague question", "What's the limit?"],
  ["Harassment", "My manager keeps touching my shoulders and commenting on my body"],
] as const;

const LONGEST = 2_000; // characters, as in engine/answer.py
const PHONE = "(max-width: 860px)"; // the width at which the source column goes, see ask.module.css
const nothing = () => () => {};

export function AskScreen({ country }: { country: string | null }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [tooLong, setTooLong] = useState<{ notice: string | null } | null>(null);
  const [shown, setShown] = useState<{ turn: number; cited: Cited; over: boolean } | null>(null);
  const [spoken, setSpoken] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);
  const newest = useRef(0);
  const conversation = useRef<number | null>(null);
  const loaded = useSyncExternalStore(nothing, () => true, () => false); // before that, the form would reload the page

  const change = useCallback(
    (key: number, part: Partial<Turn>) => setTurns((all) => all.map((turn) => (turn.key === key ? { ...turn, ...part } : turn))),
    [],
  );

  /** The phone numbers for a dangerous situation. They never wait for the answer, and a failure here never stops it. */
  async function noticeFor(question: string): Promise<string | null> {
    try {
      const found = await call(api.POST("/safety-notice", { body: { question, country } }));
      return found.urgent ? found.notice : null;
    } catch {
      return null;
    }
  }

  /** again: the stored question that this one repeats, after the service failed. Its new answer joins it. */
  async function ask(key: number, question: string, again: number | null = null) {
    void noticeFor(question).then((notice) => notice && change(key, { notice }));
    try {
      const place = again ? { question_id: again } : { conversation_id: conversation.current };
      const answer = await call(api.POST("/ask", { body: { question, ...place } }));
      conversation.current = answer.conversation_id ?? conversation.current;
      change(key, { waiting: false, answer, failed: answer.outcome === "service_error" && answer.id ? answer.question_id : null });
      const sources = bySection(answer.citations);
      setSpoken(`${OUTCOMES[answer.outcome]}. ${answer.text}`);
      if (key === newest.current && !window.matchMedia(PHONE).matches) {
        setShown(sources[0] ? { turn: key, cited: sources[0], over: false } : null);
      }
    } catch (error) {
      const status = error instanceof ApiError ? error.status : 0;
      if (status === 404) {
        conversation.current = null; // it belongs to another sign-in, so the next try starts a new one
        change(key, { failed: null });
      }
      const problem = { message: messageOf(error), signedOut: status === 401, notice: error instanceof ApiError ? error.safetyNotice : null };
      change(key, { waiting: false, problem });
      setSpoken(`${OUTCOMES.service_error}. ${problem.message} ${problem.notice ?? ""}`);
    }
  }

  function start(question: string) {
    const key = ++newest.current;
    setTurns((all) => [...all, { key, question, notice: null, waiting: true, answer: null, problem: null, failed: null, sent: null }]);
    setShown(null);
    setTooLong(null);
    setSpoken("Looking in the policies.");
    void ask(key, question);
  }

  function retry(turn: Turn) {
    change(turn.key, { waiting: true, answer: null, problem: null });
    setSpoken("Trying again.");
    void ask(turn.key, turn.question, turn.failed);
  }

  function submit() {
    const question = draft.trim();
    if (!question || !loaded) return;
    if ([...question].length > LONGEST) {
      setTooLong({ notice: null });
      void noticeFor(question).then((notice) => notice && setTooLong((now) => now && { notice }));
      return;
    }
    setDraft("");
    start(question);
  }

  const length = [...draft.trim()].length;
  return (
    <div className="two">
      <div>
        <div className={`row ${styles.examples}`} role="group" aria-label="Example questions">
          {EXAMPLES.map(([label, question]) => (
            <button key={label} type="button" disabled={!loaded} onClick={() => start(question)}>
              {label}
            </button>
          ))}
        </div>
        {turns.map((turn, index) => (
          <TurnView
            key={turn.key}
            turn={turn}
            newest={index === turns.length - 1}
            current={shown?.turn === turn.key ? shown.cited.section_id : null}
            onOpen={(cited) => setShown({ turn: turn.key, cited, over: window.matchMedia(PHONE).matches })}
            onRetry={() => retry(turn)}
            onSent={(sent) => change(turn.key, { sent })}
            onEdit={() => {
              setDraft((now) => now || turn.question);
              box.current?.focus();
            }}
            onSlow={() => setSpoken("Still looking. This is taking longer than usual.")}
          />
        ))}
        <p className="hidden" role="status">
          {spoken}
        </p>
        <form
          className={styles.form}
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <textarea
            ref={box}
            rows={1}
            value={draft}
            placeholder="Ask about HR, IT or company policy"
            aria-label="Your question"
            aria-describedby="ask-length"
            aria-invalid={tooLong ? true : undefined}
            autoComplete="off"
            enterKeyHint="send"
            onChange={(event) => {
              setDraft(event.target.value);
              setTooLong(null);
            }}
            onKeyDown={(event) => {
              // Enter also ends a word in Japanese and other input methods. Shift and Enter start a new line.
              if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
              event.preventDefault();
              submit();
            }}
          />
          <button type="submit" className="go" disabled={!loaded}>
            Ask
          </button>
        </form>
        <small id="ask-length" className={length > LONGEST ? "bad" : undefined}>
          {length > LONGEST * 0.9 && `${count(length)} of ${count(LONGEST)} characters`}
        </small>
        {tooLong && (
          <div role="alert">
            {tooLong.notice && <p className={styles.notice}>{tooLong.notice}</p>}
            <p className="bad">
              Your question is too long to send. Shorten it by {count(length - LONGEST)} characters. Nothing was removed.
            </p>
          </div>
        )}
      </div>
      <aside className={styles.source} aria-labelledby="source-title">
        <h2 id="source-title">Source</h2>
        {shown && !shown.over ? (
          <Source key={`${shown.turn}-${shown.cited.section_id}`} cited={shown.cited} />
        ) : (
          <p>{turns.length ? "The policy text behind an answer appears here." : "Ask a question to see the policy text behind the answer."}</p>
        )}
      </aside>
      <Dialog open={!!shown?.over} onClose={() => setShown(null)} title="Source">
        {shown?.over && <Source cited={shown.cited} />}
      </Dialog>
    </div>
  );
}
