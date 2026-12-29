/** npm run test:e2e: Playwright against its own API, web app and database, on free ports.
 *
 *    npm run test:e2e                                   everything
 *    npm run test:e2e -- tests/shell.spec.ts            any arguments go to Playwright
 *    E2E_KEEP=1 npm run test:e2e -- tests/shell.spec.ts leave the servers running afterwards, until Ctrl+C
 *    E2E_BUILD=1 npm run test:e2e                       test the production build instead of the development server
 *
 *  Several runs may go on at once. Each has its own database, and its own copy of app, components and lib, so an edit that
 *  somebody makes during the run does not change what is tested. No model is called: see tests/support. */
import { spawn, spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, openSync, readdirSync, readFileSync, rmSync } from "node:fs";
import path from "node:path";
import { freePort, PYTHON, ROOT, WEB } from "./python.mjs";

const COPIES = path.join(WEB, ".e2e");
const support = path.join(WEB, "tests/support");
const database = (command, name) =>
  spawnSync(PYTHON, [path.join(support, "database.py"), command, name], { cwd: ROOT, encoding: "utf8", stdio: ["ignore", "pipe", "inherit"] });
const isRunning = (pid) => {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
};

// What a run that was killed left behind.
mkdirSync(COPIES, { recursive: true });
for (const old of readdirSync(COPIES)) {
  if (isRunning(Number(old.split("_")[0]))) continue;
  database("drop", `kb_e2e_${old}`);
  rmSync(path.join(COPIES, old), { recursive: true, force: true });
}

const id = `${process.pid}_${Date.now().toString(36)}`;
const name = `kb_e2e_${id}`;
const copy = path.join(COPIES, id);
const children = [];
let cleaned = false;
function clean() {
  if (cleaned) return;
  cleaned = true;
  for (const child of children) {
    try {
      process.kill(-child.pid, "SIGKILL"); // the whole group, because next starts processes of its own
    } catch {
      // It has ended already.
    }
  }
  database("drop", name);
  rmSync(copy, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
process.on("exit", clean);
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(signal, () => process.exit(130));

function serve(label, command, args, options) {
  const log = path.join(copy, `${label}.log`);
  const file = openSync(log, "a");
  const child = spawn(command, args, { ...options, stdio: ["ignore", file, file], detached: true });
  children.push(child);
  return { label, child, log };
}
async function ready({ label, child, log }, url) {
  for (let n = 0; n < 300; n++) {
    if (child.exitCode !== null) break;
    try {
      if ((await fetch(url)).ok) return;
    } catch {
      // It is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  console.error(`the ${label} did not start\n${readFileSync(log, "utf8").slice(-4000)}`);
  process.exit(1);
}

mkdirSync(copy, { recursive: true });
for (const part of ["app", "components", "lib", "public", "next.config.ts", "tsconfig.json", "package.json"]) {
  if (existsSync(path.join(WEB, part))) cpSync(path.join(WEB, part), path.join(copy, part), { recursive: true });
}
cpSync(path.join(support, "gallery"), path.join(copy, "app/gallery"), { recursive: true }); // only in the copy, for components.spec.ts
const created = database("create", name);
if (created.status !== 0) process.exit(1);
const [apiPort, webPort] = [await freePort(), await freePort()];
const apiUrl = `http://127.0.0.1:${apiPort}`;
const webUrl = `http://127.0.0.1:${webPort}`;
const webEnv = { ...process.env, APP_ROOT: WEB, ASSISTANT_API_URL: apiUrl, NEXT_TELEMETRY_DISABLED: "1" };
const api = serve("API", PYTHON, [path.join(support, "serve.py"), String(apiPort)], {
  cwd: ROOT,
  env: { ...process.env, DATABASE_URL: created.stdout.trim() },
});
const next = path.join(WEB, "node_modules/.bin/next");
if (process.env.E2E_BUILD) {
  const built = spawnSync(next, ["build"], { cwd: copy, env: webEnv, stdio: "inherit" });
  if (built.status !== 0) process.exit(1);
}
const web = serve("web app", next, [process.env.E2E_BUILD ? "start" : "dev", "--hostname", "127.0.0.1", "--port", String(webPort)], {
  cwd: copy,
  env: webEnv,
});
await Promise.all([ready(api, `${apiUrl}/status`), ready(web, `${webUrl}/overview`)]);

console.log(`web ${webUrl}  API ${apiUrl}  database ${name}`);
const tests = spawn(path.join(WEB, "node_modules/.bin/playwright"), ["test", ...process.argv.slice(2)], {
  cwd: WEB,
  stdio: "inherit",
  env: { ...process.env, E2E_ID: id, E2E_API_URL: apiUrl, E2E_WEB_URL: webUrl },
});
const code = await new Promise((resolve) => tests.on("exit", (status) => resolve(status ?? 1)));
if (process.env.E2E_KEEP) {
  console.log(`still running at ${webUrl}, logs in ${copy}. Stop with Ctrl+C`);
  await new Promise(() => setInterval(() => {}, 60_000));
}
if (code !== 0) {
  for (const { label, log } of [api, web]) console.log(`--- the end of the log of the ${label}\n${readFileSync(log, "utf8").slice(-1500)}`);
}
process.exit(code);
