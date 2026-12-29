"use client";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { messageOf } from "@/lib/api/call";
import type { Schema } from "@/lib/api/types";
import { dollars, plural } from "@/lib/format";

/** A native modal dialog: it keeps the focus inside, closes with Escape and gives the focus back. */
export function Dialog({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: string; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const name = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (open && !dialog?.open) dialog?.showModal();
    if (!open && dialog?.open) dialog.close();
  }, [open]);
  return (
    <dialog ref={ref} aria-labelledby={name} onClose={onClose}>
      {open && (
        <>
          <header>
            <h2 id={name}>{title}</h2>
            <button type="button" onClick={onClose}>
              Close
            </button>
          </header>
          {children}
        </>
      )}
    </dialog>
  );
}

/** Asks for the most that a paid run may cost. Every action that spends money goes through this: it shows the estimate and
 *  has no ceiling filled in. `onStart` gets the ceiling in dollars. If it throws, its message is shown and the dialog stays. */
export function SpendDialog(props: {
  open: boolean;
  onClose: () => void;
  title: string;
  children?: ReactNode;
  loadEstimate?: () => Promise<Schema<"CostEstimate">>;
  startLabel?: string;
  onStart: (ceiling: number) => Promise<void>;
}) {
  return (
    <Dialog open={props.open} onClose={props.onClose} title={props.title}>
      <SpendForm {...props} />
    </Dialog>
  );
}

function SpendForm({ children, loadEstimate, startLabel = "Start", onStart, onClose }: Parameters<typeof SpendDialog>[0]) {
  const [estimate, setEstimate] = useState<Schema<"CostEstimate"> | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useRef(loadEstimate);
  useEffect(() => {
    let wanted = true;
    load.current?.().then(
      (found) => wanted && setEstimate(found),
      (error) => wanted && setProblem(messageOf(error)),
    );
    return () => {
      wanted = false;
    };
  }, []);
  async function start(form: FormData) {
    setBusy(true);
    setProblem("");
    try {
      await onStart(Number(form.get("ceiling")));
      onClose();
    } catch (error) {
      setProblem(messageOf(error));
      setBusy(false);
    }
  }
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void start(new FormData(event.currentTarget));
      }}
    >
      {children}
      {loadEstimate && (
        <p role="status">
          {estimate
            ? `About ${dollars(estimate.total_usd)} for ${
                [estimate.answers > 0 && plural(estimate.answers, "answer"), estimate.judge_calls > 0 && plural(estimate.judge_calls, "judge call")].filter(Boolean).join(" and ") ||
                "nothing, because nothing is missing"
              }. Based on ${estimate.basis}.`
            : problem
              ? ""
              : "Working out the cost."}
        </p>
      )}
      <label>
        Stop when it has cost this many dollars
        <input name="ceiling" type="number" inputMode="decimal" min="0.01" max="50" step="0.01" required />
      </label>
      {problem && (
        <p className="bad" role="alert">
          {problem}
        </p>
      )}
      <div className="row" style={{ marginTop: 16 }}>
        <button type="submit" className="go" disabled={busy}>
          {busy ? "Starting" : startLabel}
        </button>
        <button type="button" onClick={onClose}>
          Cancel
        </button>
      </div>
    </form>
  );
}
