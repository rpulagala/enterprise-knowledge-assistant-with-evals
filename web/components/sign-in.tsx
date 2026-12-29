"use client";
import { usePathname, useSearchParams } from "next/navigation";
import { useActionState } from "react";
import { signIn } from "@/lib/session-actions";

/** The test people of engine/corpus.py. None of them is real. */
const PEOPLE = [
  ["test-project-team", "Project team, sees every screen"],
  ["test-reviewer", "Reviewer, scores answers"],
  ["test-us", "Employee, United States"],
  ["test-india", "Employee, India"],
  ["test-warehouse", "Employee, warehouse"],
  ["test-manager", "Employee, manager"],
  ["test-newhire", "Employee, new"],
  ["test-remote", "Employee, remote"],
  ["test-unspecified", "Employee, country not known"],
  ["test-hr-partner", "Employee, HR partner"],
] as const;

/** Stands in place of any screen, at the address of that screen, and leads back to it with its filters and choices. */
export function SignIn() {
  const [path, query] = [usePathname(), useSearchParams().toString()];
  const [problem, action, busy] = useActionState(signIn, null);
  return (
    <form
      action={action}
      onSubmit={(event) => {
        // Letter for letter, and with the part after #, which never reaches the server. Without JavaScript only that is lost.
        const next = event.currentTarget.elements.namedItem("next");
        if (next instanceof HTMLInputElement) next.value = `${path}${window.location.search}${window.location.hash}`;
      }}
      style={{ maxWidth: 420 }}>
      <input type="hidden" name="next" defaultValue={`${path}${query && `?${query}`}`} />
      <label>
        Act as
        <select name="subject" defaultValue="test-project-team">
          {PEOPLE.map(([subject, description]) => (
            <option key={subject} value={subject}>
              {description}
            </option>
          ))}
        </select>
      </label>
      {problem && (
        <p className="bad" role="alert">
          {problem}
        </p>
      )}
      <button type="submit" className="go" disabled={busy} style={{ marginTop: 14 }}>
        Sign in
      </button>
    </form>
  );
}
