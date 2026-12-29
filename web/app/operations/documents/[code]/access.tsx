"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, call, messageOf } from "@/lib/api/browser";
import { groupName, readers } from "../document-tags";
import styles from "./document.module.css";

/** Search reads the grants inside its query, so a change applies to the next question. */
export function Access({ code, groups, all, mayChange }: { code: string; groups: string[]; all: string[]; mayChange: boolean }) {
  const router = useRouter();
  const [chosen, setChosen] = useState(groups);
  const [saved, setSaved] = useState(groups);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [remark, setRemark] = useState("");
  const changed = all.some((group) => chosen.includes(group) !== saved.includes(group));

  if (!mayChange) return <p>{readers(groups).replace(/ only$/, "")}</p>;
  async function save() {
    setBusy(true);
    setProblem("");
    setRemark("");
    try {
      const now = await call(api.PUT("/operations/documents/{code}/access", { params: { path: { code } }, body: { groups: chosen } }));
      setChosen(now.groups);
      setSaved(now.groups);
      setRemark("Saved. The next question already follows it.");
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
        void save();
      }}
    >
      <fieldset className={styles.groups} disabled={busy}>
        <legend>Groups that may read it, in search and in answers</legend>
        {all.map((group) => (
          <label key={group}>
            <input
              type="checkbox"
              checked={chosen.includes(group)}
              onChange={(event) => {
                setRemark("");
                setChosen(event.target.checked ? [...chosen, group] : chosen.filter((other) => other !== group));
              }}
            />
            {groupName(group)}
          </label>
        ))}
      </fieldset>
      {!chosen.length && <p className="bad">With no group, nobody could read it, so this cannot be saved.</p>}
      {saved.some((group) => !chosen.includes(group)) && (
        <p>
          If this takes the document away from your own groups, only a colleague on the project team who may still read it can give it back. Without
          one, the change is refused.
        </p>
      )}
      {problem && (
        <p className="bad" role="alert">
          {problem}
        </p>
      )}
      <div className="row" style={{ marginTop: 12 }}>
        <button type="submit" disabled={busy || !changed}>
          {busy ? "Saving" : "Save access"}
        </button>
        <span role="status">{remark}</span>
      </div>
    </form>
  );
}
