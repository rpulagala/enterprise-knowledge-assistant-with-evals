/** Numbers and dates, the same on the server and in every browser. A missing value is a dash and never a zero. */
const NONE = "-";
type Maybe = number | null | undefined;

/** 0.8496 is 84.9%, not 85.0%: rounding up would show a missed target as reached. The gate prints it the same way. */
export function share(value: Maybe): string {
  if (value == null) return NONE;
  const text = (Math.floor(value * 1000 + 1e-9) / 10).toFixed(1);
  return `${text.replace(/\.0$/, "")}%`;
}
/** For a measurement without a target, such as the search baseline: 53.57% is 53.6%, as the audit script and the documents say. */
export const nearestTenth = (value: number) => Math.round(value * 1000) / 1000;
/** Always two digits, as in the reasons of the gate, so that one figure reads the same everywhere and 3.04 is not "3.0". */
export const seconds = (value: Maybe) => (value == null ? NONE : `${value.toFixed(value < 0.1 ? 3 : 2)}s`);
export const count = (value: Maybe) => (value == null ? NONE : Math.round(value).toLocaleString("en-US"));
export function dollars(value: Maybe): string {
  if (value == null) return NONE;
  const digits = value !== 0 && Math.abs(value) < 1 ? 4 : 2;
  return value.toLocaleString("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: digits });
}

export type Unit = "count" | "seconds" | "share" | "dollars";
export const show = (value: Maybe, unit: Unit) => ({ count, seconds, share, dollars })[unit](value);
export const target = (value: number, unit: Unit, atLeast: boolean) => `at ${atLeast ? "least" : "most"} ${show(value, unit)}`;

const DATE = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" });
const TIME = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC", hourCycle: "h23" });
export const day = (iso: string | null | undefined) => (iso ? DATE.format(new Date(iso)) : NONE);
/** The day of a moment. The day depends on the time zone, so it is named. An effective date has none: day() is for those. */
export const dayUtc = (iso: string | null | undefined) => (iso ? `${day(iso)} UTC` : NONE);
export const moment = (iso: string | null | undefined) => (iso ? `${TIME.format(new Date(iso))} UTC` : NONE);
export const plural = (n: number, one: string, many = `${one}s`) => `${count(n)} ${n === 1 ? one : many}`;
