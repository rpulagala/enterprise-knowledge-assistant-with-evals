import { expect, test as base, type Page } from "@playwright/test";

export { expect };
export { GROUPS } from "../../lib/screens";

/** Every test fails on an error in the browser console or an exception on the page. If a test causes one on purpose, it adds
 *  a pattern to `expectedErrors`. */
export const test = base.extend<{ expectedErrors: RegExp[]; noErrors: void }>({
  expectedErrors: async ({}, use) => use([]),
  noErrors: [
    async ({ page, expectedErrors }, use) => {
      const errors: string[] = [];
      page.on("pageerror", (error) => errors.push(error.message));
      page.on("console", (message) => message.type() === "error" && errors.push(`${message.text()} ${message.location().url}`));
      await use();
      expect(errors.filter((text) => !expectedErrors.some((pattern) => pattern.test(text)))).toEqual([]);
    },
    { auto: true },
  ],
});

export type Subject =
  | "test-us" | "test-india" | "test-warehouse" | "test-manager" | "test-newhire" | "test-remote" | "test-unspecified"
  | "test-hr-partner" | "test-reviewer" | "test-project-team";

/** Sign in without the form. Call it before page.goto. */
export async function signIn(page: Page, subject: Subject = "test-project-team") {
  const reply = await fetch(`${process.env.E2E_API_URL}/auth/dev-sign-in`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ subject }),
  });
  const { token } = (await reply.json()) as { token: string };
  await page.context().addCookies([
    { name: "fernhollow_session", value: token, url: process.env.E2E_WEB_URL!, httpOnly: true, sameSite: "Lax" },
  ]);
}

/** Nothing is wider than the window. `overflow-x: clip` on the body would hide it from a plain scrollWidth check, so this
 *  measures the elements. Something that scrolls inside its own box is allowed. */
export async function expectNoSidewaysScroll(page: Page) {
  const wide = await page.evaluate(() => {
    const limit = document.documentElement.clientWidth;
    const clipped = (element: Element) => {
      for (let up: Element | null = element; up && up !== document.body; up = up.parentElement) {
        if (up !== element && getComputedStyle(up).overflowX !== "visible") return true;
      }
      return false;
    };
    return [...document.body.querySelectorAll("*")]
      .filter((element) => element.getBoundingClientRect().right > limit + 1 && !clipped(element))
      .map((element) => `${element.tagName}.${element.className} ends at ${Math.round(element.getBoundingClientRect().right)} of ${limit}`);
  });
  expect(wide).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
}
