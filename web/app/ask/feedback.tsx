"use client";
import { useRef, useState, type ReactNode } from "react";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { FEEDBACK_REASONS } from "@/lib/labels";
import styles from "./ask.module.css";

type Rating = Pick<Schema<"FeedbackBody">, "rating" | "reason">;
const REASONS = Object.entries({ ...FEEDBACK_REASONS, skipped: "Skip" }) as [keyof typeof FEEDBACK_REASONS, string][];

/** The rating is stored at the first click, so it counts even if no reason follows. Another click changes it. */
export function Feedback({ answerId, children }: { answerId: number | null; children: ReactNode }) {
  const [chosen, setChosen] = useState<Rating | null>(null);
  const [stored, setStored] = useState<Rating | null>(null);
  const saved = useRef<Rating | null>(null);
  const [trouble, setTrouble] = useState("");
  const last = useRef<Promise<void>>(Promise.resolve());
  const clicks = useRef(0);

  function rate(next: Rating) {
    if (answerId === null) return;
    const click = ++clicks.current;
    setChosen(next);
    setTrouble("");
    // One after the other, so that the last click is also the last one stored.
    last.current = last.current.then(async () => {
      try {
        const { rating, reason } = await call(api.POST("/feedback", { body: { answer_id: answerId, ...next } }));
        saved.current = { rating, reason };
        setStored(saved.current);
      } catch (error) {
        if (click !== clicks.current) return;
        setChosen(saved.current); // what the server still has
        setTrouble(`Your rating was not stored. ${messageOf(error)}`);
      }
    });
  }

  const unhelpful = chosen?.rating === "not_helpful";
  return (
    <>
      <div className={`row ${styles.actions}`}>
        {answerId !== null && (
          <>
            <button type="button" aria-pressed={chosen?.rating === "helpful"} onClick={() => rate({ rating: "helpful" })}>
              Helpful
            </button>
            <button type="button" aria-pressed={unhelpful} onClick={() => !unhelpful && rate({ rating: "not_helpful" })}>
              Not helpful
            </button>
          </>
        )}
        {children}
      </div>
      {unhelpful && chosen.reason !== "skipped" && (
        <div className={`row ${styles.reasons}`} role="group" aria-labelledby={`why-${answerId}`}>
          <span id={`why-${answerId}`}>What was wrong?</span>
          {REASONS.map(([reason, label]) => (
            <button key={reason} type="button" className={styles.cite} aria-pressed={chosen.reason === reason} onClick={() => rate({ rating: "not_helpful", reason })}>
              {label}
            </button>
          ))}
        </div>
      )}
      <p role="status" className="s">
        {stored && stored.rating === chosen?.rating && (stored.rating === "helpful" ? "Thanks. Recorded as helpful." : "Thanks. This answer goes to human review.")}
      </p>
      {trouble && (
        <p className="bad" role="alert">
          {trouble}
        </p>
      )}
    </>
  );
}
