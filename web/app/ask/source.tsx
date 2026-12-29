"use client";
import { useEffect, useState } from "react";
import { Passage } from "@/components/passage";
import { ErrorState, Loading } from "@/components/states";
import { Tag } from "@/components/tag";
import { ApiError, api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { day } from "@/lib/format";

/** One section behind an answer, with everything that was quoted from it. */
export type Cited = Omit<Schema<"Citation">, "position" | "quote"> & { quotes: string[] };

export function bySection(citations: Schema<"Citation">[]): Cited[] {
  const found = new Map<number, Cited>();
  for (const { quote, ...citation } of citations) {
    const before = found.get(citation.section_id);
    if (before) before.quotes.push(quote);
    else found.set(citation.section_id, { ...citation, quotes: [quote] });
  }
  return [...found.values()];
}

type State = { section: Schema<"Section"> | null; problem: { gone: boolean; message: string } | null };
const LOADING: State = { section: null, problem: null };

/** The exact passage. It is read again under the rights of this person, so one that was withdrawn does not open. */
export function Source({ cited }: { cited: Cited }) {
  const [{ section, problem }, setState] = useState(LOADING);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let wanted = true;
    call(api.GET("/sections/{id}", { params: { path: { id: String(cited.section_id) } } })).then(
      (section) => wanted && setState({ section, problem: null }),
      (error) =>
        wanted && setState({ section: null, problem: { gone: error instanceof ApiError && error.status === 404, message: messageOf(error) } }),
    );
    return () => {
      wanted = false;
    };
  }, [cited.section_id, attempt]);

  if (problem?.gone) {
    return <p>This passage is not available any more. The policy may have changed since this answer, so ask again.</p>;
  }
  if (problem) {
    return (
      <ErrorState
        title="The passage did not load"
        message={problem.message}
        onRetry={() => {
          setState(LOADING);
          setAttempt((n) => n + 1);
        }}
      />
    );
  }
  if (!section) return <Loading label="Loading the passage" />;
  return (
    <>
      <Passage
        title={section.document_title}
        heading={section.heading}
        text={section.text}
        quotes={cited.quotes}
        note={`Section ${section.ref}, in effect since ${day(section.effective_date)}. Highlighted text supports the answer.`}
      />
      {section.trust === "third_party" && (
        <p>
          <Tag>Third party</Tag> <small>Written outside the company.</small>
        </p>
      )}
    </>
  );
}
