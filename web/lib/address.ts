import { GROUPS } from "@/lib/screens";

/** A link to the same screen with other parameters. Filters, pages and choices live in the address, so a view can be shared,
 *  reloaded and reached with the back button. An empty value removes its parameter. */
export type Changes = Record<string, string | number | null | undefined>;

export function address(path: string, params: Record<string, string> | URLSearchParams, changes: Changes = {}): string {
  const next = new URLSearchParams(params);
  for (const [name, value] of Object.entries(changes)) {
    if (value == null || value === "") next.delete(name);
    else next.set(name, String(value));
  }
  return next.size ? `${path}?${next}` : path;
}

/** The address with its query, if it is one of the screens of this app, and otherwise null. Browsers read "//example.com" and
 *  "/\\example.com" as another site, and drop tabs and line ends from an address before they read it. */
export function insideApp(wanted: unknown): string | null {
  if (typeof wanted !== "string" || wanted.length > 4_000 || !/^\/(?!\/)[^\\\u0000-\u001f\u007f]*$/.test(wanted)) return null;
  const here = "http://this-app.invalid";
  const url = URL.parse(wanted, here);
  if (url?.origin !== here) return null;
  const screens: string[] = GROUPS.flatMap((group) => group.screens.map(([path]) => path));
  const known = screens.some((path) => url.pathname === path || url.pathname.startsWith(`${path}/`));
  return known ? `${url.pathname}${url.search}${url.hash}` : null;
}
