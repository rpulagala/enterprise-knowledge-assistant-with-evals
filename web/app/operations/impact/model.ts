/** The formula and the starting values of the approved wireframe. Every input is an assumption. */
type Input = { key: string; label: string; start: number; most: number };

export const INPUTS = [
  { key: "employees", label: "Employees", start: 640, most: 10_000_000 },
  { key: "questions", label: "Questions per person per month", start: 1.5, most: 1_000 },
  { key: "adoption", label: "Adoption, %", start: 70, most: 100 },
  { key: "resolved", label: "Resolved without a person, %", start: 60, most: 100 },
  { key: "before", label: "Minutes per question today", start: 12, most: 10_000 },
  { key: "after", label: "Minutes with the assistant", start: 2, most: 10_000 },
  { key: "hourly", label: "Loaded cost per hour, $", start: 45, most: 10_000 },
  { key: "cents", label: "Model cost per question, cents", start: 0.9, most: 100_000 },
  { key: "hosting", label: "Hosting per month, $", start: 50, most: 1_000_000_000 },
] as const satisfies readonly Input[];

export type Key = (typeof INPUTS)[number]["key"];
/** What stands in the fields, as typed. */
export type Typed = Record<Key, string>;

export const START = Object.fromEntries(INPUTS.map(({ key, start }) => [key, String(start)])) as Typed;

/** The number that is used for what was typed, and a remark whenever the two differ. */
export function read(input: (typeof INPUTS)[number], typed: string): { value: number; remark: string } {
  const value = typed.trim() === "" ? NaN : Number(typed);
  if (Number.isNaN(value)) return { value: 0, remark: "Empty, so it counts as 0." };
  if (value < 0) return { value: 0, remark: "It cannot be negative, so it counts as 0." };
  if (value > input.most) return { value: input.most, remark: `The most is ${input.most.toLocaleString("en-US")}, so it counts as that.` };
  return { value, remark: "" };
}

export function calculate(typed: Typed) {
  const v = Object.fromEntries(INPUTS.map((input) => [input.key, read(input, typed[input.key]).value])) as Record<Key, number>;
  const asked = (v.employees * v.questions * v.adoption) / 100;
  const resolved = (asked * v.resolved) / 100;
  const hours = (resolved * Math.max(0, v.before - v.after)) / 60;
  const value = hours * v.hourly;
  const cost = (asked * v.cents) / 100 + v.hosting;
  return { asked, resolved, hours, value, cost, net: value - cost };
}

const COMPACT = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

/** Whole numbers. From a billion on they are shortened, so that a very large input does not break the page. */
export function whole(value: number): string {
  const rounded = Math.round(value) || 0; // -0 becomes 0
  return Math.abs(rounded) >= 1e9 ? COMPACT.format(rounded) : rounded.toLocaleString("en-US");
}
export function wholeDollars(value: number): string {
  const text = whole(Math.abs(value));
  return value < 0 && text !== "0" ? `-$${text}` : `$${text}`;
}
