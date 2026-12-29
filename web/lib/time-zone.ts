/** The time zone of the person who looks at the screen.
 *
 *  Only the browser knows it, so it leaves a cookie with the name of the zone, and nothing else is in there. Server components
 *  read the cookie. A client component is first rendered on the server, where no cookie can be read, and the browser has to
 *  begin with the same text. So its times are in UTC, with that name beside them, until the page is alive. */
import { cache } from "react";

export const ZONE_COOKIE = "fernhollow_time_zone";
export const UNKNOWN = "UTC";

const request = cache(() => ({ zone: UNKNOWN })); // one for each request in server components, a new one each time elsewhere
let browser: string | null = null;
let shownInUtc = false;

/** Call it only while something is rendered. */
export function timeZone(): string {
  if (typeof window === "undefined") return request().zone;
  if (!browser) shownInUtc = true;
  return browser ?? UNKNOWN;
}

/** In server components, before the first time is shown. The cookie comes from outside, so an unknown name counts as none. */
export function setZoneOfRequest(value: string | undefined): void {
  try {
    if (value) request().zone = new Intl.DateTimeFormat("en-US", { timeZone: decodeURIComponent(value) }).resolvedOptions().timeZone;
  } catch {
    // It stays UTC.
  }
}

/** In the browser, once the page is alive. Returns whether something on the page still shows another zone. */
export function settleZone(): boolean {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const cookie = `${ZONE_COOKIE}=${encodeURIComponent(zone)}`;
  const known = document.cookie.split("; ").includes(cookie);
  if (!known) document.cookie = `${cookie}; path=/; samesite=lax`;
  const stale = !known || (shownInUtc && zone !== UNKNOWN);
  browser = zone;
  shownInUtc = false;
  return stale;
}
