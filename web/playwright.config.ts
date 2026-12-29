import { defineConfig } from "@playwright/test";

if (!process.env.E2E_WEB_URL) throw new Error("Start the tests with: npm run test:e2e");
const wide = { width: 1280, height: 900 };
const phone = { width: 375, height: 812 };

export default defineConfig({
  testDir: "tests",
  outputDir: `test-results/${process.env.E2E_ID}`, // Playwright empties it at the start, so each run has its own
  forbidOnly: !!process.env.CI,
  fullyParallel: false,
  workers: 3,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  reporter: [["list"]],
  use: { baseURL: process.env.E2E_WEB_URL, trace: "retain-on-failure", screenshot: "only-on-failure", locale: "en-US" },
  // Every test runs once, on a wide light screen. A test with { tag: "@looks" } runs in all four and has to leave data as it is.
  projects: [
    { name: "wide-light", use: { viewport: wide, colorScheme: "light" } },
    { name: "wide-dark", use: { viewport: wide, colorScheme: "dark" }, grep: /@looks/ },
    { name: "phone-light", use: { viewport: phone, colorScheme: "light", hasTouch: true }, grep: /@looks/ },
    { name: "phone-dark", use: { viewport: phone, colorScheme: "dark", hasTouch: true }, grep: /@looks/ },
  ],
});
