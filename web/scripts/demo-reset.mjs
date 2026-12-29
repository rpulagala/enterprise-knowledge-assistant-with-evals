/** npm run demo:reset. Drops the database of the demo, knowledge_demo, and makes it again with new sample data. No other database
 *  is touched: demo_data.py refuses every other name. A DATABASE_URL in .env is ignored, as in npm run demo. */
import { spawnSync } from "node:child_process";
import { DEMO_DATABASE } from "./demo-database.mjs";
import { PYTHON, ROOT } from "./python.mjs";

const env = { ...process.env, ASSISTANT_ENV: "development", DATABASE_URL: process.env.DATABASE_URL || DEMO_DATABASE };
const done = spawnSync(PYTHON, ["web/scripts/demo_data.py", "reset"], { cwd: ROOT, stdio: "inherit", env });
process.exit(done.status ?? 1);
