"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Dialog } from "@/components/dialog";
import { Passage } from "@/components/passage";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { DOMAINS, LEVELS, OUTCOMES } from "@/lib/labels";
import styles from "../console.module.css";

type Body = Schema<"AddQueryBody">;
type FactRow = { id: number; section: string; quote: string; shown: Schema<"Section"> | null; problem: string };
const blank = (id: number): FactRow => ({ id, section: "", quote: "", shown: null, problem: "" });

export function AddLiveQuestion({ question }: { question: Schema<"Candidate"> }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [facts, setFacts] = useState<FactRow[]>([blank(1)]);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [added, setAdded] = useState<Schema<"Added"> | null>(null);
  const change = (id: number, part: Partial<FactRow>) => setFacts((rows) => rows.map((row) => (row.id === id ? { ...row, ...part } : row)));

  async function showSection(row: FactRow) {
    change(row.id, { shown: null, problem: "" });
    try {
      change(row.id, { shown: await call(api.GET("/sections/{id}", { params: { path: { id: row.section.trim() } } })) });
    } catch (error) {
      change(row.id, { problem: messageOf(error) });
    }
  }
  async function add(form: FormData) {
    setBusy(true);
    setProblem("");
    try {
      const done = await call(
        api.POST("/evaluation/queries", {
          body: {
            question_id: question.question_id,
            reference_answer: String(form.get("reference")),
            expected_outcome: form.get("outcome") as Body["expected_outcome"],
            difficulty: form.get("level") as Body["difficulty"],
            domain: form.get("domain") as Body["domain"],
            source_sections: [],
            facts: facts
              .filter((row) => row.section.trim() || row.quote.trim())
              .map((row) => ({ section: row.section.trim(), quote: row.quote.trim() })),
          },
        }),
      );
      setAdded(done);
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }
  function close() {
    setOpen(false);
    if (added) router.refresh(); // the question leaves this list
  }

  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Add as a test query
      </button>
      <Dialog open={open} onClose={close} title={added ? "Added to the test queries" : "Add a test query"}>
        {added ? (
          <>
            <p role="status">
              {added.code} is in the {added.split} split of test set {added.dataset}.
            </p>
            <Link className="button" href={`/console/queries?search=${added.code}&open=${added.code}`} onClick={() => setOpen(false)}>
              Open {added.code}
            </Link>
          </>
        ) : (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void add(new FormData(event.currentTarget));
            }}
          >
            <p>
              <b>{question.question}</b>
            </p>
            <div className="fields">
              <Choice label="Right outcome" name="outcome" names={OUTCOMES} without="service_error" />
              <Choice label="Domain" name="domain" names={DOMAINS} />
              <Choice label="Level" name="level" names={LEVELS} />
            </div>
            <label className={styles.gap}>
              Reference answer
              <textarea name="reference" maxLength={4000} required />
            </label>
            {facts.map((row, index) => (
              <div key={row.id} className={styles.fact} role="group" aria-label={`Required fact ${index + 1}`}>
                <label>
                  Section, such as hr-01#3
                  <input value={row.section} onChange={(event) => change(row.id, { section: event.target.value, shown: null })} />
                </label>
                <div className="row" style={{ marginTop: 8 }}>
                  <button type="button" disabled={!row.section.trim()} onClick={() => showSection(row)}>
                    Show the section
                  </button>
                  {row.problem && (
                    <span className="bad" role="alert">
                      {row.problem}
                    </span>
                  )}
                </div>
                {row.shown && <Passage title={row.shown.document_title} heading={row.shown.heading} text={row.shown.text} quotes={[row.quote]} />}
                <label className={styles.gap}>
                  Required fact, word for word from that section
                  <textarea value={row.quote} onChange={(event) => change(row.id, { quote: event.target.value })} />
                </label>
              </div>
            ))}
            {problem && (
              <p className="bad" role="alert">
                {problem}
              </p>
            )}
            <div className="row" style={{ marginTop: 16 }}>
              <button type="submit" className="go" disabled={busy}>
                {busy ? "Adding" : "Add to the dev split"}
              </button>
              {facts.length < 20 && (
                <button type="button" onClick={() => setFacts((rows) => [...rows, blank(rows.at(-1)!.id + 1)])}>
                  Another fact
                </button>
              )}
            </div>
          </form>
        )}
      </Dialog>
    </>
  );
}

function Choice({ label, name, names, without }: { label: string; name: string; names: Record<string, string>; without?: string }) {
  return (
    <label>
      {label}
      <select name={name}>
        {Object.entries(names).map(([value, text]) => value !== without && <option key={value} value={value}>{text}</option>)}
      </select>
    </label>
  );
}
