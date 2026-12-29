"use client";
import { useRouter } from "next/navigation";
import { useEffect, useEffectEvent, useState } from "react";
import { Dialog, SpendDialog } from "@/components/dialog";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { dollars } from "@/lib/format";

type Plan = { config: string; split: "dev" | "test"; repetitions: number; release_decision: string | null };

/** Starts a paid run in two steps: what to run, then what it costs and where to stop. The API decides whether it may run.
 *  Render it only for the project team. */
export function StartRun(props: { versions: { label: string; live: boolean }[]; config?: string; split?: "dev" | "test"; label?: string }) {
  const router = useRouter();
  const [step, setStep] = useState<"" | "choose" | "spend">("");
  const [split, setSplit] = useState(props.split ?? "dev");
  const [plan, setPlan] = useState<{ body: Plan; estimate: Schema<"CostEstimate"> } | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  // A dialog also reports its closing when the next step has replaced it.
  const close = (from: typeof step) => setStep((now) => (now === from ? "" : now));

  async function choose(form: FormData) {
    const body: Plan = {
      config: String(form.get("config")),
      split,
      repetitions: Number(form.get("repetitions")),
      release_decision: split === "test" ? String(form.get("reason") ?? "") : null,
    };
    setBusy(true);
    setProblem("");
    try {
      setPlan({ body, estimate: await call(api.POST("/evaluation/runs/estimate", { body })) });
      setStep("spend");
    } catch (error) {
      setProblem(messageOf(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button
        type="button"
        onClick={() => {
          setProblem("");
          setSplit(props.split ?? "dev");
          setStep("choose");
        }}
      >
        {props.label ?? "Start a run"}
      </button>
      <Dialog open={step === "choose"} onClose={() => close("choose")} title="What to run">
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void choose(new FormData(event.currentTarget));
          }}
        >
          <div className="fields">
            <label>
              Version
              <select name="config" defaultValue={props.config ?? props.versions.find((version) => version.live)?.label}>
                {props.versions.map((version) => (
                  <option key={version.label} value={version.label}>
                    {version.label}
                    {version.live ? " (live)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Split
              <select name="split" value={split} onChange={(event) => setSplit(event.target.value as Plan["split"])}>
                <option value="dev">Dev, guides changes</option>
                <option value="test">Test, for a release decision</option>
              </select>
            </label>
            <label>
              Times each query is asked
              <input name="repetitions" type="number" min="1" max="5" step="1" defaultValue="1" required />
            </label>
          </div>
          {split === "test" && (
            <>
              <p>Every look at the test split makes it a weaker proof. Its use is recorded with your name and this reason.</p>
              <label>
                Release decision that needs this run
                <textarea name="reason" maxLength={1000} />
              </label>
            </>
          )}
          {problem && (
            <p className="bad" role="alert">
              {problem}
            </p>
          )}
          <div className="row" style={{ marginTop: 16 }}>
            <button type="submit" className="go" disabled={busy}>
              {busy ? "Working out the cost" : "Continue to the cost"}
            </button>
          </div>
        </form>
      </Dialog>
      <SpendDialog
        open={step === "spend"}
        onClose={() => close("spend")}
        title="What it may cost"
        startLabel="Start the run"
        loadEstimate={async () => plan!.estimate}
        onStart={async (ceiling) => {
          const { run_id } = await call(api.POST("/evaluation/runs", { body: { ...plan!.body, max_cost_usd: ceiling } }));
          router.push(`/console/scorecard?run=${run_id}`);
        }}
      >
        <p>
          {plan?.body.config} on the {plan?.body.split} split.{" "}
          {plan?.estimate.stand_in
            ? "The stand-in is on, so no model is called and nothing is billed. The estimate is for real models, without the judge."
            : "This calls paid models."}{" "}
          A run that reaches the ceiling stops, keeps what it has and can be continued.
        </p>
      </SpendDialog>
    </>
  );
}

export function ResumeRun({ run }: { run: Schema<"RunDetail"> }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Continue this run
      </button>
      <SpendDialog
        open={open}
        onClose={() => setOpen(false)}
        title="Continue this run"
        startLabel="Continue the run"
        loadEstimate={() => call(api.GET("/evaluation/runs/{id}/resume/estimate", { params: { path: { id: run.id } } }))}
        onStart={async (ceiling) => {
          await call(api.POST("/evaluation/runs/{id}/resume", { params: { path: { id: run.id } }, body: { max_cost_usd: ceiling } }));
          router.refresh();
        }}
      >
        <p>
          Answers that exist are kept and not paid for again. The estimate below is for what is still missing. The ceiling covers the whole run,
          so it has to include the {dollars(run.cost.total_usd)} that it has cost already.
        </p>
      </SpendDialog>
    </>
  );
}

/** Reads the page again every few seconds while a run is going on. */
export function FollowRun() {
  const router = useRouter();
  const look = useEffectEvent(() => {
    if (document.visibilityState === "visible") router.refresh();
  });
  useEffect(() => {
    const timer = setInterval(look, 3_000);
    return () => clearInterval(timer);
  }, []);
  return null;
}

/** Stores the decision that the scorecard shows, so that it stays on record if the scores change later. */
export function RecordDecision({ run, waits }: { run: number; waits: boolean }) {
  const router = useRouter();
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  async function record() {
    setBusy(true);
    setProblem("");
    try {
      await call(api.POST("/evaluation/runs/{id}/gate", { params: { path: { id: run } } }));
      router.refresh();
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }
  return (
    <>
      <button type="button" onClick={record} disabled={busy}>
        {waits ? "Record a decision" : "Record this decision"}
      </button>
      {problem && (
        <span className="bad" role="alert">
          {problem}
        </span>
      )}
    </>
  );
}
