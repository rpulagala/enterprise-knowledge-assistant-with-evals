/** The Python of the project's virtual environment, and a free port. Shared by the other scripts. */
import { existsSync } from "node:fs";
import { createServer } from "node:net";
import path from "node:path";

export const WEB = path.resolve(import.meta.dirname, "..");
export const ROOT = path.resolve(WEB, "..");
export const PYTHON = path.join(ROOT, ".venv/bin/python");
if (!existsSync(PYTHON)) {
  console.error(`There is no Python environment at ${PYTHON}. Create it as AGENTS.md describes.`);
  process.exit(1);
}

export const freePort = () =>
  new Promise((resolve, reject) => {
    const server = createServer();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
