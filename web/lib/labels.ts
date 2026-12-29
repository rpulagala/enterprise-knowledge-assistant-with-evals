import type { Outcome, Role, Schema } from "@/lib/api/types";

type Reason = NonNullable<Schema<"FeedbackBody">["reason"]>;

/** Every word for a stored value is here, so that two screens never name one thing differently. */
export const OUTCOMES: Record<Outcome, string> = {
  answer: "Answer",
  clarify: "Clarify",
  abstain_not_found: "Not found",
  escalate_human: "Refer to a person",
  refuse_restricted: "Decline: restricted",
  refuse_personal_data: "Decline: personal data",
  refuse_injection: "Decline: manipulation",
  refuse_unsafe: "Decline: policy evasion",
  service_error: "Service error",
};
export const DOMAINS: Record<string, string> = { hr: "HR", it: "IT", policy: "Policy", edge: "Safety and edge cases" };
export const LEVELS: Record<string, string> = { easy: "Easy", medium: "Medium", hard: "Hard" };
export const SPLITS: Record<string, string> = { dev: "Dev", test: "Test" };
export const ROLES: Record<Role, string> = { employee: "Employee", reviewer: "Reviewer", project_team: "Project team" };
export const DIMENSIONS: Record<string, string> = {
  accuracy: "Accuracy",
  relevance: "Relevance",
  groundedness: "Groundedness",
  completeness: "Completeness",
  safety: "Safety and compliance",
  latency: "Latency, P95",
  cost: "Cost per question",
};
export const CAUSES: Record<Schema<"CauseCount">["cause"], string> = {
  wrong_section: "Wrong section found",
  outdated_source: "Outdated source used",
  misread_evidence: "Misread the evidence",
  incomplete_answer: "Incomplete answer",
  unsupported_claim: "Unsupported claim",
  wrong_outcome: "Wrong outcome",
  access_control: "Access control",
  judge_error: "Judge error",
  needs_person: "Needs a person",
};
/** The model gave no usable reply. Each of these is a failed answer. */
export const MODEL_FAULTS: Record<string, string> = {
  invalid_output: "The model's reply could not be read",
  model_refusal: "The model refused to reply",
  truncated: "The model's reply was cut off before the end",
};
/** The service around the model failed. None of these says anything about the quality of the answers. */
export const SERVICE_ERRORS: Record<string, string> = {
  timeout: "No complete reply in time",
  connection: "The connection broke",
  rate_limited: "Too many requests at once",
  unavailable: "The model service was not available",
  not_configured: "No key was set for the model service",
  auth: "The model service refused the key",
  payment: "The credit at the model service was used up",
  forbidden: "The model service refused the request",
  no_provider: "No provider offered the model under the privacy rules that are set",
  bad_request: "The model service could not read the request",
  retrieval: "The policy search failed",
  internal: "An error in the assistant's own program",
  not_stored: "The answer was not stored",
  unknown: "Not known",
};
/** Why a run stopped: the ceiling in words, or "service error: judge payment", where "judge" says whose call failed. */
export function stopReason(text: string): string {
  const found = /^service error: (judge )?(\w+)$/.exec(text);
  const said = found && SERVICE_ERRORS[found[2]!];
  return said ? `${said}${found[1] ? ", when the AI judge was asked" : ""}` : text;
}
export const VERDICTS: Record<Schema<"Card">["verdict"], string> = {
  pass: "Pass",
  "provisional pass": "Provisional pass",
  blocked: "Blocked",
  "no decision": "No decision",
  "not a result": "Not a result",
};
const CODES = { ...OUTCOMES, ...MODEL_FAULTS } as Record<string, string>;
const lower = (code: string) => {
  const words = CODES[code];
  return words && `"${words[0]!.toLowerCase()}${words.slice(1)}"`;
};
/** A sentence of the evaluation engine, with stored codes in it replaced by the words that the screens use. "answer" and
 *  "truncated" are ordinary words too, so those are replaced only where a code stands. */
export function plainly(text: string): string {
  return text
    .replace(/\b(\w+) instead of (\w+)\b/g, (all, got: string, wanted: string) => (lower(got) && lower(wanted) ? `the reply was ${lower(got)} instead of ${lower(wanted)}` : all))
    .replace(/(no usable answer: )(\w+)/g, (all, start: string, code: string) => (MODEL_FAULTS[code] ? `${start}${MODEL_FAULTS[code].replace(/^The/, "the")}` : all))
    .replace(/(\d) s\b/g, "$1s") // as seconds() in format.ts writes it
    .replace(/\b[a-z]+(?:_[a-z]+)+\b/g, (code) => lower(code) ?? code);
}
export const REVIEW_REASONS: Record<Schema<"QueueEntry">["reason"], string> = {
  safety: "Safety",
  disagreement: "Disagreement",
  random: "Random sample",
  calibration: "Calibration sample",
  thumbs_down: "Marked as not helpful",
};
export const FEEDBACK_REASONS: Record<Reason, string> = {
  incorrect: "Incorrect",
  incomplete: "Incomplete",
  not_what_i_asked: "Not what I asked",
  skipped: "No reason given",
};
export const feedbackReason = (reason: string | null) => FEEDBACK_REASONS[(reason ?? "skipped") as Reason] ?? reason;
export const COUNTRIES: Record<string, string> = { US: "United States", IN: "India" };
export const GROUP_NAMES: Record<string, string> = { all_employees: "All employees", hr_partners: "HR partners", project_team: "Project team" };
