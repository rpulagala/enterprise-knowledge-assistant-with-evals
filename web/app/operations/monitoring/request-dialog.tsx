"use client";
import { useState } from "react";
import { Dialog } from "@/components/dialog";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import styles from "./monitoring.module.css";

type Gap = Schema<"Gap">;

/** Two steps: choose the owner and the name of the topic, then edit the text. Nothing is delivered from here, and it says so. */
export function RequestDialog(props: { gap: Gap | null; owners: string[]; onClose: () => void; onChange: (gap: Gap) => void }) {
  return (
    <Dialog open={!!props.gap} onClose={props.onClose} title="Request to the document owner">
      {props.gap && <Request {...props} gap={props.gap} />}
    </Dialog>
  );
}

function Request({ gap, owners, onClose, onChange }: { gap: Gap; owners: string[]; onClose: () => void; onChange: (gap: Gap) => void }) {
  const [step, setStep] = useState<"address" | "text">(gap.drafted_request ? "text" : "address");
  const [text, setText] = useState(gap.drafted_request ?? "");
  const [problem, setProblem] = useState("");
  const [remark, setRemark] = useState("");
  const [busy, setBusy] = useState(false);

  async function act(work: () => Promise<void>) {
    setBusy(true);
    setProblem("");
    setRemark("");
    try {
      await work();
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }
  const draft = (body: Schema<"DraftBody">) =>
    call(api.POST("/operations/gaps/{id}/draft", { params: { path: { id: gap.id } }, body })).then((changed) => {
      onChange(changed);
      return changed;
    });

  const write = (form: FormData) =>
    act(async () => {
      const changed = await draft({ owner: String(form.get("owner")), topic: String(form.get("topic")) });
      setText(changed.drafted_request ?? "");
      setStep("text");
    });
  const save = () =>
    act(async () => {
      await draft({ text });
      setRemark("Saved.");
    });
  const copy = () =>
    act(async () => {
      try {
        await navigator.clipboard.writeText(text);
        setRemark("Copied.");
      } catch {
        setProblem("The browser did not allow copying. Select the text and copy it yourself.");
      }
    });
  const sent = () =>
    act(async () => {
      if (text !== gap.drafted_request) await draft({ text });
      onChange(await call(api.POST("/operations/gaps/{id}/{step}", { params: { path: { id: gap.id, step: "sent" } } })));
      onClose();
    });

  const failure = problem && (
    <p className="bad" role="alert">
      {problem}
    </p>
  );
  if (step === "address") {
    return (
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void write(new FormData(event.currentTarget));
        }}
      >
        <p>This writes a request that you can edit. Nothing is sent automatically.</p>
        <label>
          Owner
          <select name="owner" defaultValue={gap.owner ?? ""} required>
            {!gap.owner && <option value="">Choose who should get it</option>}
            {[...new Set([...(gap.owner ? [gap.owner] : []), ...owners])].map((owner) => (
              <option key={owner}>{owner}</option>
            ))}
          </select>
        </label>
        <p className="s">The suggestion is the owner of the nearest document. Check that it is the right team.</p>
        <label>
          Topic
          <input name="topic" defaultValue={gap.topic} maxLength={200} required />
        </label>
        {failure}
        <div className="row" style={{ marginTop: 16 }}>
          <button type="submit" className="go" disabled={busy}>
            {busy ? "Writing" : "Write the request"}
          </button>
        </div>
      </form>
    );
  }
  return (
    <>
      <p>
        <strong>Nothing is sent from here.</strong> Copy the text, send it to {gap.owner} yourself, and then record that you did.
      </p>
      <label>
        Request
        <textarea className={styles.request} value={text} maxLength={4000} onChange={(event) => setText(event.target.value)} />
      </label>
      {failure}
      <div className="row" style={{ marginTop: 16 }}>
        <button type="button" className="go" onClick={copy} disabled={busy}>
          Copy text
        </button>
        <button type="button" onClick={save} disabled={busy || !text.trim() || text === gap.drafted_request}>
          Save changes
        </button>
        <button type="button" onClick={sent} disabled={busy || !text.trim()}>
          I have sent it
        </button>
        <span role="status">{remark}</span>
      </div>
      <p>
        <button type="button" className="link" onClick={() => setStep("address")} disabled={busy}>
          Change the owner or topic
        </button>{" "}
        <small>This writes the text again.</small>
      </p>
    </>
  );
}
