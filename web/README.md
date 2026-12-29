# The web app

Next.js screens for the assistant, the evaluation console and the operations screens.
It holds no rules of its own: the API in `api/` decides what each person may see and do.

## Start a demo

Run this in `web/`.
It starts Postgres, loads the policies and the test queries, and starts the API, the web app and the Claude Code server.

```bash
npm run demo
```

Open <http://127.0.0.1:3000> and choose a test person.
The stand-in answers instead of a model, so nothing costs money, and every reply says so.
Stop everything with Ctrl+C.
Postgres keeps running, and `db/local.sh stop` in the root of the repository stops it.

The demo has its own database, `knowledge_demo`, which it creates and fills the first time.
That takes up to a minute.
So stand-in answers never stand beside real evaluation results, even if `.env` sets `DATABASE_URL`.
`npm run demo:real` and `npm run dev` use the database of the project.

With real models:

```bash
npm run demo:real
```

**This costs money.**
It says how much, and starts only after you type `yes`.
A question costs about 1 cent.
An evaluation run costs about 6 dollars on the dev queries, and it always asks for a ceiling first.
Questions have no ceiling of their own, so set a credit limit on the OpenRouter key.

### The sample data

The demo database holds made-up runs, reviews and employee questions, so that no screen is empty.
**None of it is a result.**
A test program played the assistant, the judge and the employees, and a line on every screen says so.
The data comes from `tests/support/seed.py`, like that of the browser tests.

A member of the project team can start one more run on the Scorecard for nothing.
It has no judge, so it measures no quality.

What you change in the demo stays, also after a restart.
To begin again with fresh data, stop the demo and run:

```bash
npm run demo:reset
```

It drops `knowledge_demo` and makes it again, and refuses to touch any other database.
Do this before showing the demo on another day too, because the made-up traffic on Monitoring ends on the day it was made.

With real models or with `npm run dev`, the console is empty until the first evaluation run.

### The off switch and the logs

The start commands use the guarded servers of `ops/server.py`.
Run this in the root of the repository to stop all answers at the next request, and `on` to go on:

```bash
.venv/bin/python -m ops.switch off "why"
```

Emergency numbers still show.
The switch outlives a restart, and the start says so if the assistant is off.
No log line holds a question, the address of a document or a token.
`ops/RUNBOOK.md` has the rest.

### Other ports and databases

To use other ports, set `PORT`, `API_PORT` or `MCP_PORT`.
`ASSISTANT_THREADS` sets how many requests each Python server works on at once, 200 if it is left out.
To use another database, put `DATABASE_URL=...` in front of the command.
Only a database whose name begins with `knowledge_demo` gets sample data.

## A new machine

Set up Python as `AGENTS.md` describes, then:

```bash
db/local.sh setup
cd web && npm install && npx playwright install chromium
```

`db/local.sh setup` builds a private Postgres for this project on macOS.
On another system, point `DATABASE_URL` at a Postgres 18 with pgvector.

## Work on it

| Command | What it does |
| --- | --- |
| `npm run dev` | The stand-in answers, on the database of the project. The API restarts when its code changes |
| `npm run typecheck`, `npm run lint` | Check the code |
| `npm run api:types` | Write `lib/api/schema.d.ts` again after a change to the API |
| `npm run api:check` | Fail if that file is out of date |
| `npm run test:e2e` | All screens in a real browser, with their own servers and database |
| `E2E_BUILD=1 npm run test:e2e` | The same against a production build |

The tests call no model.
Their database has made-up runs and made-up live use, which are marked as test data on every screen.

## Where things are

| Folder | What is in it |
| --- | --- |
| `app/` | One folder for each screen |
| `components/` | Parts that several screens use |
| `lib/labels.ts` | Every word for a stored value, so that two screens never name one thing differently |
| `lib/format.ts` | Numbers, money, percentages and dates |
| `lib/api/` | The typed client. The browser talks only to `/api` of this app, which adds the sign-in |
| `tests/` | The browser tests, named after the build specification in `AGENTS.md` |
