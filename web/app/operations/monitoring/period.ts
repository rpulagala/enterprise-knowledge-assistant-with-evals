import type { Schema } from "@/lib/api/types";

/** Everything on the monitoring screen, read at one moment. */
export type Loaded = {
  use: Schema<"Monitoring">;
  alerts: Schema<"Alert">[];
  gaps: Schema<"Gaps">;
  review: Schema<"LiveQueue">;
  at: string;
};

export const PERIODS = [
  [1, "Last 24 hours"],
  [7, "Last 7 days"],
  [30, "Last 30 days"],
  [90, "Last 90 days"],
] as const;

export function periodFrom(value: unknown): number {
  return PERIODS.find(([days]) => String(days) === value)?.[0] ?? 7;
}
