import type { ReactNode } from "react";
import { STANDING } from "@/lib/standing";

/** There is nothing to show yet. Say why, and what would fill it. Never put example figures here. */
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="box quiet">
      <h3 role="heading" aria-level={2}>
        {title}
      </h3>
      {children && <p>{children}</p>}
    </div>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div role="status" aria-label={label}>
      {[92, 78, 85].map((width) => (
        <div key={width} className="wait" style={{ width: `${width}%` }} />
      ))}
    </div>
  );
}

/** Something failed. `standing` adds the emergency numbers: use it wherever an employee might be waiting for an answer. */
export function ErrorState(props: { title?: string; message: string; onRetry?: () => void; standing?: boolean }) {
  return (
    <div className="box" role="alert">
      <h3 role="heading" aria-level={2} className="bad">
        {props.title ?? "This did not work"}
      </h3>
      <p>{props.message}</p>
      {props.standing && <p>{STANDING}</p>}
      {props.onRetry && (
        <button type="button" onClick={props.onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}
