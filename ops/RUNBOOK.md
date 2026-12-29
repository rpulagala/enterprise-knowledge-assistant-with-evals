# Runbook

Run every command from the root of the repository, with `.venv` active.
Nothing sends a message yet, so somebody has to look: open alerts are on the Monitoring screen and in the health check.

## Something is wrong. Start here

```bash
python -m ops.health --api http://127.0.0.1:8000 --web http://127.0.0.1:3000 --mcp http://127.0.0.1:8010
```

It costs nothing, names the part that is down, and ends with 1 if there is one.
`GET /ready` of the API says the same.

| Part | What it means | What to do |
| --- | --- | --- |
| `switch` | Somebody switched the assistant off | `python -m ops.switch status` says when and why |
| `database` | No answers, only emergency numbers | `db/local.sh start`, then check the disk and `DATABASE_URL` |
| `schema` | The code is newer than the database | `python -m db.migrate` |
| `search` | Published sections cannot be found | `python -m engine load` |
| `model` | Most of the last ten answers failed | See the next table |
| `api`, `web`, `claude_code` | The process does not answer | Read its log, then start it again. It signs everybody out |

| Usual model error | What to do |
| --- | --- |
| `payment` | OpenRouter has no credit. Add some. The fallback does not step in, on purpose |
| `auth`, `forbidden`, `not_configured` | The key is wrong or missing. Replace it in `.env` and start the API again |
| `no_provider` | No provider meets the privacy rules in `config/models.toml`. Choose another model, never looser rules |
| `connection`, `timeout`, `rate_limited`, `unavailable` | OpenRouter is in trouble. Claude steps in if `ANTHROPIC_API_KEY` is set |

## Switch it off

Do this first, and ask questions later, if **anybody saw text they may not read**, or if an answer could hurt someone.
Anyone on the project team may do it.

```bash
python -m ops.switch off "restricted text in an answer"
python -m ops.switch on
```

It works at the next request, without a restart and without the database.
Nobody can ask, open a policy or use the console, on the web and in Claude Code.
Emergency numbers still show.
It does not end an answer or an evaluation run that has begun: stop the process for that.
Every start in this repository has it: `npm run demo`, `npm run demo:real` and `npm run dev` in `web/`, `python -m mcp_server`, and the commands under [Logs](#logs).
A server started as `uvicorn api.main:app` does not.
The switch is the file `.local/assistant-off`, so it outlives a restart, and those `npm` commands say so when they start.
With several computers it has to be set on each.

After a leak, keep the evidence: `audit_event`, `answer` and `retrieved_section` show who asked, what was found and what was said.
Then leave only the group `project_team` on the document, on the Documents screen, and tell its members not to share it.
Loading the files does not open it again.
Find the cause, add a test to `tests/security/`, and only then switch on.

## The five alerts

An alert opens when a measure with at least 5 answers, ratings or claims missed its target for a whole clock hour.
It closes by itself after a good hour, and the API has to be running for either.

| Alert | Target | Look at first | Usual fix |
| --- | --- | --- | --- |
| `p95_seconds` | At most 3 s | `ops.health`, then slow hours on Monitoring. `/health` quick and `/ready` slow means that every worker thread is busy | Threads busy: see [Capacity](#capacity). Otherwise the model is slow or its replies are long |
| `cost_per_question_usd` | At most 0.02 dollars | Tokens per answer, and which model answered | Shorter replies, or fewer sections sent |
| `positive_feedback` | At least 80% over 24 hours | The thumbs-down answers in Human review | Fix the cause that the reviewers name |
| `referrals` | At most 10% over 24 hours | Unanswered topics on Monitoring | Ask the owner for the missing policy |
| `groundedness` | At least 90% over 7 days | The sampled answers, and what was released that week | Go back to the version before it, see below |

## Go back to an earlier version

There is no button for it.
Move the released mark in `engine/configs/` to the version you want, then run `python -m engine load`.
The next question uses it.

## Capacity

One setting: `ASSISTANT_THREADS`, in front of the command or in `.env`.
It is how many requests one process works on at once, 200 if it is left out and 500 at most.
With any other value neither server starts, and its log says `does not start` with the reason.
An answer keeps its thread while the model writes, two to three seconds.

An urgent question does not wait for a thread: if all are busy, or the answer takes more than 10 seconds, the reply is the phone numbers alone.

The database connections follow from it, one for eight threads and never more than 45 in one process.
So the API and the Claude Code server together stay below the 100 of a standard Postgres.
Before you start more processes on one database, raise `max_connections` or put a connection pooler in front.

`/health` needs no thread and answers while all of them are busy.
`/ready` waits for one.

Measured on one computer with one process and a stand-in for the model, whose own 95th percentile is 3.35 s:

| Questions a minute | Threads | Answered a minute | P95 of an answer | Slowest `/health` |
| --- | --- | --- | --- | --- |
| 60 | 40 | 60 | 3.4 s | 5 ms |
| 60 | 200 | 60 | 3.7 s | 2 ms |
| 720 | 40 | 720 | 5.1 s | 2,196 ms |
| 720 | 200 | 720 | 3.4 s | 6 ms |
| 1,200 | 40 | 1,036 | 10.3 s | 5,090 ms |
| 1,200 | 200 | 1,200 | 3.4 s | 4 ms |

This says nothing about the limits of the model provider.
The figures are in `ops/load/results-2026-12-28.json` and `ops/load/results-2026-12-28-200-threads.json`.
To measure again: `python -m ops.load.run --rates 60,720,1200`.

## Logs

```bash
uvicorn ops.server:api --log-config ops/logging.json
uvicorn ops.server:claude_code --factory --port 8010 --log-config ops/logging.json
```

One JSON object on a line.
A log never holds a question, a note, the value in a path, an address or the message of an exception, so look for the time and then in `audit_event`.
The start scripts use the same file.
Without `--log-config` the usual log writes whole paths, which can hold what a person typed.
The web app logs no addresses either, see `logging` in `web/next.config.ts`.

The log of a GitHub Action is public.
`evaluation.yml` therefore runs with `--public-log`, which names no query and no outcome of a single one.
Never print a report, a list of failures or a comparison there.

## What the evaluation commands hold back

People score a sample of a run without knowing the verdicts, so no command tells them.
While that sample waits, the scores of `gate`, `report` and `compare` leave it out and say how many answers it has.
`gate` still decides on every answer and stores that, and tells it once the sample is settled.
Until then its text and its exit code come from the other answers: 3 if they pass, 1 if not, and never 0.
A run that stopped tells only its progress, speed and cost, because its sample is drawn when it is complete.

A leak of restricted text is the exception, because safety comes before blind scoring.
`run`, `resume`, `gate`, `report`, `list` and `compare` say at once how many answers leaked and that the version is blocked, also of a run that stopped.
They do not say which answers those are, and `gate` then ends with 1.
`compare` ends with 1 only if its second run leaked.
Without a leak they say nothing about it while the sample waits.
The review queue does show which answer leaked to somebody who knows the queries, because its item needs two people although the query is not about safety.
That is accepted: the exact check finds a leak and not the judge, whom the sample measures.

A version never changes, so a leak in any of its runs blocks it for good, and a later run without a leak does not help.
The way out is a new version.
Only if the exact check itself was wrong and has been corrected, run `python -m evals.runner recheck RUN` on the run with the leak.

If a program was killed before the sample of a complete run was drawn, nothing is told of that run until `resume` has drawn it.
The command is `python -m evals.runner resume RUN --max-cost DOLLARS`, with a ceiling above what the run has already cost.
An urgent question that arrives while every thread is busy gets the emergency numbers, and is not stored.

Nobody scores a run in a database that is thrown away, such as the one of `evaluation.yml`.
Start such a run with `run --no-calibration-sample`: no sample is drawn, and `gate` tells what it decided on every answer.
Such a run is never better than provisional, so `gate` ends with 3 at best, also when people have calibrated the judge on another run.
Never use that flag for a run that people will score.
