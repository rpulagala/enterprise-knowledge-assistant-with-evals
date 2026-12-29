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

The demo has its own database, `knowledge_demo`, which it creates and loads the first time.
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

The console is empty until the first evaluation run.
In the stand-in demo, a member of the project team can start one on the Scorecard for nothing.
Its scores are marked as no result, because no model was used.

To use other ports, set `PORT`, `API_PORT` or `MCP_PORT`.
To use another database, put `DATABASE_URL=...` in front of the command.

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
