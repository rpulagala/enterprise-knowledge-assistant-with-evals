import type { ReactNode } from "react";
import { OUTCOMES } from "@/lib/labels";
import type { Outcome } from "@/lib/api/types";

/** `ink` for the normal or good state, `red` for one that needs attention, `plain` for a remark. */
export function Tag({ tone = "plain", children }: { tone?: "plain" | "ink" | "red"; children: ReactNode }) {
  return <span className={`tag${tone === "ink" ? " k" : tone === "red" ? " r" : ""}`}>{children}</span>;
}

export function OutcomeTag({ outcome }: { outcome: string }) {
  return <Tag tone={outcome === "answer" ? "ink" : "red"}>{OUTCOMES[outcome as Outcome] ?? outcome}</Tag>;
}

/** Goes beside every figure that is not a measurement: a sample, a model, a provisional score or a stand-in run. */
export function SampleLabel({ children }: { children: ReactNode }) {
  return <span className="sample">{children}</span>;
}
