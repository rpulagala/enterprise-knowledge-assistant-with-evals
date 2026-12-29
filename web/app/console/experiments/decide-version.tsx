"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, call, messageOf } from "@/lib/api/browser";

/** Records what was decided on a version. The API refuses to accept one that is less safe or that was never really measured. */
export function DecideVersion({ label }: { label: string }) {
  const router = useRouter();
  const [problem, setProblem] = useState("");
  const [saved, setSaved] = useState("");
  const [busy, setBusy] = useState(false);
  async function decide(form: FormData) {
    const decision = form.get("decision") as "accepted" | "rejected";
    setBusy(true);
    setProblem("");
    setSaved("");
    try {
      await call(
        api.PUT("/evaluation/versions/{label}/decision", {
          params: { path: { label } },
          body: { decision, reason: String(form.get("reason")) },
        }),
      );
      setSaved(`${label} is recorded as ${decision}.`);
      router.refresh();
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void decide(new FormData(event.currentTarget));
      }}
    >
      <div className="fields">
        <label>
          Decision
          <select name="decision" defaultValue="" required>
            <option value="" disabled>
              Choose
            </option>
            <option value="accepted">Accept</option>
            <option value="rejected">Reject</option>
          </select>
        </label>
        <label>
          Reason
          <input name="reason" maxLength={1000} required />
        </label>
      </div>
      <div className="row" style={{ marginTop: 12 }}>
        <button type="submit" disabled={busy}>
          Record the decision
        </button>
        {saved && <span role="status">{saved}</span>}
        {problem && (
          <span className="bad" role="alert">
            {problem}
          </span>
        )}
      </div>
    </form>
  );
}
