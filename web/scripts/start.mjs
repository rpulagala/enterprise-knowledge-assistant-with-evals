/** Starts everything on this computer, with the development sign-in: Postgres, the database with the policies, the API, the web
 *  app and the Claude Code server. It stops all of them together, except Postgres.
 *
 *    npm run demo        the stand-in answers, so nothing costs money. Uses its own database, knowledge_demo, with sample data
 *    npm run demo:real   real models, with the keys in .env. Says what it costs and waits for a yes
 *    npm run dev         the stand-in answers, and the API restarts when its code changes
 *
 *  The last two use the database of the project, so what they store stands beside the evaluation results. The demo never does.
 *  Both servers come from ops/server.py, so the off switch works (python -m ops.switch off "why") and no log holds what a person
 *  typed. PORT, API_PORT and MCP_PORT change the ports. DATABASE_URL in front of the command changes the database of all three. */
import { spawn, spawnSync } from "node:child_process";
import { connect } from "node:net";
import path from "node:path";
import { createInterface } from "node:readline/promises";
import { DEMO_DATABASE } from "./demo-database.mjs";
import { PYTHON, ROOT, WEB } from "./python.mjs";

const real = process.argv.includes("--real-model");
const reload = process.argv.includes("--reload") ? ["--reload", "--reload-dir", "api", "--reload-dir", "engine", "--reload-dir", "ops"] : [];
const demo = !real && !reload.length;
const { PORT = "3000", API_PORT = "8000", MCP_PORT = "8010" } = process.env;
const env = {
  ...process.env,
  NEXT_TELEMETRY_DISABLED: "1",
  ASSISTANT_API_URL: `http://127.0.0.1:${API_PORT}`,
  FERNHOLLOW_MCP_URL: `http://127.0.0.1:${MCP_PORT}/mcp`, // the Claude Code screen says that this server runs
  ASSISTANT_ENV: "development",
  ASSISTANT_DEV_SIGN_IN: "1",
  ASSISTANT_STAND_IN: real ? "0" : "1",
  ...(demo && !process.env.DATABASE_URL && { DATABASE_URL: DEMO_DATABASE }), // stronger than a DATABASE_URL in .env
};
const fail = (message) => {
  console.error(message);
  process.exit(1);
};
const run = (command, args) => spawnSync(command, args, { cwd: ROOT, stdio: "inherit", env }).status === 0;
const answers = (port) =>
  new Promise((resolve) => {
    const socket = connect(Number(port), "127.0.0.1");
    socket.on("connect", () => resolve(!!socket.destroy()));
    socket.on("error", () => resolve(false));
  });

if (real) {
  console.log(`
THIS COSTS MONEY. Real models answer, with the keys in .env.

  A question costs about 1 cent, up to 2 cents.
  An evaluation run on the dev queries costs about 6 dollars, and one on the test queries about 3.
  Each evaluation run asks for a ceiling first and stops there. Questions have no ceiling of their own,
  so set a credit limit on the OpenRouter key.
`);
  if (!process.stdin.isTTY) fail("Nothing was started. This needs a terminal, so that a person can agree to the cost.");
  const input = createInterface({ input: process.stdin, output: process.stdout });
  const said = await input.question("Type yes to start: ");
  input.close();
  if (said.trim().toLowerCase() !== "yes") fail("Nothing was started and nothing was spent.");
  // Only whether there is a key. Its value never leaves Python.
  if (!run(PYTHON, ["-c", "from engine.settings import env; raise SystemExit(not env('OPENROUTER_API_KEY'))"])) {
    fail("There is no OPENROUTER_API_KEY in .env. Add it, or use npm run demo.");
  }
}
for (const [port, name] of [[PORT, "PORT"], [API_PORT, "API_PORT"], [MCP_PORT, "MCP_PORT"]]) {
  if (await answers(port)) fail(`Port ${port} is in use. Stop what runs there, or choose another one: ${name}=... npm run demo`);
}
if (!process.env.DATABASE_URL && !(await answers(54329)) && !run("db/local.sh", ["start"])) {
  fail("Postgres did not start. On a new machine, run this once in the root of the repository: db/local.sh setup");
}
/** A new name in DATABASE_URL is a new database on this computer. The address can hold a password, so it is never printed. */
const FIND_DATABASE = `
import sys, psycopg
from psycopg import conninfo, sql
from engine.settings import database_url
try:
    url = conninfo.conninfo_to_dict(database_url())
except psycopg.ProgrammingError:
    sys.exit("DATABASE_URL is not a Postgres address. It has to look like postgresql://postgres@127.0.0.1:54329/knowledge.")
name, host = url.get("dbname") or url.get("user") or "postgres", str(url.get("host") or "127.0.0.1")
def connects(**other):
    with psycopg.connect(**(url | {"connect_timeout": 10} | other)):
        return True
try:
    connects()
except psycopg.OperationalError:
    here = host in ("127.0.0.1", "localhost", "::1") or host.startswith("/")
    try:
        with psycopg.connect(**(url | {"connect_timeout": 10, "dbname": "postgres"}), autocommit=True) as server:
            if server.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
                sys.exit(f"The database {name} exists, but this user may not open it. Check the user and password in DATABASE_URL.")
            if not here:
                sys.exit(f"There is no database {name} on the server in DATABASE_URL. Create it there, or correct the name.")
            server.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            print(f"There was no database {name}, so an empty one was made.")
    except psycopg.Error:
        sys.exit("No database could be opened at the address in DATABASE_URL. Check that Postgres runs there, and the user and password.")
`;
console.log("Preparing the database");
if (!run(PYTHON, ["-c", FIND_DATABASE])) process.exit(1);
if (demo && !run(PYTHON, ["web/scripts/demo_data.py", "prepare"])) fail("The sample data could not be made.");
if (!run(PYTHON, ["-m", "db.migrate"]) || !run(PYTHON, ["-m", "engine", "load"])) fail("The database could not be prepared.");

// Each in its own process group, because next and the reloader start processes of their own.
const start = (command, args, cwd = ROOT) => spawn(command, args, { cwd, stdio: ["ignore", "inherit", "inherit"], env, detached: true });
const children = [
  start(PYTHON, ["-m", "uvicorn", "ops.server:api", "--host", "127.0.0.1", "--port", API_PORT, "--log-config", "ops/logging.json", "--log-level", "warning", ...reload]),
  start(PYTHON, ["-m", "mcp_server", "--port", MCP_PORT]),
  start(path.join(WEB, "node_modules/.bin/next"), ["dev", "--hostname", "127.0.0.1", "--port", PORT], WEB),
];
let stopping = false;
function stop(code) {
  if (stopping) return;
  stopping = true;
  process.exitCode = code;
  for (const child of children) {
    try {
      process.kill(-child.pid, "SIGTERM");
    } catch {
      // It has ended already.
    }
  }
}
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(signal, () => stop(0));
for (const child of children) child.on("exit", (code) => stop(code ?? 1));

while (!stopping && !((await answers(API_PORT)) && (await answers(PORT)) && (await answers(MCP_PORT)))) {
  await new Promise((resolve) => setTimeout(resolve, 200));
}
// It is a file, so it outlives a restart, and nobody should look for a fault that is none.
const off = spawnSync(PYTHON, ["-m", "ops.switch", "status"], { cwd: ROOT, env, encoding: "utf8" }).stdout.startsWith("OFF");
if (!stopping) {
  console.log(`${off ? "\n  THE ASSISTANT IS SWITCHED OFF. Switch it on with: .venv/bin/python -m ops.switch on\n" : ""}
  Web app       http://127.0.0.1:${PORT}
  Claude Code   http://127.0.0.1:${MCP_PORT}/mcp, see mcp_server/README.md
  Database      ${env.DATABASE_URL === DEMO_DATABASE ? "knowledge_demo, only for this demo. Its scores and its traffic are made up" : "the one of the project, or the one in DATABASE_URL"}
  Models        ${real ? "REAL. EVERY QUESTION COSTS MONEY" : "none, the stand-in answers"}
  Stop with Ctrl+C
`);
}
