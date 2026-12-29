import { spawnSync } from "node:child_process";
import path from "node:path";
import type { Page } from "@playwright/test";
import { expect, expectNoSidewaysScroll, GROUPS, signIn, test } from "./support/test";

const SCREENS = GROUPS.flatMap((group) => group.screens.map(([href, name]) => ({ href, name, group: group.name })));

test("navigation reaches all 12 screens", { tag: "@looks" }, async ({ page }) => {
  expect(SCREENS).toHaveLength(12);
  await signIn(page);
  // A real redirect. One that a page makes while it is streamed shows up now and then as an error in the browser.
  const start = await page.request.get("/", { maxRedirects: 0 });
  expect([start.status(), start.headers().location]).toEqual([307, "/overview"]);
  await page.goto("/");
  await expect(page).toHaveURL("/overview");
  const menu = page.getByRole("navigation", { name: "Screens" });
  await expect(menu.getByRole("list")).toHaveCount(4);
  await expect(menu.getByRole("link")).toHaveText(SCREENS.map((screen) => screen.name));
  for (const { href, name, group } of SCREENS) {
    await menu.getByRole("list", { name: group }).getByRole("link", { name, exact: true }).click();
    await expect(page).toHaveURL(href);
    await expect(menu.locator("[aria-current]")).toHaveText([name]);
    await expect(menu.locator("[aria-current]")).toBeInViewport({ ratio: 0.99 });
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    await expect(page).toHaveTitle(`${name} - Fernhollow Knowledge Assistant`);
  }
});

test("no screen scrolls sideways on a phone in light or dark", { tag: "@looks" }, async ({ page }) => {
  await signIn(page);
  for (const { href, name } of SCREENS) {
    await page.goto(href);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByRole("status", { name: "Loading" })).toHaveCount(0);
    await test.step(name, () => expectNoSidewaysScroll(page));
  }
});

test("a role sees only its screens, and an address does not open another", async ({ page }) => {
  await signIn(page, "test-us");
  await page.goto("/ask");
  await expect(page.getByRole("navigation", { name: "Screens" }).getByRole("link")).toHaveText(["Overview", "Plan and steps", "Ask", "Claude Code"]);
  for (const { href, group } of SCREENS.filter((screen) => ["Evaluation", "Operations"].includes(screen.group))) {
    await page.goto(href);
    await expect(page.getByRole("heading", { level: 1 }), `${group} ${href}`).toHaveText("This screen is not open to you");
  }
  await signIn(page, "test-reviewer");
  await page.goto("/console/review");
  await expect(page.getByRole("navigation", { name: "Screens" }).getByRole("link")).toHaveCount(12);
});

test("the development sign-in is marked, and its token stays out of the page", async ({ page }) => {
  await page.goto("/console/queries");
  await expect(page.getByText("Development sign-in. Not for real use.")).toBeVisible();
  await expect(page.getByRole("note", { name: "Sample data" })).toContainText("Sample data, not results."); // before anybody is signed in
  await page.getByLabel("Act as").selectOption({ label: "Reviewer, scores answers" });
  await page.getByRole("button", { name: "Sign in" }).click();
  const bar = page.getByRole("note", { name: "Development" });
  await expect(bar).toContainText("test-reviewer, reviewer");
  await expect(bar).toContainText("no model");
  await expect(page).toHaveURL("/console/queries");
  const cookie = (await page.context().cookies()).find((found) => found.name === "fernhollow_session");
  expect(cookie).toMatchObject({ httpOnly: true, sameSite: "Lax" });
  expect(await page.evaluate(() => document.cookie)).toMatch(/^fernhollow_time_zone=[^;]+$/); // and nothing else
  expect(await page.content()).not.toContain(cookie!.value);
  await bar.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Sign in");
  expect((await page.context().cookies()).map((found) => found.name)).toEqual(["fernhollow_time_zone"]);
});

test("signing in leads back to the exact address, and never out of the app", async ({ page }) => {
  const enter = async (next?: string) => {
    if (next != null) await page.locator('input[name="next"]').evaluate((input, value) => {
      // What a page that somebody else made could send. The form fills the field itself, so it is changed on its way out.
      input.closest("form")!.addEventListener("formdata", (event) => event.formData.set("next", value));
    }, next);
    await page.getByLabel("Act as").selectOption({ label: "Reviewer, scores answers" });
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("note", { name: "Development" })).toContainText("test-reviewer");
    const address = new URL(page.url());
    await page.context().clearCookies();
    return address;
  };
  for (const link of ["/console/queries?domain=hr&search=paid%20leave%20%26%20PTO", "/console/scorecard?run=1#groups", "/operations/documents/hr-04"]) {
    await page.goto("about:blank"); // or a change after # would load nothing
    await page.goto(link);
    const { origin, pathname, search, hash } = await enter();
    expect([origin, `${pathname}${search}${hash}`]).toEqual([process.env.E2E_WEB_URL, link]);
  }
  for (const bad of ["//example.com", "https://example.com/ask", "/\\example.com", "/\t/example.com", "javascript:alert(1)", "/api/me", "/ask/../../x", ""]) {
    await page.goto("/ask");
    const { origin, pathname } = await enter(bad);
    expect([origin, pathname], bad).toEqual([process.env.E2E_WEB_URL, "/overview"]);
  }
});

test("a write needs the app's own header and origin", async ({ page, request }) => {
  await signIn(page);
  await page.goto("/overview");
  const origin = new URL(page.url()).origin;
  const cookie = (await page.context().cookies()).map(({ name, value }) => `${name}=${value}`).join("; ");
  const send = (headers: Record<string, string>) =>
    request.post("/api/operations/gaps/999999/sent", { headers: { cookie, ...headers } }).then((reply) => reply.status());
  expect(await send({ origin: "https://example.com", "x-requested-with": "fernhollow" })).toBe(403);
  expect(await send({ origin })).toBe(403);
  expect(await send({ "x-requested-with": "fernhollow" })).toBe(403);
  expect(await send({ origin, "x-requested-with": "fernhollow" })).toBe(404); // it got through, and there is no such topic
  expect((await request.get("/api/auth/dev-sign-in")).status()).toBe(404);
  expect((await request.get("/api/evaluation/runs")).status()).toBe(401);
});

test("the emergency text comes without a sign-in", async ({ request }) => {
  const reply = await request.post("/api/safety-notice", { data: { question: "Someone collapsed in the warehouse" } });
  expect(await reply.json()).toMatchObject({ urgent: "emergency", notice: expect.stringContaining("911") });
});

test("the keyboard reaches the content first and shows where it is", async ({ page }) => {
  await signIn(page);
  await page.goto("/overview");
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await expect(skip).toBeFocused();
  await expect(skip).toBeInViewport();
  await page.keyboard.press("Tab");
  const first = page.getByRole("link", { name: "Overview" });
  await expect(first).toBeFocused();
  expect(await first.evaluate((element) => getComputedStyle(element).outlineStyle)).toBe("solid");
});

test("made-up data says so on every screen, however far one scrolls", async ({ page }) => {
  await signIn(page);
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    for (const { href } of SCREENS) {
      await page.goto(href);
      await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
      await expect(page.getByRole("note", { name: "Sample data" }).getByText("Sample data, not results."), href).toBeInViewport({ ratio: 1 });
    }
  }
});

test("a demo is reset only under its own name", async () => {
  const reset = (address: string) =>
    spawnSync(process.execPath, [path.resolve(import.meta.dirname, "../scripts/demo-reset.mjs")], { env: { ...process.env, DATABASE_URL: address }, encoding: "utf8" });
  for (const address of [
    "postgresql://someone:not-shown@127.0.0.1:1/knowledge",
    "postgresql://someone:not-shown@127.0.0.1:1/knowledge_demo_2",
    "postgresql://someone:not-shown@127.0.0.1:1/knowledge_demo?dbname=knowledge",
    "postgresql://someone:not-shown@db.example.com:1/knowledge_demo",
  ]) {
    const { status, stdout, stderr } = reset(address);
    expect(status, address).toBe(1);
    expect(stderr).toContain("Nothing was changed.");
    expect(stdout + stderr).not.toMatch(/Traceback|not-shown/);
  }
});

test.describe("times are those of the viewer", () => {
  /** What the browser itself makes of a time, to compare the screen with. */
  const here = (page: Page, iso: string, clock: boolean) =>
    page.evaluate(
      ([iso, clock]) =>
        new Date(iso).toLocaleString("en-US", {
          year: "numeric", month: "short", day: "numeric",
          ...(clock && { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZoneName: "short" }),
        }),
      [iso, clock] as const,
    );
  for (const [timezoneId, name] of [["America/Los_Angeles", /P[SD]T/], ["Asia/Kolkata", /GMT\+5:30/], ["UTC", /UTC/]] as const) {
    test.describe(timezoneId, () => {
      test.use({ timezoneId });
      test(`in ${timezoneId}`, async ({ page }) => {
        await signIn(page);
        await page.goto("/console/scorecard");
        const session = (await page.context().cookies()).find((found) => found.name === "fernhollow_session")!.value;
        const runs = (await (await fetch(`${process.env.E2E_API_URL}/evaluation/runs`, { headers: { Authorization: `Bearer ${session}` } })).json()) as { id: number; started_at: string }[];
        const run = runs[0]!;
        const option = page.locator("option").filter({ hasText: `Run ${run.id}:` });
        await expect(option).toContainText(`${await here(page, run.started_at, false)}${timezoneId === "UTC" ? " UTC" : ""},`);
        await page.goto(`/console/scorecard?run=${run.id}`);
        const started = await here(page, run.started_at, true);
        expect(started).toMatch(name);
        await expect(page.getByLabel("What produced this run")).toContainText(started);
        // Made in the browser, on a full load and after a step inside the app. An error in the console fails the test.
        await page.goto("/operations/monitoring");
        const read = page.getByRole("status").filter({ hasText: "Read on" });
        await expect(read).toHaveText(name);
        await page.goto("/operations/documents/hr-04");
        await expect(page.getByRole("table", { name: "Versions" })).toContainText(name);
        await page.getByRole("navigation", { name: "Screens" }).getByRole("link", { name: "Monitoring" }).click();
        await expect(read).toHaveText(name);
      });
    });
  }
});
