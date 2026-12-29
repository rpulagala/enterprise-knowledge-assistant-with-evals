import type { Role } from "@/lib/api/types";

const EVERYONE: readonly Role[] = ["employee", "reviewer", "project_team"];
const STAFF: readonly Role[] = ["reviewer", "project_team"];

/** The 12 screens in the order of the approved wireframe. The API checks the same roles for the data. */
export const GROUPS = [
  { name: "Project", roles: EVERYONE, screens: [["/overview", "Overview"], ["/plan", "Plan and steps"]] },
  { name: "Employee", roles: EVERYONE, screens: [["/ask", "Ask"], ["/claude-code", "Claude Code"]] },
  {
    name: "Evaluation",
    roles: STAFF,
    screens: [
      ["/console/queries", "Test queries"],
      ["/console/scorecard", "Scorecard"],
      ["/console/failures", "Failures"],
      ["/console/experiments", "Experiments"],
      ["/console/review", "Human review"],
    ],
  },
  {
    name: "Operations",
    roles: STAFF,
    screens: [
      ["/operations/documents", "Documents"],
      ["/operations/monitoring", "Monitoring"],
      ["/operations/impact", "Business impact"],
    ],
  },
] as const;

export type ScreenPath = (typeof GROUPS)[number]["screens"][number][0];

export function groupOf(path: ScreenPath) {
  return GROUPS.find((group) => group.screens.some(([href]) => href === path))!;
}
