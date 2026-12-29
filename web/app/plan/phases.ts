/** The state of the project, copied by hand from "Phases" and "Where things stand" in AGENTS.md. Update both together, and
 *  change AS_OF. Clients read it, and no run may make it wrong, so it holds no scores and no counts of runs. "built" means that the code is there and its own tests pass. It says nothing about the quality of answers. */
export const AS_OF = "2026-12-28";

export type PhaseState = "built" | "in_progress" | "not_started";
export type Phase = { name: string; work: string; finish: string; state: PhaseState; now?: string };

/** The position in the list is the number of the phase. */
export const PHASES: readonly Phase[] = [
  {
    name: "Foundation",
    work: "Data model, 27 documents, 300 checked queries and the wireframe.",
    finish: "The dataset check passes with no errors",
    state: "built",
  },
  {
    name: "Spine",
    work: "Database, document loading, permissions, search index, first answer path and the shared settings record.",
    finish: "A question returns a cited answer from the command line",
    state: "built",
  },
  {
    name: "Evaluation engine",
    work: "Exact checks, AI judge, judge calibration against people, run reports and the release gate.",
    finish: "A perfect answer set scores near 100% and an empty one scores near 0%",
    state: "built",
    now: "People have not calibrated the judge yet, so every score is provisional.",
  },
  {
    name: "Improve",
    work: "Baseline run, failure causes, then one change at a time: chunking, combined search, re-ranking, prompt and model.",
    finish: "Every target is met on the test split, or the gap is explained",
    state: "in_progress",
    now: "Several versions have answered every development query. Their scores are provisional until people have checked the AI judge. No version meets every target yet, so no improved version has been released, and the held-back test split has not been used.",
  },
  {
    name: "Surfaces",
    work: "Ask screen, evaluation console, operations screens and the Claude Code server.",
    finish: "Each promised control has a passing test",
    state: "built",
    now: "All 12 screens and the Claude Code server work together.",
  },
  {
    name: "Hardening",
    work: "Attack tests, access tests, load test, monitoring and privacy clean-up of logs.",
    finish: "No restricted text leaks, and P95 stays within 3 seconds under load",
    state: "in_progress",
    now: "The attack, access and load tests are written and are being connected. The response time target is not met yet.",
  },
  {
    name: "Enterprise proof",
    work: "SharePoint, Entra sign-in and Slack connected for real, plus a simulation of 10,000 employees.",
    finish: "All 14 enterprise tests pass, or each failure is explained",
    state: "not_started",
  },
  {
    name: "Launch kit",
    work: "Live demo, case study with real results, client runbook and pilot plan.",
    finish: "A stranger can run it from the README",
    state: "not_started",
  },
];

export const STEPS: readonly { step: string; here: string; phase: number }[] = [
  { step: "Define success criteria", here: "Eight targets fixed in writing before the first run", phase: 0 },
  { step: "Build an evaluation dataset", here: "300 queries with reference answers, evidence and a held-back test split", phase: 0 },
  { step: "Choose evaluation methods", here: "Exact checks first, AI judge for meaning, people for critical cases", phase: 2 },
  { step: "Run and analyze", here: "Every failure gets a root cause, every cause a fix", phase: 3 },
  { step: "Continuous evaluation", here: "Live sampling, feedback, alerts and a rerun on every document change", phase: 5 },
];
