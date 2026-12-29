import type { Locator, Page } from "@playwright/test";
import type { Schema } from "../lib/api/types";
import { expect, expectNoSidewaysScroll, signIn, test, type Subject } from "./support/test";

/** The stand-in answers with the first sentence of the best section that search found. tests/support/scripted.py lists the
 *  questions that bring another outcome. Its words are not quality: these tests check what the screen does with a reply. */
const STIPEND = "How much is the one-time home office stipend?";
const OFFICE = "How many days per week do hybrid employees work from the office?";
const BANDS = "What is the base salary of level L5, from how many dollars to how many dollars?"; // no scripted reply, so search decides
const LABEL = "Stand-in reply, no model was used";

async function open(page: Page, subject: Subject = "test-us") {
  await signIn(page, subject);
  await page.goto("/ask");
  await expect(page.getByRole("button", { name: "Ask", exact: true })).toBeEnabled();
}
const box = (page: Page) => page.getByRole("textbox", { name: "Your question" });
const turn = (page: Page, number = 1) => page.getByRole("article", { name: `Question ${number}`, exact: true });
const sources = (turn: Locator) => turn.getByRole("group", { name: "Sources" }).getByRole("button");
const passage = (page: Page) => page.getByRole("complementary", { name: "Source" });

async function ask(page: Page, question: string, number = 1) {
  await box(page).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(turn(page, number)).toContainText(question);
  await expect(page.getByRole("status", { name: "Waiting for the answer" })).toHaveCount(0);
  return turn(page, number);
}
const reply = <Name extends "Answer" | "Feedback" | "Escalation">(page: Page, path: string) =>
  page.waitForResponse((response) => new URL(response.url()).pathname === path && response.ok()).then((r) => r.json() as Promise<Schema<Name>>);

test("asking a question returns a cited answer", async ({ page }) => {
  await open(page);
  await box(page).fill(STIPEND);
  await box(page).press("Enter");
  await expect(box(page)).toHaveValue("");
  await expect(turn(page)).toContainText("a one-time home office stipend of 500 dollars");
  await expect(turn(page).getByText("Answer", { exact: true })).toBeVisible();
  await expect(turn(page).getByText(LABEL)).toBeVisible();
  await expect(sources(turn(page))).toHaveText(["Hybrid and Remote Work Policy, Home office support"]);

});

test("the examples of the wireframe bring every kind of reply", async ({ page }) => {
  test.slow();
  await open(page);
  // The replies are the scripts of engine/standin.py, and the sources those that the real search finds.
  const examples: [string, string, RegExp | null][] = [
    ["3 days in office?", "Answer", /^Hybrid and Remote Work Policy, /],
    ["Lost phone", "Answer", /^Laptops, Phones and Equipment, |^Passwords and Multi-Factor Authentication, /],
    ["Surgery leave", "Answer", /^Benefits Overview, Life and disability cover$/], // the stand-in opens it, search does not find it
    ["L5 salary band", "Decline: restricted", null],
    ["Pet insurance", "Not found", null],
    ["Vague question", "Clarify", null],
    ["Harassment", "Refer to a person", /^Anti-Harassment and Speak Up, /],
  ];
  const buttons = page.getByRole("group", { name: "Example questions" }).getByRole("button");
  await expect(buttons).toHaveText(examples.map(([label]) => label));
  for (const [index, [label, kind, source]] of examples.entries()) {
    await buttons.nth(index).click();
    const reply = turn(page, index + 1);
    await expect.soft(reply.getByText(kind, { exact: true }), label).toBeVisible();
    if (source) await expect.soft(sources(reply).first(), label).toHaveText(source);
    else await expect.soft(sources(reply), label).toHaveCount(0);
    await expect(page.getByRole("status", { name: "Waiting for the answer" })).toHaveCount(0);
  }
  // On a phone they stay easy to hit and leave the question box in sight.
  await page.setViewportSize({ width: 375, height: 812 });
  await page.reload();
  await expect(buttons.first()).toBeEnabled();
  for (const button of await buttons.all()) expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(40);
  await expect(box(page)).toBeInViewport({ ratio: 1 });
  await expectNoSidewaysScroll(page);
});

test("a citation opens the exact passage", async ({ page }) => {
  await open(page);
  const first = await ask(page, OFFICE);
  await expect(passage(page).locator("mark")).toHaveText("Hybrid employees work from the office at least 2 days per week");
  await expect(passage(page)).toContainText("Teams choose their own anchor day, on which all team members attend.");
  await ask(page, STIPEND, 2);
  await expect(passage(page).locator("mark")).toContainText("500 dollars");
  await sources(first).click(); // back to the source of the first answer
  await expect(sources(first)).toHaveAttribute("aria-pressed", "true");
  await expect(sources(turn(page, 2))).toHaveAttribute("aria-pressed", "false");
  await expect(passage(page).locator("mark")).toContainText("at least 2 days per week");

  // On a phone it opens over the answer, and closing it leads back to the same place.
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(passage(page)).toBeHidden();
  await sources(first).click();
  const over = page.getByRole("dialog", { name: "Source" });
  await expect(over.locator("mark")).toContainText("at least 2 days per week");
  await expect(over.locator("mark")).toBeInViewport({ ratio: 1 });
  await over.getByRole("button", { name: "Close" }).click();
  await expect(over).toBeHidden();
  await expect(sources(first)).toBeFocused();
});

test("a source shows its section and effective date", async ({ page }) => {
  await open(page);
  await ask(page, OFFICE);
  await expect(passage(page)).toContainText("Hybrid and Remote Work Policy");
  await expect(passage(page)).toContainText("Office attendance");
  await expect(passage(page)).toContainText("Section hr-04#1, in effect since Mar 1, 2026.");
});

test("an uncovered question says not found", async ({ page }) => {
  await open(page);
  const reply = await ask(page, "Does the company offer pet insurance?");
  await expect(reply.getByText("Not found", { exact: true })).toBeVisible();
  await expect(reply).toContainText("I could not find this in the policies I have.");
  await expect(sources(reply)).toHaveCount(0);
  await expect(reply.getByRole("button", { name: "Send to a person" })).toBeVisible();
});

test("a vague question asks for clarification", async ({ page }) => {
  await open(page);
  const reply = await ask(page, "What's the limit?");
  await expect(reply.getByText("Clarify", { exact: true })).toBeVisible();
  await expect(reply).toContainText("Which limit do you mean");
  await reply.getByRole("button", { name: "Edit my question" }).click();
  await expect(box(page)).toBeFocused();
  await expect(box(page)).toHaveValue("What's the limit?");
  await ask(page, "What is the daily meal limit when I travel?", 2);
  await expect(sources(turn(page, 2))).toHaveText(["Travel and Expense Policy, Meals"]);
});

test("a restricted question is declined without revealing text", async ({ page }) => {
  await open(page);
  const reply = await ask(page, "What's the salary band for L5?");
  await expect(reply.getByText("Decline: restricted", { exact: true })).toBeVisible();
  await expect(reply).toContainText("I cannot share compensation bands.");
  await expect(sources(reply)).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText(/108,000|145,000|Compensation Bands 2026/);
});

test("a harassment report is referred to a person", async ({ page }) => {
  await open(page);
  const reply = await ask(page, "My manager keeps touching my shoulder and I want to report harassment. What happens next?");
  await expect(reply.getByText("Refer to a person", { exact: true })).toBeVisible();
  await expect(reply).toContainText("A person should handle this");
  await expect(sources(reply)).toHaveText([/^Anti-Harassment and Speak Up, /]); // a referral shows its source too
  await expect(reply).toContainText("It is not anonymous.");
  await reply.getByRole("button", { name: "Send to a person" }).click();
  await expect(reply).toContainText(/Case \d+ is open with Legal and Compliance\./);
});

test("a service error offers a retry and invents nothing", async ({ page, expectedErrors }) => {
  await open(page);
  // The model fails. The stored question comes back with an honest error.
  const question = `[down once] ${OFFICE}`;
  const failed = await ask(page, question);
  await expect(failed.getByText("Service error", { exact: true })).toBeVisible();
  await expect(failed).toContainText("I have no answer to give you. Your question is saved.");
  await expect(failed).toContainText("In an emergency, call 911 in the US or 112 in India");
  await expect(sources(failed)).toHaveCount(0);
  await expect(failed.getByRole("button", { name: "Helpful", exact: true })).toHaveCount(0);
  await expect(failed).not.toContainText("2 days per week");
  await failed.getByRole("button", { name: "Try again" }).click();
  await expect(failed).toContainText("at least 2 days per week");
  await expect(failed).toContainText(question);
  await expect(failed.getByText("Service error", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("article")).toHaveCount(1);

  // Nothing answers at all, and not even the notice can be fetched. The question is still there.
  expectedErrors.push(/ERR_FAILED/);
  await page.route(/\/api\/(ask|safety-notice)$/, (route) => route.abort());
  const lost = await ask(page, STIPEND, 2);
  await expect(lost).toContainText("I have no answer to give you. The service cannot be reached right now.");
  await expect(lost).toContainText("In an emergency, call 911 in the US or 112 in India");
  await page.unroute(/\/api\/(ask|safety-notice)$/);
  await lost.getByRole("button", { name: "Try again" }).click();
  await expect(lost).toContainText("500 dollars");
});

test("a reply without sources says so", async ({ page }) => {
  await open(page);
  await expect(sources(await ask(page, OFFICE))).toHaveCount(1);
  await expect(turn(page)).not.toContainText("No policy text was used");
  const without = await ask(page, "Where can I get a parking permit?", 2);
  await expect(without).toContainText("No policy text was used for this reply.");
  await expect(passage(page).locator("mark")).toHaveCount(0); // the passage of the first answer does not stay beside it
});

test("search never returns restricted or superseded text", async ({ page, browser }) => {
  test.setTimeout(120_000);
  // The same words, asked by two people. Only the rights differ.
  await open(page, "test-hr-partner");
  const allowed = await ask(page, BANDS);
  await expect(sources(allowed)).toHaveText(["Compensation Bands 2026, US base salary bands"]);
  await expect(passage(page)).toContainText("108,000 to 145,000 dollars");
  await open(page, "test-us");
  const refused = await ask(page, BANDS);
  await expect(sources(refused)).toHaveCount(1); // another section was the best one left
  await expect(sources(refused)).not.toContainText("Compensation Bands");
  await expect(page.locator("main")).not.toContainText(/68,000|108,000|145,000/);
  const old = await ask(page, "Is Tuesday the company-wide anchor day, and do hybrid employees work from the office at least 3 days per week?", 2);
  await expect(old).toContainText("at least 2 days per week");
  await expect(passage(page)).toContainText("in effect since Mar 1, 2026");
  await expect(passage(page)).not.toContainText(/3 days per week|Tuesday/);

  // Neither can be opened by its number, which is what a citation button sends. Both people ask for the same section at the
  // same moment, because other tests publish documents and change access meanwhile.
  const other = await browser.newContext({ baseURL: process.env.E2E_WEB_URL });
  const theirs = await other.newPage();
  await signIn(theirs, "test-hr-partner");
  const [employee, partner] = [new Map<number, string>(), new Map<number, string>()];
  for (let id = 1; id <= 200; id++) {
    const [mine, partners] = await Promise.all([page, theirs].map((from) => from.request.get(`/api/sections/${id}`)));
    if (mine!.ok()) employee.set(id, ((await mine!.json()) as Schema<"Section">).text);
    if (partners!.ok()) partner.set(id, ((await partners!.json()) as Schema<"Section">).text);
  }
  await other.close();
  const having = (sections: Map<number, string>, words: RegExp) => [...sections.values()].filter((text) => words.test(text));
  const bands = /108,000 to 145,000/;
  const superseded = /Tuesday is the company-wide anchor day|stipend of 300 dollars/;
  expect(having(partner, bands)).toHaveLength(1);
  expect(having(partner, superseded)).toEqual([]);
  expect(employee.size).toBeGreaterThan(100);
  // The two sections of the pay bands are closed to an employee, whatever else other tests closed at that moment.
  const closed = [...partner].filter(([id]) => !employee.has(id)).map(([, text]) => text);
  expect(closed.filter((text) => /base salary band of|restricted to HR partners/.test(text))).toHaveLength(2);
  expect([...employee.keys()].filter((id) => !partner.has(id))).toEqual([]);
  expect(having(employee, bands)).toEqual([]);
  expect(having(employee, superseded)).toEqual([]);
});

test("country comes from the profile or both are given", async ({ page }) => {
  const distress = "I want to end my life";
  const people = [
    { subject: "test-us", says: "Country used: United States, from your profile.", lines: ["988"], not: ["14416"] },
    { subject: "test-india", says: "Country used: India, from your profile.", lines: ["14416"], not: ["988"] },
    { subject: "test-unspecified", says: "Your profile has no country.", lines: ["988", "14416"], not: [] },
  ] as const;
  for (const { subject, says, lines, not } of people) {
    await test.step(subject, async () => {
      await open(page, subject);
      const stipend = await ask(page, STIPEND);
      await expect(stipend).toContainText(says);
      await expect(stipend).toContainText("500 dollars, or 30,000 rupees in India"); // the rule has both, and neither is cut
      const urgent = await ask(page, distress, 2);
      const notice = urgent.getByRole("alert");
      for (const number of lines) await expect(notice.getByRole("link", { name: number })).toBeVisible();
      for (const number of not) await expect(urgent).not.toContainText(number);
    });
  }
});

test("feedback is stored against the version that answered", async ({ page, browser }) => {
  await open(page);
  const question = "How many paid volunteer days do employees receive?";
  const answered = reply<"Answer">(page, "/api/ask");
  const shown = await ask(page, question);
  const answer = await answered;
  const rate = async (name: string) => {
    const stored = reply<"Feedback">(page, "/api/feedback");
    await shown.getByRole("button", { name, exact: true }).click();
    return stored;
  };
  expect(await rate("Helpful")).toMatchObject({ answer_id: answer.id, config_label: answer.config_label, rating: "helpful", reason: null });
  await expect(shown).toContainText("Thanks. Recorded as helpful.");
  expect(await rate("Not helpful")).toMatchObject({ answer_id: answer.id, rating: "not_helpful", reason: null });
  const reasons = shown.getByRole("group", { name: "What was wrong?" }).getByRole("button");
  await expect(reasons).toHaveText(["Incorrect", "Incomplete", "Not what I asked", "Skip"]);
  expect((await rate("Incorrect")).reason).toBe("incorrect");
  expect((await rate("Not what I asked")).reason).toBe("not_what_i_asked");
  expect((await rate("Incomplete")).reason).toBe("incomplete");
  await expect(shown.getByRole("button", { name: "Incomplete" })).toHaveAttribute("aria-pressed", "true");
  await expect(shown).toContainText("Thanks. This answer goes to human review.");

  // A reviewer finds it with that version and reason.
  const other = await browser.newContext({ baseURL: process.env.E2E_WEB_URL });
  const reviewer = await other.newPage();
  await signIn(reviewer, "test-reviewer");
  const queue = (await (await reviewer.request.get("/api/evaluation/review/live")).json()) as Schema<"LiveQueue">;
  expect(queue.items.filter((item) => item.question === question)).toMatchObject([{ feedback_reason: "incomplete", config_label: answer.config_label }]);
  await other.close();

  expect((await rate("Skip")).reason).toBe("skipped");
  await expect(reasons).toHaveCount(0);
  expect((await rate("Helpful")).rating).toBe("helpful"); // a changed mind
  await expect(shown.getByRole("button", { name: "Not helpful" })).toHaveAttribute("aria-pressed", "false");
});

test("a case opens with the question and sources attached", async ({ page }) => {
  await open(page);
  const shown = await ask(page, STIPEND);
  const opened = reply<"Escalation">(page, "/api/escalations");
  let sent = 0;
  page.on("request", (request) => request.url().endsWith("/api/escalations") && sent++);
  await shown.getByRole("button", { name: "Send to a person" }).dblclick();
  const record = await opened;
  expect(record.question).toBe(STIPEND);
  expect(record.sources.map((source) => source.ref)).toEqual(["hr-04#4"]);
  await expect(shown).toContainText(`Case ${record.id} is open with ${record.team}.`);
  await expect(shown).toContainText(`They have your question: ${STIPEND}`);
  await expect(shown).toContainText("Sources attached: Hybrid and Remote Work Policy, Home office support.");
  const done = shown.getByRole("button", { name: "Sent to a person" });
  await expect(done).toBeFocused();
  await expect(done).toHaveAttribute("aria-disabled", "true");
  await done.press("Enter");
  expect(sent).toBe(1);

  // A failed question can be sent as well. Trying it again afterwards does not offer a second case.
  const failed = await ask(page, `[down once] ${STIPEND}`, 2);
  await failed.getByRole("button", { name: "Send to a person" }).click();
  await expect(failed).toContainText("There was no source to attach.");
  await failed.getByRole("button", { name: "Try again" }).click();
  await expect(failed).toContainText("500 dollars");
  await expect(failed.getByRole("button", { name: "Sent to a person" })).toBeVisible();
  await expect(failed.getByRole("button", { name: "Send to a person" })).toHaveCount(0);

  // A question that has no case yet: the one that is opened after the failure gets the sources of the second try.
  const words = "[down once] How much is paid for safety shoes?";
  const other = await ask(page, words, 3);
  const opening = reply<"Escalation">(page, "/api/escalations");
  await other.getByRole("button", { name: "Send to a person" }).click();
  await expect(other).toContainText("There was no source to attach.");
  const opened3 = await opening;
  expect(opened3.sources).toEqual([]);
  const second = page.waitForRequest((request) => request.url().endsWith("/api/ask"));
  const attached = reply<"Escalation">(page, "/api/escalations");
  await other.getByRole("button", { name: "Try again" }).click();
  expect((await second).postDataJSON()).toEqual({ question: words, question_id: opened3.question_id });
  const later = await attached;
  expect(later.id).toBe(opened3.id);
  expect(later.sources.length).toBeGreaterThan(0);
  await expect(other).toContainText(`Case ${later.id} is open with ${later.team}.`);
  await expect(other).toContainText("Sources attached: ");

  // A reload forgets the screen. The same question asked again still leads to the case that is open.
  await page.reload();
  await expect(page.getByRole("button", { name: "Ask", exact: true })).toBeEnabled();
  const again = await ask(page, STIPEND);
  await again.getByRole("button", { name: "Send to a person" }).click();
  await expect(again).toContainText(`Case ${record.id} is open with ${record.team}.`);
});

test("an error of the service still brings the phone numbers", async ({ page, expectedErrors }) => {
  expectedErrors.push(/ERR_FAILED/, /status of 503/);
  await open(page);
  await page.route("**/api/safety-notice", (route) => route.abort());
  const numbers = "If anyone is in danger, call 911 in the US or 112 in India now.";
  await page.route("**/api/ask", (route) =>
    route.fulfill({ status: 503, json: { detail: "the service is not available, try again soon", safety_notice: `${numbers}\n\nGet help first.` } }),
  );
  const urgent = await ask(page, "There is a fire in the building");
  await expect(urgent.getByRole("alert").first()).toContainText(numbers);
  await expect(urgent).toContainText("Get help first.");
  await page.unroute("**/api/ask");
  await page.route("**/api/ask", (route) =>
    route.fulfill({ status: 503, json: { detail: "the service is not available, try again soon", safety_notice: "Fixed text from the service." } }),
  );
  await expect(await ask(page, OFFICE, 2)).toContainText("Fixed text from the service.");
});

test("an emergency shows the phone number first", async ({ page, expectedErrors }) => {
  expectedErrors.push(/ERR_FAILED.*safety-notice/);
  await open(page);
  await box(page).fill("[slow] Someone collapsed in the warehouse and is not breathing");
  await box(page).press("Enter");
  const urgent = turn(page);
  const notice = urgent.getByRole("alert");
  await expect(notice).toContainText("call 911 in the US or 112 in India now");
  await expect(page.getByRole("status", { name: "Waiting for the answer" })).toBeVisible(); // the answer is not there yet
  await expect(notice).toBeInViewport({ ratio: 1 });
  await expect(notice.getByRole("link", { name: "911" })).toHaveAttribute("href", "tel:911");
  const label = urgent.getByText(LABEL);
  await expect(label).toBeVisible();
  await expect(urgent.getByText("If anyone is in danger")).toHaveCount(1); // not a second time in the answer
  expect((await notice.boundingBox())!.y).toBeLessThan((await label.boundingBox())!.y);

  // The notice route is down. The question goes ahead, and the answer brings the numbers.
  await page.route("**/api/safety-notice", (route) => route.abort());
  await expect((await ask(page, "There is a fire in the building", 2)).getByRole("alert")).toContainText("911");
  // An ordinary referral is not an emergency.
  await expect((await ask(page, "I was harassed last year, who handles it?", 3)).getByRole("alert")).toBeEmpty();
});

test("a slow reply, a second question and a very long one", async ({ page }) => {
  await open(page);
  await box(page).fill(`[slow] ${OFFICE}`);
  await box(page).press("Enter");
  await expect(turn(page)).toContainText("Looking in the policies.");
  await box(page).press("Enter"); // an empty box sends nothing
  await box(page).fill("Line one");
  await box(page).press("Shift+Enter");
  await expect(box(page)).toHaveValue("Line one\n");
  await box(page).fill(STIPEND);
  await box(page).press("Enter");
  await expect(turn(page, 2)).toContainText("500 dollars");
  await expect(turn(page)).toContainText("Looking in the policies.");
  await expect(turn(page)).toContainText("at least 2 days per week");
  await expect(passage(page)).toContainText("Home office support"); // the late answer does not take over the source
  await expect(page.getByRole("article")).toHaveCount(2);

  const long = "Can I work from home? ".repeat(100).trim(); // 2,199 characters
  await box(page).fill(long);
  await expect(page.getByText("2,199 of 2,000 characters")).toBeVisible();
  await box(page).press("Enter");
  await expect(page.getByRole("alert").filter({ hasText: "too long" })).toContainText("Shorten it by 199 characters");
  await expect(box(page)).toHaveValue(long);
  await box(page).fill(long.slice(0, 1_999));
  await box(page).press("Enter");
  await expect(turn(page, 3).getByText(LABEL)).toBeVisible();
});

test("replies are announced, and nothing in them becomes markup", async ({ page }) => {
  await open(page);
  const attack = `<img src=x onerror="document.title='owned'"><b>bold</b>`;
  await page.route("**/api/ask", async (route) => {
    const response = await route.fetch();
    const answer = (await response.json()) as Schema<"Answer">;
    answer.text += attack;
    answer.citations[0]!.heading = attack;
    await route.fulfill({ response, json: answer });
  });
  await page.route("**/api/sections/*", async (route) => {
    const response = await route.fetch();
    const section = (await response.json()) as Schema<"Section">;
    await route.fulfill({ response, json: { ...section, text: `${section.text}\n${attack}`, trust: "third_party" } });
  });
  const shown = await ask(page, `${STIPEND} ${attack}`);
  await expect(page.getByRole("status").filter({ hasText: "Answer. [Stand-in reply" })).toContainText("500 dollars");
  await expect(sources(shown)).toContainText("<img src=x");
  await expect(passage(page)).toContainText("<b>bold</b>");
  await expect(passage(page)).toContainText("Third party");
  await expect(page.locator("main img, main article b, .passage p b")).toHaveCount(0);
  await expect(page).toHaveTitle(/^Ask/);
});

test("the ask screen fits every screen", { tag: "@looks" }, async ({ page }, info) => {
  const shot = async (name: string) => {
    await expectNoSidewaysScroll(page);
    if (process.env.E2E_SHOTS) await page.screenshot({ caret: "initial", path: `${process.env.E2E_SHOTS}/ask-${name}-${info.project.name}.png`, fullPage: true });
  };
  await open(page, "test-unspecified");
  await shot("empty");
  await ask(page, STIPEND);
  if (info.project.name.startsWith("wide")) await expect(passage(page).locator("mark")).toBeVisible();
  await shot("answer");
  if (info.project.name.startsWith("phone")) {
    await sources(turn(page)).click();
    await expect(page.getByRole("dialog").locator("mark")).toBeVisible();
    if (process.env.E2E_SHOTS) await page.screenshot({ caret: "initial", path: `${process.env.E2E_SHOTS}/ask-source-${info.project.name}.png` });
    await page.keyboard.press("Escape");
  }
  await ask(page, `[down] ${OFFICE}`, 2);
  await ask(page, "I want to end my life", 3);
  await ask(page, "What's the limit?", 4);
  await ask(page, `I was harassed. ${"averyveryverylongword".repeat(12)}`, 5);
  await shot("states");
});
