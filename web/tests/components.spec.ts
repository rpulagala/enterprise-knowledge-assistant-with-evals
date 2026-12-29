import { expect, expectNoSidewaysScroll, signIn, test } from "./support/test";

/** The page is tests/support/gallery. */
test.beforeEach(async ({ page }) => {
  await signIn(page);
  await page.goto("/gallery");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible(); // until then it is the loading state
});

test("the shared components fit every screen", { tag: "@looks" }, async ({ page }, info) => {
  await expectNoSidewaysScroll(page);
  if (process.env.E2E_SHOTS) await page.screenshot({ caret: "initial", path: `${process.env.E2E_SHOTS}/gallery-${info.project.name}.png`, fullPage: true });
  await page.getByRole("button", { name: "Start a run" }).click();
  await expect(page.getByRole("dialog")).toContainText("About $");
  if (process.env.E2E_SHOTS) await page.screenshot({ caret: "initial", path: `${process.env.E2E_SHOTS}/dialog-${info.project.name}.png` });
  await expect(page.getByRole("table", { name: "Test queries" }).getByRole("row")).toHaveCount(await page.locator("tr").count());
  await expect(page.locator("mark")).toHaveText([/at least 2 days per week/, "day (or 2)"]);
  await expect(page.getByRole("img", { name: "Latency: 2.30s, target at most 3.00s" })).toBeVisible();
});

test("filters, search and pages live in the address", async ({ page }) => {
  // Another test may add a query to the test set, so no total is written down here.
  await expect(page.getByText(/^1 to 15 of \d+ queries$/)).toBeVisible();
  await page.getByRole("link", { name: "Next" }).click();
  await expect(page.getByText(/^16 to 30 of \d+ queries$/)).toBeVisible();
  await page.getByLabel("Domain").selectOption("hr");
  await expect(page).toHaveURL("/gallery?domain=hr");
  await page.getByLabel("Search questions").fill("pto");
  await expect(page).toHaveURL("/gallery?domain=hr&search=pto");
  const questions = page.getByRole("table").getByRole("row").filter({ has: page.getByRole("cell") });
  const { total } = (await (await page.request.get("/api/evaluation/queries?domain=hr&search=pto")).json()) as { total: number };
  expect(total).toBeGreaterThan(0);
  await expect(questions).toHaveCount(Math.min(total, 15));
  await page.reload();
  await expect(page.getByLabel("Search questions")).toHaveValue("pto");
});

test("money is spent only with a ceiling, and a refusal is shown", async ({ page }) => {
  await page.getByRole("button", { name: "Start a run" }).click();
  const dialog = page.getByRole("dialog", { name: "Start an evaluation run" });
  const ceiling = dialog.getByLabel("Stop when it has cost this many dollars");
  await expect(ceiling).toHaveValue("");
  await dialog.getByRole("button", { name: "Start" }).click();
  await expect(dialog).toBeVisible(); // the browser asks for the number
  await ceiling.fill("13");
  await dialog.getByRole("button", { name: "Start" }).click();
  await expect(dialog.getByRole("alert")).toHaveText("Another run of this version is going on.");
  await ceiling.fill("5");
  await dialog.getByRole("button", { name: "Start" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText("Ceiling 5")).toBeVisible();
});

test("a dialog closes with Escape and gives the focus back", async ({ page }) => {
  const button = page.getByRole("button", { name: "Open dialog" });
  await button.click();
  await expect(page.getByRole("dialog", { name: "A dialog" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();
  await expect(button).toBeFocused();
});
