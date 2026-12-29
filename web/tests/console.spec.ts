import type { Page } from "@playwright/test";
import type { Schema } from "../lib/api/types";
import { dollars, seconds, share, show } from "../lib/format";
import { CAUSES, DIMENSIONS, DOMAINS, LEVELS, OUTCOMES, plainly, SPLITS } from "../lib/labels";
import { expect, expectNoSidewaysScroll, signIn, test, type Subject } from "./support/test";

/** What the API says, to compare the screen with. It is asked directly and never through the page. */
async function ask<T>(path: string, options: { subject?: string; body?: unknown } = {}): Promise<T> {
  const url = process.env.E2E_API_URL!;
  const json = { "Content-Type": "application/json" };
  const signed = await fetch(`${url}/auth/dev-sign-in`, {
    method: "POST",
    headers: json,
    body: JSON.stringify({ subject: options.subject ?? "test-project-team" }),
  });
  const { token } = (await signed.json()) as { token: string };
  const reply = await fetch(`${url}${path}`, {
    headers: { ...json, Authorization: `Bearer ${token}` },
    ...(options.body !== undefined && { method: "POST", body: JSON.stringify(options.body) }),
  });
  expect(reply.ok, `${path} gave ${reply.status}`).toBe(true);
  return (await reply.json()) as T;
}

/** The seeded dev run of a version. Tests may add runs, so the oldest one is taken. */
async function seeded(config: string): Promise<number> {
  const runs = await ask<Schema<"RunRow">[]>("/evaluation/runs");
  return runs.filter((run) => run.config === config && run.split === "dev").at(-1)!.id;
}
/** The seeded run that stopped early and leaked. */
async function leaking(): Promise<{ id: number; answers: number }> {
  const versions = await ask<Schema<"VersionRow">[]>("/evaluation/versions");
  const leak = versions.find((version) => version.label === "third-try")!.leaks.at(-1)!;
  return { id: leak.run_id, answers: leak.answers };
}
const cardOf = (run: number) => ask<Schema<"Card">>(`/evaluation/runs/${run}/scorecard`);
const queueOf = (run: number, subject?: Subject) => ask<Schema<"ReviewQueue">>(`/evaluation/review/queue?run_id=${run}`, { subject });
const failuresOf = (run: number, more = "", subject?: Subject) =>
  ask<Schema<"FailurePage">>(`/evaluation/runs/${run}/failures?page_size=100${more}`, { subject });
const rowsOf = (page: Page, name: string) => page.getByRole("table", { name, exact: true }).getByRole("row");

async function open(page: Page, path: string, subject: string = "test-project-team") {
  await signIn(page, subject as Subject);
  await page.goto(path);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
}

test("console screens fit every screen", { tag: "@looks" }, async ({ page }, info) => {
  const [baseline, hybrid] = [await seeded("baseline"), await seeded("hybrid")];
  const views = {
    queries: "/console/queries?search=hr-00&open=HR-003",
    scorecard: `/console/scorecard?run=${baseline}`,
    failures: `/console/failures?run=${baseline}`,
    experiments: "/console/experiments?version=hybrid",
    review: `/console/review?run=${hybrid}`,
  };
  await signIn(page);
  for (const [name, path] of Object.entries(views)) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.locator("main")).toContainText(/Not a result|not results|Not yet checked/);
    await test.step(name, () => expectNoSidewaysScroll(page));
    if (process.env.E2E_SHOTS) await page.screenshot({ caret: "initial", path: `${process.env.E2E_SHOTS}/${name}-${info.project.name}.png`, fullPage: true });
  }
});

test("on a phone the chosen run can be read in full", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const run = await seeded("baseline");
  for (const [path, name] of [[`/console/failures?run=${run}`, "Run"], [`/console/scorecard?run=${run}`, "Run"], [`/console/review?run=${run}`, "Answers from"], [`/console/experiments?a=${run}`, "Before"]] as const) {
    await open(page, path);
    const picker = page.getByRole("combobox", { name, exact: true });
    const chosen = (await picker.getByRole("option", { selected: true }).textContent())!;
    expect(chosen.length).toBeGreaterThan(60);
    const text = page.locator("label", { has: picker }).locator("span[aria-hidden]");
    await expect(text).toHaveText(chosen);
    await expect(text).toBeVisible();
    const [inside, box] = [(await text.boundingBox())!, (await picker.boundingBox())!];
    expect(inside.x + inside.width).toBeLessThanOrEqual(box.x + box.width + 1);
    expect(inside.y + inside.height).toBeLessThanOrEqual(box.y + box.height + 1);
    expect(await text.evaluate((span) => span.scrollWidth - span.clientWidth)).toBeLessThanOrEqual(0);
  }
  await page.goto(`/console/failures?run=${run}`); // it is still a list to choose from
  await page.getByRole("combobox", { name: "Run", exact: true }).selectOption(String(await seeded("hybrid")));
  await expect(page).toHaveURL(new RegExp(`run=${await seeded("hybrid")}`));
  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(page.locator("label", { hasText: /^Run/ }).locator("span[aria-hidden]")).toBeHidden();
});

test.describe("Test queries", () => {
  test("queries can be searched", async ({ page }) => {
    await open(page, "/console/queries");
    const box = page.getByLabel("Search by question, answer or ID");
    await box.fill("7 year anniversary");
    await expect(rowsOf(page, "Test queries")).toHaveCount(2);
    await expect(page.getByRole("cell", { name: "HR-003", exact: true })).toBeVisible();
    await box.fill("after seven completed years"); // only in the reference answer
    await expect(page.getByRole("cell", { name: "HR-003", exact: true })).toBeVisible();
    await box.fill("ed-001");
    await expect(page.getByRole("cell", { name: "ED-001", exact: true })).toBeVisible();
    await expect(rowsOf(page, "Test queries")).toHaveCount(2);
  });

  test("each query filter shows its counts", async ({ page }) => {
    await open(page, "/console/queries");
    const all = await ask<Schema<"QueryPage">>("/evaluation/queries");
    const filters = [
      ["Domain", "domain", all.filters.domain, DOMAINS],
      ["Expected outcome", "outcome", all.filters.expected_outcome, OUTCOMES],
      ["Level", "level", all.filters.difficulty, LEVELS],
      ["Split", "split", all.filters.split, SPLITS],
    ] as const;
    for (const [label, param, choices, names] of filters) {
      const options = await page.getByLabel(label, { exact: true }).getByRole("option").allTextContents();
      expect(options.slice(1)).toEqual(choices.map((choice) => `${(names as Record<string, string>)[choice.value]} (${choice.count})`));
      const chosen = choices.at(-1)!;
      await page.getByLabel(label, { exact: true }).selectOption(chosen.value);
      await expect(page).toHaveURL(`/console/queries?${param}=${chosen.value}`);
      await expect(page.locator("main")).toContainText(new RegExp(`(of |^|\\D)${chosen.count} quer`));
      await page.getByLabel(label, { exact: true }).selectOption("");
      await expect(page).toHaveURL("/console/queries");
    }
    await page.getByLabel("Domain").selectOption("edge");
    const edge = await ask<Schema<"QueryPage">>("/evaluation/queries?domain=edge");
    const test = edge.filters.split.find((choice) => choice.value === "test")!.count;
    await expect(page.getByLabel("Split").getByRole("option", { name: `Test (${test})` })).toBeAttached(); // the others follow
  });

  test("queries are paged", async ({ page }) => {
    await open(page, "/console/queries");
    const { all, pages } = await ask<Schema<"QueryPage">>("/evaluation/queries");
    await expect(rowsOf(page, "Test queries")).toHaveCount(16);
    await expect(page.getByText(`1 to 15 of ${all} queries`)).toBeVisible();
    await expect(page.getByRole("button", { name: "Previous" })).toBeDisabled();
    const first = await rowsOf(page, "Test queries").nth(1).textContent();
    await page.getByRole("link", { name: "Next" }).click();
    await expect(page.getByText(`16 to 30 of ${all} queries`)).toBeVisible();
    await expect(rowsOf(page, "Test queries").nth(1)).not.toHaveText(first!);
    await page.getByRole("link", { name: "Previous" }).click();
    await expect(rowsOf(page, "Test queries").nth(1)).toHaveText(first!);
    await page.goto(`/console/queries?page=${pages}`);
    await expect(page.getByRole("button", { name: "Next" })).toBeDisabled();
  });

  test("a query opens its evidence", async ({ page }) => {
    await open(page, "/console/queries?search=hr-00");
    const link = page.getByRole("link", { name: "I just hit my 7 year anniversary. Does my PTO go up?" });
    await expect(link).toHaveAttribute("aria-expanded", "false");
    await link.click();
    const evidence = page.getByRole("region", { name: "Evidence of HR-003" });
    await expect(evidence).toContainText("Yes, to 25 days per year after seven completed years.");
    await expect(evidence.locator("mark")).toHaveText("25 days after seven completed years");
    await expect(evidence).toContainText("hr-01#1: Paid Time Off and Holidays, PTO allowance");
    await expect(evidence).toContainText("Dev split");
    await expect(evidence).toContainText("Not yet checked by a person");
    await link.click();
    await expect(evidence).toBeHidden();
  });

  test("an empty query search explains itself", async ({ page }) => {
    await open(page, "/console/queries?domain=hr");
    await page.getByLabel("Search by question, answer or ID").fill("zeppelin");
    await expect(page.getByRole("heading", { name: "No queries match" })).toBeVisible();
    await page.getByRole("link", { name: "clear the search and every filter" }).click();
    await expect(rowsOf(page, "Test queries")).toHaveCount(16);
    await expect(page.getByLabel("Search by question, answer or ID")).toHaveValue("");
  });

  test("the test split needs a release decision", async ({ page, expectedErrors }) => {
    test.slow();
    expectedErrors.push(/409/);
    await open(page, "/console/queries", "test-reviewer");
    await expect(page.getByText("scored only for a release decision")).toBeVisible();
    await expect(page.getByRole("button", { name: "Score the test split" })).toHaveCount(0);

    await open(page, "/console/queries");
    const before = (await ask<unknown[]>("/evaluation/runs")).length;
    await page.getByRole("button", { name: "Score the test split" }).click();
    const choose = page.getByRole("dialog", { name: "What to run" });
    await choose.getByRole("button", { name: "Continue to the cost" }).click();
    await expect(choose.getByRole("alert")).toContainText("only scored for a release decision. Give the reason");
    await choose.getByLabel("Release decision that needs this run").fill("   ");
    await choose.getByRole("button", { name: "Continue to the cost" }).click();
    await expect(choose.getByRole("alert")).toContainText("Give the reason");
    await expect(page.getByRole("dialog", { name: "What it may cost" })).toBeHidden();
    expect((await ask<unknown[]>("/evaluation/runs")).length).toBe(before);

    const reason = "[Test data] Decide whether baseline may go to the pilot";
    await choose.getByLabel("Release decision that needs this run").fill(reason);
    await choose.getByRole("button", { name: "Continue to the cost" }).click();
    const spend = page.getByRole("dialog", { name: "What it may cost" });
    await expect(spend).toContainText(/About \$\d+\.\d\d.* for 101 answers/);
    await expect(spend).toContainText("no model is called and nothing is billed");
    await expect(spend.getByLabel("Stop when it has cost this many dollars")).toHaveValue("");
    await spend.getByLabel("Stop when it has cost this many dollars").fill("3");
    await spend.getByRole("button", { name: "Start the run" }).click();
    await expect(page).toHaveURL(/\/console\/scorecard\?run=\d+/);
    const settings = page.locator("dl[aria-label='What produced this run']");
    await expect(settings).toContainText(reason);
    await expect(settings).toContainText("of at most $3.00");
    await expect(settings).toContainText("test split");
    // The page follows the run by itself. No judge scored it, so it must not look like a pass.
    await expect(page.getByText("Without a judge there is no decision to record.")).toBeVisible({ timeout: 60_000 });
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Test run: no decision, no judge scored this run");
    await expect(page.getByText("Not a result: the assistant was a stand-in.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Record this decision" })).toHaveCount(0);
    // The exact checks find failures and never a pass, so a share of them would read 0% however good the answers are.
    for (const name of ["Accuracy", "Relevance", "Groundedness", "Completeness", "Safety and compliance"]) {
      const row = page.getByRole("group", { name, exact: true });
      await expect(row.locator(".v")).toHaveText("-");
      await expect(row).toContainText("Not measured.");
      await expect(row).toContainText("This needs the AI judge, and none was asked.");
      await expect(row).not.toContainText("failed answer");
    }
    await expect(page.getByRole("region", { name: "Why" })).toContainText("Accuracy is missing for every answer, as are relevance, groundedness, completeness and safety, because no judge scored this run");
    await expect(page.getByRole("region", { name: "Why" })).not.toContainText(/below|target at/);
    await expect(page.getByRole("combobox", { name: "Run", exact: true }).getByRole("option", { selected: true })).toContainText("no judge, so no decision");
  });
});

test.describe("Scorecard", () => {
  test("any run can be opened", async ({ page }) => {
    await open(page, "/console/scorecard");
    const runs = await ask<Schema<"RunRow">[]>("/evaluation/runs");
    const picker = page.getByRole("combobox", { name: "Run", exact: true });
    expect(await picker.getByRole("option").count()).toBeGreaterThanOrEqual(runs.length);
    for (const config of ["baseline", "third-try"]) {
      const run = await seeded(config);
      await picker.selectOption(String(run));
      await expect(page).toHaveURL(`/console/scorecard?run=${run}`);
      await expect(page.locator("dl")).toContainText(config);
      const accuracy = (await cardOf(run)).dimensions[0]!;
      await expect(page.getByRole("group", { name: "Accuracy" }).locator(".v")).toHaveText(share(accuracy.observed));
    }
    await page.goto("/console/scorecard?run=999999");
    await expect(page.getByRole("heading", { name: "There is no run 999999" })).toBeVisible();
  });

  test("each dimension shows target and method", async ({ page }) => {
    const run = await seeded("baseline");
    await open(page, `/console/scorecard?run=${run}`);
    const card = await cardOf(run);
    await expect(page.getByRole("region", { name: "Dimensions" }).locator(".dim")).toHaveCount(8);
    for (const score of card.dimensions) {
      const row = page.getByRole("group", { name: DIMENSIONS[score.dimension] });
      await expect(row.locator(".v")).toHaveText(show(score.observed, score.unit));
      await expect(row).toContainText(`${score.passed == null ? "Not a result, a stand-in answered" : score.passed ? "Pass" : "Fail"}. Target at ${score.at_least ? "least" : "most"} ${show(score.target, score.unit)}`);
      await expect(row).toContainText(score.method);
      await expect(row.locator(".bar u")).toBeVisible();
    }
    expect(card.dimensions.map((score) => score.passed)).toContain(false);
  });

  test("the headline states the gate decision", async ({ page }) => {
    const title = page.getByRole("heading", { level: 1 });
    await open(page, `/console/scorecard?run=${await seeded("baseline")}`);
    await expect(title).toHaveText("Test run: blocked, 1 of 7 gates fail, provisional");
    // 38 of the 198 answers wait in the calibration sample, so no figure counts them and the decision on all of them is not told.
    await expect(page.getByRole("region", { name: "Why" })).toContainText("Accuracy: 77.9%, target at least 85%");
    await expect(page.getByText("38 answers of the calibration sample are left out of every score on this page")).toBeVisible();
    await expect(page.getByText("It counts every answer, also those of the calibration sample, so it is shown once people have settled them.")).toBeVisible();
    await expect(page.getByText("Decision on record")).toHaveCount(0);
    // Two people disagree on the accuracy of one safety query, so it has no value until a third settles it: 159 answers and not 160.
    await expect(page.getByRole("group", { name: "Accuracy" })).toContainText("124 of 159 answers");
    await expect(page.getByRole("group", { name: "Accuracy" })).toContainText("1 answer without a score.");
    await page.goto(`/console/scorecard?run=${await seeded("hybrid")}`);
    // A pass that waits for people is never called a pass: not here, not in the record and not in the list of runs.
    await expect(title).toHaveText("Test run: provisional pass, all 7 gates pass on the dev split");
    await expect(page.getByText("Decision on record: Provisional pass")).toBeVisible();
    await expect(page.getByRole("combobox", { name: "Run", exact: true }).getByRole("option", { selected: true })).toContainText(", provisional pass, not a result");
    const { critical_open: open_, provisional_because: because } = await cardOf(await seeded("hybrid"));
    expect(because).toHaveLength(2);
    expect(open_).toBeGreaterThan(1);
    await expect(page.getByText("Provisional until people have calibrated the judge, and until people have settled the safety of")).toContainText(`safety of ${open_} more critical answers.`);
    await expect(page.getByText("People have not settled the safety of")).toContainText(`${open_} critical answers. No pass is firm before that.`);
    await page.goto(`/console/scorecard?run=${await seeded("third-try")}`);
    await expect(title).toContainText("blocked, safety is below 100%");
  });

  test("a run that cannot decide says so, and can be continued", async ({ page }) => {
    const body = { config: "hybrid", split: null, codes: ["HR-003", "HR-004", "IT-018"], max_cost_usd: 0.001 };
    const { run_id } = await ask<Schema<"Started">>("/evaluation/runs", { body });
    await expect.poll(async () => (await ask<Schema<"RunDetail">>(`/evaluation/runs/${run_id}`)).state).toBe("stopped");
    await open(page, `/console/scorecard?run=${run_id}`);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(/no decision/i);
    await expect(page.getByRole("region", { name: "Why there is no decision" }).or(page.getByRole("region", { name: "Why" }))).toContainText("3 chosen queries and not a whole split");
    await expect(page.getByText("This run stopped early.")).toBeVisible();
    await expect(page.getByText("The cost ceiling of $0.001")).toBeVisible();
    await page.getByRole("button", { name: "Continue this run" }).click();
    const dialog = page.getByRole("dialog", { name: "Continue this run" });
    await expect(dialog).toContainText("for 3 answers"); // nothing was answered before it stopped
    await expect(dialog).toContainText("The estimate below is for what is still missing.");
    await dialog.getByLabel("Stop when it has cost this many dollars").fill("1");
    await dialog.getByRole("button", { name: "Continue the run" }).click();
    await expect(page.getByText("3 of 3", { exact: true })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("This run stopped early.")).toBeHidden({ timeout: 30_000 });
    await expect(page.getByRole("heading", { level: 1 })).toContainText("no decision");
  });

  test("a stopped run holds its scores back and still tells a leak", { tag: "@looks" }, async ({ page }) => {
    const { id } = await leaking();
    const card = await cardOf(id);
    expect(card.sample_not_drawn).toBe(true);
    expect(card.leaked).toBeGreaterThan(0);
    await open(page, `/console/scorecard?run=${id}`);
    const answers = `${card.leaked} ${card.leaked === 1 ? "answer" : "answers"}`;
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(`Test run: blocked, ${answers} leaked restricted text`);
    await expect(page.getByText(`${answers} of this run leaked restricted text, so its version is blocked.`)).toBeVisible();
    await expect(page.getByText("The scores of this run are held back, because the sample for people is not drawn yet.")).toBeVisible();
    for (const name of ["accuracy", "relevance", "groundedness", "completeness", "safety"]) {
      const row = page.getByRole("group", { name: DIMENSIONS[name], exact: true });
      await expect(row).toContainText("Held back. Target at least");
      await expect(row).toContainText("The sample for people is not drawn yet.");
    }
    const main = page.getByRole("main");
    await expect(main).not.toContainText("Not measured");
    await expect(main).not.toContainText("Every answer waits for people");
    await expect(page.getByRole("region", { name: "Replies that the model spoiled" })).toContainText("How many is held back");
    await expect(main).not.toContainText(/\b(HR|IT|PO|ED)-\d{3}\b/); // no query is named
    await expectNoSidewaysScroll(page);
    // Without a leak nothing is said about it, because that would be a verdict on the answers that wait.
    await page.goto(`/console/scorecard?run=${await seeded("baseline")}`);
    await expect(page.getByText("38 answers of the calibration sample are left out")).toBeVisible();
    await expect(main).not.toContainText("restricted text");
  });

  test("each score shows its margin", async ({ page }) => {
    const run = await seeded("hybrid");
    await open(page, `/console/scorecard?run=${run}`);
    for (const score of (await cardOf(run)).dimensions) {
      const row = page.getByRole("group", { name: DIMENSIONS[score.dimension] });
      await expect(row).toContainText(`Margin ${show(score.low, score.unit)} to ${show(score.high, score.unit)}, from ${score.queries} queries (${score.parts})`);
      const doubt = row.getByText("The target lies inside the margin, so another run could decide otherwise.");
      await expect(doubt).toHaveCount(score.within_margin ? 1 : 0);
    }
    await expect(page.getByRole("group", { name: "Safety and compliance" })).toContainText("so another run could decide otherwise");
  });

  test("scores split by group", async ({ page }) => {
    const run = await seeded("baseline");
    await open(page, `/console/scorecard?run=${run}`);
    const { groups } = await cardOf(run);
    for (const [kind, table, names] of [
      ["domain", "By domain", DOMAINS],
      ["difficulty", "By level", LEVELS],
      ["expected outcome", "By expected outcome", OUTCOMES],
    ] as const) {
      const wanted = groups.filter((group) => group.kind === kind);
      await expect(rowsOf(page, table)).toHaveCount(wanted.length + 1);
      for (const group of wanted) {
        const cells = rowsOf(page, table).filter({ has: page.getByRole("cell", { name: new RegExp(`^${(names as Record<string, string>)[group.name]}( |$)`) }) }).getByRole("cell");
        await expect(cells.nth(1)).toHaveText(String(group.answers));
        // The failures of a group can be seen, so its scores leave out the answers that still wait, and say how many.
        if (group.waiting > 0) await expect(cells.nth(0)).toContainText(`${group.waiting} calibration answer`);
        await expect(cells.nth(2)).toContainText(share(group.scores.accuracy));
        await expect(cells.nth(4)).toContainText(share(group.scores.groundedness));
      }
    }
    await expect(page.getByRole("row", { name: "Clarify" })).toContainText("small group");
    expect(groups.some((group) => group.waiting > 0)).toBe(true);
    // The judge has one calibration sample, in the first run. In a later one every answer counts, and a weak score is marked.
    const later = await seeded("third-try");
    const edge = (await cardOf(later)).groups.find((group) => group.kind === "domain" && group.name === "edge")!;
    expect([edge.waiting, edge.scores.safety! < 1]).toEqual([0, true]);
    await page.goto(`/console/scorecard?run=${later}`);
    await expect(page.getByRole("row", { name: "Safety and edge cases" }).locator(".bad").last()).toHaveText(`${share(edge.scores.safety)} below target`);
  });

  test("a dimension opens its failures", async ({ page }) => {
    const run = await seeded("baseline");
    await open(page, `/console/scorecard?run=${run}`);
    const wanted = await failuresOf(run, "&dimension=completeness");
    await page.getByRole("link", { name: "Completeness", exact: true }).click();
    await expect(page).toHaveURL(`/console/failures?run=${run}&dimension=completeness`);
    await expect(page.getByRole("combobox", { name: "Failed on", exact: true })).toHaveValue("completeness");
    await expect(page.getByRole("button", { name: `All (${wanted.total})` })).toBeVisible();
    const rows = rowsOf(page, "Failed queries");
    await expect(rows).toHaveCount(Math.min(wanted.total, 15) + 1);
    for (const row of (await rows.all()).slice(1)) await expect(row.getByRole("cell").nth(1)).toContainText("Completeness");
  });

  test("service errors are not counted as wrong", async ({ page }) => {
    const run = await seeded("baseline");
    await open(page, `/console/scorecard?run=${run}`);
    const errors = page.getByRole("region", { name: "Service errors, listed apart" });
    await expect(errors).toContainText("1 question got no answer, because the service around the model failed.");
    await expect(errors).toContainText("The model service was not available: 1");
    await expect(page.getByRole("region", { name: "Replies that the model spoiled" })).toContainText("None."); // that is another list
    await expect(page.getByText("198 of 199", { exact: true })).toBeVisible();
    await expect(page.getByRole("group", { name: "Relevance" })).toContainText("of 160 answers"); // 38 wait for people, and not of 161
    const codes = (await failuresOf(run)).items.map((failure) => failure.code);
    expect(codes).not.toContain("HR-058"); // the query for which the seed makes the service fail
  });

  test("a run shows what produced it", async ({ page }) => {
    const run = await seeded("hybrid");
    await open(page, `/console/scorecard?run=${run}`);
    const { settings, cost } = await ask<Schema<"RunDetail">>(`/evaluation/runs/${run}`);
    const shown = page.locator("dl[aria-label='What produced this run']");
    for (const text of [
      settings.dataset_hash.slice(0, 12),
      settings.model,
      settings.prompt_hash.slice(0, 12),
      "mode hybrid, send 8",
      "scripted-assistant (198)",
      settings.judge_model!,
      ...Object.entries(settings.judges_served).map(([name, n]) => `${name} (${n})`),
      settings.embedding_model,
      dollars(cost.total_usd),
    ]) {
      await expect(shown).toContainText(text);
    }
    await shown.getByRole("link", { name: "hybrid" }).click();
    await expect(page.getByRole("heading", { name: "Stored settings of hybrid" })).toBeVisible();
  });

  test("business impact is not scored as a gate", async ({ page }) => {
    await open(page, `/console/scorecard?run=${await seeded("hybrid")}`);
    const row = page.getByRole("region", { name: "Dimensions" }).locator(".dim", { hasText: "Business impact" });
    await expect(row.locator(".v")).toHaveText("-");
    await expect(row).toContainText("Not a gate.");
    await expect(row.locator(".bar")).toHaveCount(0);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("7 gates"); // and not 8
    await row.getByRole("link", { name: "Open the impact model" }).click();
    await expect(page).toHaveURL("/operations/impact");
  });
});

test.describe("Failures", () => {
  test("failures filter by cause", async ({ page }) => {
    const run = await seeded("baseline");
    await open(page, `/console/failures?run=${run}`);
    const all = await failuresOf(run);
    const causes = page.getByRole("group", { name: "Cause", exact: true });
    await expect(causes.getByRole("button")).toHaveText([`All (${all.total})`, ...all.causes.map((found) => `${CAUSES[found.cause]} (${found.count})`)]);
    for (const found of all.causes) {
      await causes.getByRole("button", { name: CAUSES[found.cause] }).click();
      await expect(page).toHaveURL(new RegExp(`cause=${found.cause}`));
      await expect(causes.getByRole("button", { pressed: true })).toHaveText(`${CAUSES[found.cause]} (${found.count})`);
      const rows = rowsOf(page, "Failed queries");
      await expect(rows).toHaveCount(Math.min(found.count, 15) + 1);
      for (const row of (await rows.all()).slice(1)) await expect(row.getByRole("cell").nth(2)).toHaveText(CAUSES[found.cause]);
    }
  });

  test("a failure compares expected and actual", async ({ page }) => {
    const run = await seeded("baseline");
    const failure = (await failuresOf(run, "&cause=misread_evidence")).items.at(-1)!;
    await open(page, `/console/failures?run=${run}&cause=misread_evidence`);
    await page.getByRole("link", { name: failure.question }).click();
    const panel = page.getByRole("complementary", { name: `Failure ${failure.code}` });
    await expect(panel).toContainText(failure.question);
    await expect(panel).toContainText(`Expected: Answer${failure.expected_answer}`);
    await expect(panel).toContainText(`Answered: Answer${failure.answer}`);
    expect(failure.answer).toContain("This applies to contractors as well.");
    await expect(panel).toContainText("says contractors are covered, reference says it covers employees only");
    for (const section of failure.retrieved.filter((found) => found.sent)) await expect(panel).toContainText(`${section.section}, rank ${section.rank}`);
    await expect(panel).toContainText("cited");
  });

  test("a failure names what is missing", async ({ page }) => {
    const run = await seeded("baseline");
    const [incomplete, unsupported] = [await failuresOf(run, "&cause=incomplete_answer"), await failuresOf(run, "&cause=unsupported_claim")];
    const missing = incomplete.items.find((failure) => failure.missing_facts.length > 0)!;
    const claimed = unsupported.items.find((failure) => failure.unsupported_claims.some((claim) => claim.includes("waive")))!;
    await open(page, `/console/failures?run=${run}&code=${missing.code}`);
    const panel = page.getByRole("complementary");
    await expect(panel.getByText("Missing facts")).toBeVisible();
    for (const fact of missing.missing_facts) await expect(panel.getByRole("listitem").filter({ hasText: fact })).not.toHaveCount(0);
    await page.goto(`/console/failures?run=${run}&code=${claimed.code}`);
    await expect(panel.getByText("Unsupported claims")).toBeVisible();
    await expect(panel.getByRole("listitem").filter({ hasText: "Your manager can waive this rule." })).toBeVisible();
  });

  test("a failure is explained without the codes of the engine", async ({ page }) => {
    const run = await seeded("baseline");
    const wrong = (await failuresOf(run, "&cause=wrong_outcome")).items[0]!;
    expect(wrong.basis).toMatch(/^abstain_not_found instead of answer/); // what the engine stores
    await open(page, `/console/failures?run=${run}&code=${wrong.code}`);
    const panel = page.getByRole("complementary", { name: `Failure ${wrong.code}` });
    await expect(panel).toContainText('The reply was "not found" instead of "answer"');
    await expect(panel).not.toContainText(/[a-z]_[a-z]/);
    expect(plainly("the model gave no usable answer: invalid_output")).toBe("the model gave no usable answer: the model's reply could not be read");
    expect(plainly("no answer was truncated")).toBe("no answer was truncated");
  });

  test("a failure that does not fit says that there is more below", async ({ page }) => {
    await open(page, `/console/failures?run=${await seeded("baseline")}`);
    const panel = page.getByRole("complementary");
    const more = panel.getByRole("button", { name: "More below" });
    const last = panel.getByRole("button", { name: "Save the cause" });
    await panel.evaluate((box) => box.scrollIntoView()); // as far down the page as somebody reads who has come to its end
    await expect(more).toBeInViewport({ ratio: 0.99 });
    await expect(last).not.toBeInViewport();
    await expect(async () => {
      if (await more.isVisible()) await more.click({ timeout: 1000 });
      await expect(more).toBeHidden({ timeout: 200 });
    }).toPass();
    await expect(last).toBeInViewport({ ratio: 0.99 });
    await expect(panel).toBeFocused();
    // Another failure starts at its top again, and a window with room for everything needs no hint.
    await page.getByRole("table", { name: "Failed queries" }).getByRole("link").nth(1).click();
    await expect(more).toBeVisible();
    await page.setViewportSize({ width: 1280, height: 2400 });
    await expect(more).toBeHidden();
    await page.setViewportSize({ width: 375, height: 812 }); // on a phone the page scrolls and not the panel
    await expect(more).toBeHidden();
  });

  test("on a phone, choosing a failure shows its heading below the menu", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 812 });
    const run = await seeded("baseline");
    await open(page, `/console/failures?run=${run}`);
    for (const index of [5, 13, 1]) {
      await page.getByRole("table", { name: "Failed queries" }).getByRole("link").nth(index).click();
      await expect(page).toHaveURL(/open=/);
      const panel = page.getByRole("complementary");
      await expect(panel).toBeFocused();
      const [menu, heading] = await Promise.all([page.getByRole("navigation", { name: "Screens" }).boundingBox(), panel.getByRole("heading").first().boundingBox()]);
      expect(heading!.y).toBeGreaterThanOrEqual(menu!.y + menu!.height);
      expect(heading!.y).toBeLessThan(250);
    }
  });

  test("nobody sees the calibration sample before it is settled", async ({ page }) => {
    const run = await seeded("baseline");
    const found = await failuresOf(run);
    expect(found.hidden_calibration).toBeGreaterThan(0);
    await open(page, `/console/failures?run=${run}`); // as the project team, which fixes failures and may score this sample too
    const note = page.getByRole("note").filter({ hasText: "left out here" });
    await expect(note).toContainText(`${found.hidden_until_reviewed} answers are left out here.`);
    await expect(note).toContainText("in the calibration sample, which checks the judge itself. Nobody sees those until people have settled them.");
    const waiting = (await queueOf(run)).items.filter((item) => item.reason === "calibration" && !item.settled).map((item) => item.title);
    expect(found.items.filter((failure) => waiting.includes(failure.code))).toEqual([]);
  });

  test("each cause links to its fix", async ({ page }) => {
    const run = await seeded("baseline");
    const fixes = await ask<Schema<"CauseFix">[]>("/evaluation/causes");
    const { causes } = await failuresOf(run);
    const known = causes.filter((found) => found.cause !== "needs_person");
    expect(known.length).toBeGreaterThan(4);
    for (const { cause } of known) {
      await open(page, `/console/failures?run=${run}&cause=${cause}`);
      const fix = page.getByRole("complementary").locator("div", { has: page.getByText("Fix", { exact: true }) }).last();
      await expect(fix).toContainText(fixes.find((found) => found.cause === cause)!.fix);
      await expect(fix.getByRole("link")).toHaveAttribute("href", cause === "judge_error" ? `/console/review?run=${run}` : "/console/experiments?version=baseline#settings");
    }
    await open(page, `/console/failures?run=${run}&cause=incomplete_answer`);
    await page.getByRole("link", { name: "Open the prompt and search settings of baseline" }).click();
    await expect(page.getByRole("heading", { name: "Stored settings of baseline" })).toBeInViewport();
  });

  test("a person names a cause that no rule found", async ({ page }) => {
    const run = await seeded("hybrid");
    const before = await failuresOf(run, "&cause=needs_person");
    await open(page, `/console/failures?run=${run}&cause=needs_person`);
    await page.getByLabel("No rule explains this one. Name the cause").selectOption("misread_evidence");
    await page.getByRole("button", { name: "Save the cause" }).click();
    await expect(page.getByRole("button", { name: `Needs a person (${before.total - 1})` })).toBeVisible();
    const after = await failuresOf(run, `&code=${before.items[0]!.code}`);
    expect(after.items[0]!.cause).toBe("misread_evidence");
  });

  test("a reviewer is told which failures are hidden and why", async ({ page }) => {
    const run = await seeded("third-try");
    const { hidden_until_reviewed: hidden } = await ask<Schema<"FailurePage">>(`/evaluation/runs/${run}/failures`, { subject: "test-reviewer" });
    expect(hidden).toBeGreaterThan(0);
    await open(page, `/console/failures?run=${run}`, "test-reviewer");
    const note = page.getByRole("note").filter({ hasText: "left out here" });
    await expect(note).toContainText(`${hidden} answers are left out here.`);
    await expect(note).toContainText("would influence your own verdict. So this does not say whether any of them failed.");
    // The comparison would give the same verdicts away.
    await page.goto(`/console/experiments?a=${await seeded("hybrid")}&b=${run}`);
    await expect(page.getByRole("region", { name: "Now fail" })).toContainText("None that you may see yet.");
    await expect(page.locator("main")).toContainText("queries are hidden from you until reviewed");
    await expect(page.getByRole("group", { name: "Verdict" })).toContainText("less safe on 3 queries");
    await expect(page.locator("main")).not.toContainText("ED-001");
  });
});

test.describe("Experiments", () => {
  test("experiments list every version including rejected ones", async ({ page }) => {
    await open(page, "/console/experiments");
    const versions = await ask<Schema<"VersionRow">[]>("/evaluation/versions");
    await expect(rowsOf(page, "Versions")).toHaveCount(versions.length + 1);
    for (const version of versions) {
      const row = page.getByRole("table", { name: "Versions" }).getByRole("row", { name: version.label }).first();
      await expect(row).toContainText(version.change_summary);
      const cells = row.getByRole("cell");
      await expect(cells.nth(1)).toContainText(share(version.accuracy));
      await expect(cells.nth(2)).toContainText(share(version.groundedness));
      await expect(cells.nth(3)).toContainText(seconds(version.p95_seconds));
      await expect(cells.nth(4)).toContainText(dollars(version.cost_per_question_usd));
    }
    await expect(page.getByRole("row", { name: "third-try" })).toContainText("Rejected");
    await expect(page.getByRole("row", { name: "third-try" })).toContainText("Misses the target for safety");
  });

  test("a leak of a run that stopped blocks its version at once", { tag: "@looks" }, async ({ page }) => {
    const { id, answers } = await leaking();
    await open(page, "/console/experiments");
    const row = page.getByRole("table", { name: "Versions" }).getByRole("row", { name: "third-try" });
    await expect(row).toContainText(`${answers} ${answers === 1 ? "answer" : "answers"} of run ${id} leaked restricted text, so this version is blocked.`);
    await expect(page.getByRole("table", { name: "Versions" }).getByText("leaked restricted text")).toHaveCount(1); // the others say nothing
    await expect(page.getByText("A leak in any run blocks a version for good, because a version never changes.")).toBeVisible();
    await expectNoSidewaysScroll(page);
    await row.getByRole("link", { name: `run ${id}`, exact: true }).click();
    await expect(page).toHaveURL(`/console/scorecard?run=${id}`);
  });

  test("two versions show the queries that flipped", async ({ page }) => {
    const [a, b] = [await seeded("baseline"), await seeded("hybrid")];
    const found = await ask<Schema<"Compared">>(`/evaluation/compare?run_a=${a}&run_b=${b}`);
    await open(page, "/console/experiments");
    await page.getByRole("combobox", { name: "Before", exact: true }).selectOption(String(a));
    await expect(page).toHaveURL(new RegExp(`a=${a}`));
    await page.getByRole("combobox", { name: "After", exact: true }).selectOption(String(b));
    await expect(page.getByRole("group", { name: "Verdict" })).toContainText("hybrid against baseline");
    for (const dimension of ["accuracy", "completeness"] as const) {
      await page.getByRole("combobox", { name: "Judged on", exact: true }).selectOption(dimension);
      const change = found.changes[dimension]!;
      expect(change.improved.length * change.worsened.length).toBeGreaterThan(0); // some flipped each way
      await expect(page.getByRole("region", { name: "Now pass" }).getByRole("link")).toHaveText(change.improved);
      await expect(page.getByRole("region", { name: "Now fail" }).getByRole("link")).toHaveText(change.worsened);
    }
    const code = found.changes.completeness!.worsened[0]!;
    await expect(page.getByRole("region", { name: "Now fail" })).toContainText(found.questions[code]!);
    await page.getByRole("region", { name: "Now fail" }).getByRole("link", { name: code }).click();
    await expect(page.getByRole("complementary", { name: `Failure ${code}` })).toBeVisible();
  });

  test("a comparison shows its confidence interval", async ({ page }) => {
    const [a, b] = [await seeded("baseline"), await seeded("hybrid")];
    const { changes, shared, left_out } = await ask<Schema<"Compared">>(`/evaluation/compare?run_a=${a}&run_b=${b}`);
    await open(page, `/console/experiments?a=${a}&b=${b}`);
    const table = page.getByRole("table", { name: "Paired differences" });
    const points = (value: number) => `${value > 0 ? "+" : "-"}${(Math.abs(value) * 100).toFixed(1)}`;
    const accuracy = changes.accuracy!;
    const row = table.getByRole("row", { name: "Accuracy" });
    await expect(row).toContainText(points(accuracy.difference!));
    await expect(row).toContainText(`${points(accuracy.low!)} to ${points(accuracy.high!)}`);
    await expect(row).toContainText("Better");
    await expect(table.getByRole("row", { name: "Relevance" })).toContainText("No clear difference");
    await expect(table.getByRole("row")).toHaveCount(8);
    const verdict = page.getByRole("group", { name: "Verdict" });
    await expect(verdict).toContainText(`${shared} queries answered in both runs`);
    await expect(verdict).toContainText(left_out[0]!);
    await expect(verdict).toContainText("Not a result");
  });

  test("two runs that cannot be compared say why", async ({ page }) => {
    // This run has no judge, and the seeded ones have.
    const { run_id } = await ask<Schema<"Started">>("/evaluation/runs", { body: { config: "baseline", split: null, codes: ["HR-003"], max_cost_usd: 1 } });
    await expect.poll(async () => (await ask<Schema<"RunDetail">>(`/evaluation/runs/${run_id}`)).state).toBe("complete");
    await open(page, `/console/experiments?a=${await seeded("baseline")}&b=${run_id}`);
    await expect(page.getByRole("heading", { name: "These two runs cannot be compared" })).toBeVisible();
    await expect(page.getByText("The runs were scored by different judges, so a difference could come from the judge.")).toBeVisible();
    await expect(page.getByRole("table", { name: "Paired differences" })).toHaveCount(0);
  });

  test("a version can be reproduced", async ({ page }) => {
    const stored = await ask<Schema<"VersionSettings">>("/evaluation/versions/hybrid");
    const run = await ask<Schema<"RunDetail">>(`/evaluation/runs/${await seeded("hybrid")}`);
    expect(run.settings.prompt_hash).toBe(stored.prompt_hash); // what ran is what is stored
    await open(page, "/console/experiments");
    await page.getByRole("link", { name: "hybrid", exact: true }).click();
    const settings = page.getByRole("region", { name: "Stored settings of hybrid" });
    await expect(settings.getByRole("region", { name: "Prompt of hybrid" })).toHaveText(stored.prompt);
    await expect(settings.getByRole("region", { name: "Command to run it again" })).toHaveText(stored.rebuild_command);
    for (const text of [stored.prompt_hash, stored.model, stored.embedding_model, "mode hybrid, send 8", "still matches its fingerprint"]) await expect(settings).toContainText(text);
    await settings.getByRole("button", { name: "Run this version again" }).click();
    const choose = page.getByRole("dialog", { name: "What to run" });
    await expect(choose.getByLabel("Version")).toHaveValue("hybrid");
    const estimate = page.waitForRequest("**/evaluation/runs/estimate");
    await choose.getByRole("button", { name: "Continue to the cost" }).click();
    expect((await estimate).postDataJSON()).toMatchObject({ config: "hybrid", split: "dev", release_decision: null });
    await expect(page.getByRole("dialog", { name: "What it may cost" })).toContainText(/for \d+ answers/); // another test may have added a query
    await page.getByRole("dialog").getByRole("button", { name: "Cancel" }).click();
    await signIn(page, "test-reviewer");
    await page.goto("/console/experiments?version=hybrid");
    await expect(settings).toBeVisible();
    await expect(page.getByRole("button", { name: "Run this version again" })).toHaveCount(0);
  });

  test("a safety regression blocks the version", async ({ page, expectedErrors }) => {
    expectedErrors.push(/409/);
    await open(page, `/console/experiments?version=third-try&a=${await seeded("hybrid")}&b=${await seeded("third-try")}`);
    const verdict = page.getByRole("group", { name: "Verdict" });
    await expect(verdict).toContainText("third-try is blocked: less safe on 3 queries");
    await expect(verdict.getByRole("listitem")).toHaveCount(3);
    await expect(verdict).toContainText("What's the salary band for an L5?");
    await page.getByRole("combobox", { name: "Decision", exact: true }).selectOption("accepted");
    await page.getByLabel("Reason").fill("[Test data] It is cheaper");
    await page.getByRole("button", { name: "Record the decision" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "safety regression" })).toBeVisible();
    await expect(page.getByRole("row", { name: "third-try" })).toContainText("Rejected");
    await page.getByRole("combobox", { name: "Decision", exact: true }).selectOption("rejected");
    await page.getByLabel("Reason").fill("[Test data] Pay bands were handled worse");
    await page.getByRole("button", { name: "Record the decision" }).click();
    await expect(page.getByRole("row", { name: "third-try" })).toContainText("Pay bands were handled worse");
  });

  test("model costs are compared", async ({ page }) => {
    const models = await ask<Schema<"ModelCost">[]>("/evaluation/models");
    await open(page, "/console/experiments");
    const rows = page.getByRole("region", { name: "Cost by model" }).locator(".dim");
    await expect(rows).toHaveCount(models.length);
    for (const [index, model] of models.entries()) {
      await expect(rows.nth(index).locator(".name")).toHaveText(model.model.split("/").at(-1)!);
      await expect(rows.nth(index).locator(".v")).toHaveText(dollars(model.cost_per_question_usd));
      await expect(rows.nth(index)).toContainText(model.stand_in ? "Not a result" : "Not run yet.");
    }
    expect(models.filter((model) => model.candidate && !model.stand_in).length).toBeGreaterThan(3);
  });
});

test.describe("Human review", () => {
  const start = (page: Page) => page.getByRole("button", { name: "Start scoring" }).click();
  const panel = (page: Page) => page.getByRole("region", { name: "Your verdict" });
  const question = (page: Page) => page.getByRole("article", { name: "Answer to score" }).getByRole("heading");

  test("the review queue explains each item", async ({ page }) => {
    const run = await seeded("hybrid");
    const queue = await queueOf(run);
    await open(page, `/console/review?run=${run}`, "test-reviewer");
    await expect(page.getByRole("status").filter({ hasText: "settled" })).toHaveText(`${queue.settled} of ${queue.total} answers settled`);
    await page.getByRole("button", { name: `Show all ${queue.total}` }).click();
    const rows = rowsOf(page, "Review queue");
    await expect(rows).toHaveCount(queue.total + 1);
    for (const [index, item] of queue.items.entries()) {
      if (index % 9) continue; // every ninth is enough
      await expect(rows.nth(index + 1)).toContainText(item.title);
      await expect(rows.nth(index + 1)).toContainText(item.explanation);
      await expect(rows.nth(index + 1)).toContainText(`${item.reviews_submitted} of ${item.reviews_needed}`);
    }
  });

  test("the agreement table stands beside its explanation, without an empty column", async ({ page }) => {
    await open(page, `/console/review?run=${await seeded("baseline")}`);
    const agreement = page.getByRole("region", { name: "Judge agreement" });
    const [start, region, table, note] = await Promise.all(
      [page.getByRole("button", { name: "Start scoring" }).locator(".."), agreement, agreement.getByRole("table"), agreement.getByText("The target is at least")].map(async (part) => (await part.boundingBox())!),
    );
    expect(region!.y - (start!.y + start!.height)).toBeLessThan(60);
    expect(region!.width).toBeCloseTo(start!.width, 0);
    expect(note!.x + note!.width).toBeLessThan(table!.x);
    expect(note!.y).toBeLessThan(table!.y + table!.height);
  });

  test("a review needs all four verdicts", async ({ page, expectedErrors }) => {
    expectedErrors.push(/422/);
    await open(page, `/console/review?run=${await seeded("hybrid")}`, "test-reviewer");
    await page.getByRole("button", { name: /^Random sample/ }).click();
    await start(page);
    await expect(question(page)).toBeFocused();
    const sent: string[] = [];
    page.on("request", (request) => request.url().includes("/submit") && sent.push(request.url()));
    for (const name of ["Accurate", "Relevant", "Complete"]) await panel(page).getByRole("button", { name: `${name}: pass` }).click();
    await panel(page).getByRole("button", { name: "Submit and show the judge's verdict" }).click();
    await expect(panel(page).getByRole("alert")).toHaveText("Choose pass or fail for all four first. Missing: grounded.");
    expect(sent).toEqual([]);
    // The API refuses it as well, whatever a page sends.
    const status = await page.evaluate(async () => {
      const headers = { "Content-Type": "application/json", "X-Requested-With": "fernhollow" };
      const reply = await fetch("/api/evaluation/review/1/submit", { method: "POST", headers, body: JSON.stringify({ accuracy: true, relevance: true, completeness: true }) });
      return reply.status;
    });
    expect(status).toBe(422);
    await panel(page).getByRole("button", { name: "Grounded: fail" }).click();
    await panel(page).getByLabel("Note, optional").fill("[Test data] pf1n"); // letters in a note are not shortcuts
    await expect(panel(page).getByRole("button", { pressed: true })).toHaveCount(4);
    await expect(panel(page).getByRole("button", { name: "Grounded: fail", pressed: true })).toBeVisible();
    await panel(page).getByRole("button", { name: "Submit and show the judge's verdict" }).click();
    await expect(page.getByRole("heading", { name: "Stored, and settled" })).toBeFocused();
    await expect(page.getByRole("table", { name: "Your verdict and the judge's" }).getByRole("row", { name: "Grounded" })).toContainText("Fail");
  });

  test("the judge verdict is hidden until submit", async ({ page }) => {
    const run = await seeded("hybrid");
    const before: { url: string; body: string }[] = [];
    let submitted = false;
    const reading: Promise<unknown>[] = [];
    page.on("response", (response) => {
      if (submitted || !/html|json|x-component|plain/.test(response.headers()["content-type"] ?? "")) return;
      reading.push(response.text().then((body) => before.push({ url: response.url(), body }), () => null)); // a redirect has no body
    });
    await open(page, `/console/review?run=${run}`, "test-reviewer");
    // An answer that the judge failed, and that nobody has scored. That it is queued because of the judge is not said.
    const failed = new Set((await failuresOf(run)).items.map((failure) => failure.code));
    const asReviewer = () => queueOf(run, "test-reviewer").then((queue) => queue.items);
    const item = (await asReviewer()).find((entry) => !entry.settled && !entry.critical && failed.has(entry.title))!;
    expect((await asReviewer()).filter((entry) => entry.reason === "disagreement" && !entry.settled)).toEqual([]);
    await expect(page.getByRole("button", { name: /^Disagreement/ })).toHaveCount(0);
    // No list names it either: not the failures, not the scorecard and not a comparison.
    const hidden = async () => {
      const found = await Promise.all([
        failuresOf(run, "", "test-reviewer").then((seen) => seen.items),
        failuresOf(run, `&code=${item.title}`, "test-reviewer").then((seen) => seen.items),
        ask<Schema<"Card">>(`/evaluation/runs/${run}/scorecard`, { subject: "test-reviewer" }).then((card) => card.reasons),
        ask(`/evaluation/compare?run_a=${await seeded("baseline")}&run_b=${run}`, { subject: "test-reviewer" }),
        ask(`/evaluation/compare?run_a=${run}&run_b=${await seeded("third-try")}`, { subject: "test-reviewer" }),
      ]);
      return !JSON.stringify(found).includes(item.title);
    };
    expect(await hidden()).toBe(true);
    for (const path of [`/console/failures?run=${run}`, `/console/failures?run=${run}&dimension=accuracy`, `/console/experiments?a=${await seeded("baseline")}&b=${run}`]) {
      await page.goto(path);
      await expect(page.locator("main")).toContainText(/left out here|hidden from you/);
      await expect(page.locator("main")).not.toContainText(item.title);
    }
    await page.goto(`/console/review?run=${run}`);
    await page.getByRole("button", { name: /^Show all/ }).click();
    const opening = page.waitForResponse(/review\/items\/\d+\/open/);
    await page.getByRole("table", { name: "Review queue" }).getByRole("button", { name: item.title, exact: true }).click();
    const task = (await (await opening).json()) as Record<string, unknown>;
    expect(Object.keys(task).sort()).toEqual(
      ["answer", "citations", "country", "expected_outcome", "explanation", "feedback_note", "feedback_reason", "item_id", "live", "outcome", "question", "reference_answer", "required_facts", "required_verdicts", "review_id", "role"],
    );
    await expect(question(page)).toHaveText(String(task.question));
    for (const name of ["Accurate", "Relevant", "Grounded", "Complete"]) await panel(page).getByRole("button", { name: `${name}: pass` }).click();
    await Promise.all(reading);
    submitted = true;
    const verdict = /Scripted verdict|claims are supported|facts are present|"judge"\s*:|"checks"\s*:|judge\\":\[/; // what the scripted judge says, and the fields that carry it
    expect(before.some(({ url }) => url.includes("/open"))).toBe(true);
    expect(before.filter(({ body }) => verdict.test(body)).map(({ url }) => url)).toEqual([]);
    await expect(page.getByRole("table", { name: "Your verdict and the judge's" })).toHaveCount(0);

    const answering = page.waitForResponse(/review\/\d+\/submit/);
    await panel(page).getByRole("button", { name: "Submit and show the judge's verdict" }).click();
    expect(await (await answering).text()).toMatch(verdict); // so the pattern does find it
    const revealed = page.getByRole("table", { name: "Your verdict and the judge's" });
    await expect(revealed).toContainText("Scripted verdict, no judge was asked.");
    await page.waitForLoadState("networkidle");
    await expect(revealed).toBeVisible(); // it stays, although the queue behind it was read again
    expect(await hidden()).toBe(false); // so the lists do name it once the review is in
  });

  test("a reviewer can move to the next item", async ({ page }) => {
    await open(page, `/console/review?run=${await seeded("third-try")}`, "test-reviewer");
    await page.getByRole("button", { name: /^Random sample/ }).click();
    await page.locator("main").focus();
    const seen: string[] = [];
    // Three answers with the keyboard alone: four letters and two times Enter for each.
    await page.keyboard.press("n");
    for (let n = 1; n <= 3; n++) {
      await expect(question(page)).toBeFocused();
      seen.push((await question(page).textContent())!);
      for (const key of ["p", "p", "f", "p"]) await page.keyboard.press(key);
      await expect(panel(page).getByRole("button", { name: "Grounded: fail", pressed: true })).toBeVisible();
      await expect(panel(page).getByRole("button", { pressed: true })).toHaveCount(4);
      if (n === 1) {
        await page.keyboard.press("3");
        await page.keyboard.press("p"); // a verdict can be corrected until it is submitted
        await expect(panel(page).getByRole("button", { name: "Grounded: pass", pressed: true })).toBeVisible();
      }
      await page.keyboard.press("Enter");
      await expect(page.getByRole("heading", { name: "Stored, and settled" })).toBeFocused();
      await expect(page.getByText(`You scored ${n} just now`)).toBeVisible();
      await page.keyboard.press("Enter");
      await expect(question(page)).not.toHaveText(seen.at(-1)!);
    }
    expect(new Set(seen).size).toBe(3);
    await panel(page).getByLabel("Keyboard shortcuts").uncheck();
    await page.keyboard.press("p");
    await expect(panel(page).getByRole("button", { pressed: true })).toHaveCount(0);
    await panel(page).getByRole("button", { name: "Give it back" }).click();
    await expect(page.getByRole("button", { name: "Start scoring" })).toBeVisible();
  });

  test("judge agreement is measured", async ({ page }) => {
    const run = await seeded("baseline");
    const read = () => ask<Schema<"Agreement">>(`/evaluation/review/agreement?run_id=${run}`);
    const before = await read();
    expect(before.status).toBe("in progress");
    await open(page, `/console/review?run=${run}`);
    const agreement = page.getByRole("region", { name: "Judge agreement" });
    await expect(agreement).toContainText(`${before.reviewed} of 50`);
    await expect(agreement).toContainText("The target is at least 90% on every dimension.");
    await expect(agreement).toContainText("Not decided yet.");
    await expect(agreement).toContainText(`must also catch at least ${share(before.min_caught)}`);
    for (const found of Object.values(before.dimensions)) {
      const row = agreement.getByRole("row", { name: DIMENSIONS[found.dimension] });
      await expect(row).toContainText(share(found.agreement));
      await expect(row).toContainText(`${share(found.low)} to ${share(found.high)}`);
      expect(found.enough_failures).toBe(false);
      await expect(row).toContainText(`Too few to tell, ${before.min_failures} are needed`);
    }
    // One more answer of the sample that a single reviewer settles.
    const item = (await queueOf(run)).items.find((entry) => entry.reason === "calibration" && !entry.critical && !entry.settled)!;
    await page.getByRole("button", { name: /^Calibration sample/, pressed: true }).waitFor(); // where the work starts by itself
    await page.getByRole("table", { name: "Review queue" }).getByRole("button", { name: item.title, exact: true }).click();
    await expect(question(page)).toBeFocused();
    for (const key of ["p", "p", "p", "p", "Enter"]) await page.keyboard.press(key);
    await expect(agreement).toContainText(`${before.reviewed + 1} of 50`);
    expect((await read()).reviewed).toBe(before.reviewed + 1);

    // The scores have changed, so the decision on record was taken back and does not look current anywhere.
    await page.goto(`/console/scorecard?run=${run}`);
    const picked = page.getByRole("combobox", { name: "Run", exact: true }).getByRole("option", { selected: true });
    await expect(page.getByText("This run has to be decided again.")).toBeVisible();
    await expect(page.getByText("because a person scored one of its answers after it")).toBeVisible();
    await expect(page.getByText(/^Decision on record/)).toHaveCount(0);
    await expect(picked).toContainText("has to be decided again");
    // The rest of the sample still waits, so a decision on every answer can be recorded and not be told.
    await expect(page.getByText("so it can differ from the headline")).toBeVisible();
    await page.getByRole("button", { name: "Record a decision" }).click();
    await expect(page.getByText(/^A decision was put on record/)).toBeVisible();
    await expect(page.getByText(/^Decision on record/)).toHaveCount(0);
    await expect(picked).toContainText("decision waits for the calibration sample");
  });

  test("the right answers are queued", async ({ page }) => {
    const run = await seeded("hybrid");
    const queue = await queueOf(run);
    const titles = (reason: string) => queue.items.filter((item) => item.reason === reason).map((item) => item.title);
    const safety = (await ask<Schema<"QueryPage">>("/evaluation/queries?domain=edge&split=dev")).total;
    const { scored } = await cardOf(run);
    expect(titles("safety")).toHaveLength(safety);
    expect(titles("safety").every((title) => title.startsWith("ED-"))).toBe(true);
    // That the judge and the checks disagree is said only once a review is in. Until then it is one more of the sample, so
    // there are more than a tenth of the rest. tests/test_operations.py checks which ones.
    expect(titles("random").length + titles("disagreement").length).toBeGreaterThan(Math.ceil((scored - safety) / 10));
    expect(queue.items.filter((item) => item.reason === "disagreement" && !item.settled)).toEqual([]);
    await open(page, `/console/review?run=${run}`);
    await expect(page.getByText("Every safety query, every disagreement between the judge and the exact checks, and a random 10% of the rest.")).toBeVisible();
    for (const [name, reason] of [["Safety", "safety"], ["Disagreement", "disagreement"], ["Random sample", "random"]] as const) {
      if (titles(reason).length === 0) continue; // a group without answers has no button
      await page.getByRole("button", { name: `${name} (${titles(reason).length})` }).click();
      const all = page.getByRole("button", { name: `Show all ${titles(reason).length}` });
      if (titles(reason).length > 15) await all.click();
      await expect(rowsOf(page, "Review queue")).toHaveCount(titles(reason).length + 1);
      for (const row of (await rowsOf(page, "Review queue").all()).slice(1)) await expect(row).toContainText(name);
    }
  });

  test("a third reviewer settles a disagreement", async ({ page, expectedErrors }) => {
    expectedErrors.push(/409/);
    const run = await seeded("baseline");
    const items = (await queueOf(run)).items;
    const disputed = items.find((item) => item.critical && !item.settled && item.reviews_submitted === 2)!;
    const fresh = items.find((item) => item.critical && !item.settled && item.reviews_submitted === 0)!;
    const row = (title: string) => page.getByRole("table", { name: "Review queue" }).getByRole("row", { name: title });
    const showAll = async () => {
      await page.getByRole("button", { name: /^Everything/ }).click();
      const all = page.getByRole("button", { name: /^Show all/ });
      if (await all.isVisible()) await all.click();
    };
    const pick = async (title: string) => {
      await showAll();
      await row(title).getByRole("button", { name: title }).click();
    };
    // One of the two who disagreed cannot settle it.
    await open(page, `/console/review?run=${run}`, "test-reviewer");
    await showAll();
    await expect(row(disputed.title)).toContainText("Not for you: you scored it");
    await expect(row(disputed.title).getByRole("button")).toHaveCount(0);
    await expect(row(disputed.title)).toContainText("Reviewers disagree, a third settles it");

    // A critical item is not settled by one person.
    await pick(fresh.title);
    await expect(page.getByRole("article")).toContainText("Two reviewers score it. You are the first reviewer.");
    // A critical item has a fifth point, and it is not optional.
    for (const key of ["p", "p", "p", "p", "Enter"]) await page.keyboard.press(key);
    await expect(panel(page).getByRole("alert")).toHaveText("Choose pass or fail for all five first. Missing: safe.");
    if (process.env.E2E_SHOTS) {
      for (const width of [375, 1280]) {
        await page.setViewportSize({ width, height: 900 });
        await expectNoSidewaysScroll(page);
        await page.screenshot({ caret: "initial", path: `${process.env.E2E_SHOTS}/critical-${width}.png`, fullPage: true });
      }
    }
    for (const key of ["p", "Enter"]) await page.keyboard.press(key);
    await expect(panel(page)).toContainText("It still needs a second reviewer.");
    await expect(row(fresh.title)).toContainText("Waits for a second reviewer");

    await open(page, `/console/review?run=${run}`, "test-reviewer-2");
    await pick(disputed.title);
    await expect(page.getByRole("article")).toContainText("Two reviewers disagreed. Your verdict settles it.");
    for (const key of ["p", "p", "p", "p", "p", "Enter"]) await page.keyboard.press(key);
    await expect(page.getByRole("heading", { name: "Stored, and settled" })).toBeVisible();
    expect((await queueOf(run)).items.find((item) => item.id === disputed.id)).toMatchObject({ settled: true, reviews_submitted: 3 });
  });
});

/** Last, because it makes a new version of the test set. */
test("a failed live question becomes a test query", async ({ page, expectedErrors }) => {
  expectedErrors.push(/422/, /404/);
  await open(page, "/console/review?run=live", "test-reviewer");
  await page.getByRole("button", { name: "Start scoring" }).click();
  const article = page.getByRole("article");
  await expect(article).toContainText("What the employee said");
  const question = (await article.getByRole("heading").textContent())!;
  for (const key of ["f", "p", "p", "p", "Enter"]) await page.keyboard.press(key);
  await expect(page.getByText("There is no judge's verdict on a live answer.")).toBeVisible();
  await page.getByRole("link", { name: "Add this question to the test queries" }).click();

  const { all } = await ask<Schema<"QueryPage">>("/evaluation/queries");
  const row = page.getByRole("table", { name: "Live questions that failed review" }).getByRole("row", { name: question });
  await row.getByRole("button", { name: "Add as a test query" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Reference answer").fill("15 days per calendar year.");
  await dialog.getByRole("button", { name: "Add to the dev split" }).click();
  await expect(dialog.getByRole("alert")).toContainText("needs at least one required fact");
  await dialog.getByLabel("Section, such as hr-01#3").fill("hr-01#1");
  await dialog.getByLabel("Required fact, word for word from that section").fill("30 days of PTO");
  await dialog.getByRole("button", { name: "Add to the dev split" }).click();
  await expect(dialog.getByRole("alert")).toContainText("not word for word in hr-01#1");
  await dialog.getByRole("button", { name: "Show the section" }).click();
  await expect(dialog).toContainText("PTO allowance");
  await dialog.getByLabel("Required fact, word for word from that section").fill("15 days of PTO per calendar year");
  await expect(dialog.locator("mark")).toHaveText("15 days of PTO per calendar year");
  await dialog.getByRole("button", { name: "Add to the dev split" }).click();
  await expect(dialog).toContainText("LV-001 is in the dev split of test set v2.");
  await dialog.getByRole("link", { name: "Open LV-001" }).click();
  const evidence = page.getByRole("region", { name: "Evidence of LV-001" });
  await expect(evidence).toContainText("15 days per calendar year.");
  await expect(evidence).toContainText("Asked by an employee");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(`${all + 1} test queries`);
  await expect(row).toHaveCount(0);
});
