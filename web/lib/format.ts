/** Numbers and dates. A missing value is a dash and never a zero. Times are those of the viewer, see time-zone.ts. */
import { timeZone, UNKNOWN } from "./time-zone";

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

const DAY = { year: "numeric", month: "short", day: "numeric" } as const;
const CLOCK = { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZoneName: "short" } as const;
const written = (iso: string, zone: string, clock?: typeof CLOCK) => new Intl.DateTimeFormat("en-US", { ...DAY, ...clock, timeZone: zone }).format(new Date(iso));
/** A date without a time, such as an effective date. It is the same day everywhere, so no time zone may move it. */
export const day = (iso: string | null | undefined) => (iso ? written(iso, "UTC") : NONE);
/** The day of a moment, where the viewer is. UTC is named, because it is also what stands there while the zone is not known. */
export function localDay(iso: string | null | undefined): string {
  if (!iso) return NONE;
  const zone = timeZone();
  return `${written(iso, zone)}${zone === UNKNOWN ? " UTC" : ""}`;
}
/** Day, time and time zone, where the viewer is. The zone never stands alone on the next line. */
export const moment = (iso: string | null | undefined) => (iso ? written(iso, timeZone(), CLOCK).replace(/ (?=\S+$)/, "\u00a0") : NONE);
/** The hours of a chart, short: the day only where it changes. The time zone stands with each hour only if the clock was changed
 *  between them, because then one hour can come twice. It is said once in `zones` otherwise. */
export function localHours(all: string[]): { zones: string; name: (some: string[]) => string[] } {
  const zone = timeZone();
  const format = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", ...CLOCK, timeZone: zone });
  const read = (iso: string) => Object.fromEntries(format.formatToParts(new Date(iso)).map((part) => [part.type, part.value]));
  const zones = [...new Set(all.map((iso) => read(iso).timeZoneName))];
  return {
    zones: zones.join(" and "),
    name: (some) => {
      let before = "";
      return some.map((iso) => {
        const at = read(iso);
        const day = `${at.month} ${at.day}`;
        const text = `${day === before ? "" : `${day}, `}${at.hour}:${at.minute}${zones.length > 1 ? ` ${at.timeZoneName}` : ""}`;
        before = day;
        return text;
      });
    },
  };
}
export const plural = (n: number, one: string, many = `${one}s`) => `${count(n)} ${n === 1 ? one : many}`;
