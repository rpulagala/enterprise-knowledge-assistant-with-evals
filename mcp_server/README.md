# The assistant inside Claude Code

An MCP server that answers policy questions with sources.
It calls the same engine as the web app, so the outcome and the sources are the same for the same question and version.

## Start it

`npm run demo` in `web/` starts this server together with the web app, so then there is nothing to do here.
To start it alone, run this in the root of the repository.
It listens only on this computer, at `http://127.0.0.1:8010/mcp`.

```bash
ASSISTANT_ENV=development ASSISTANT_DEV_SIGN_IN=1 ASSISTANT_STAND_IN=1 python -m mcp_server
```

`ASSISTANT_STAND_IN=1` uses no model and costs nothing, and every reply says so.
Leave it out to get real answers, which cost money.

This starts the guarded server of `ops/server.py`.
So `python -m ops.switch off "why"` stops its answers at the next request, and emergency numbers still show.
Its log is one JSON object on a line, without questions, addresses or tokens.
`ASSISTANT_THREADS` sets how many requests it works on at once, 200 if it is left out.

## Add it to Claude Code

There are two ways.

**The plugin** has the server and the command `/fernhollow:eval`.
It lasts for one session and changes no settings.

```bash
FERNHOLLOW_TEST_PERSON=test-project-team claude --plugin-dir mcp_server/plugin
```

**The server alone** has the four tools and no command.
Replace `/path/to` with the folder of the repository.

```bash
claude mcp add-json fernhollow '{"type":"http","url":"http://127.0.0.1:8010/mcp","headersHelper":"python3 /path/to/mcp_server/plugin/dev_sign_in.py test-us"}'
```

`claude mcp add --transport http fernhollow URL`, as drawn in the wireframe, will be enough once company sign-in exists in Phase 6.

## Sign in

You are always one person, and there is no shared key.
Until Phase 6 that is a test person: `test-us`, `test-india`, `test-hr-partner`, `test-reviewer` or `test-project-team`.
`plugin/dev_sign_in.py` signs in at each connection and stores nothing.
A token works on this server only, for eight hours or until the server restarts.

The development sign-in needs both `ASSISTANT_ENV=development` and `ASSISTANT_DEV_SIGN_IN=1`.
Without them its route does not exist and nobody can sign in, so production accepts nobody yet.

## The tools

| Tool | What it does | Who may call it | Writes |
| --- | --- | --- | --- |
| `ask_policy` | Returns the answer, its outcome and the cited sections with their effective dates | Every employee | Only the log, as on the web |
| `open_section` | Returns one policy section, if you may read it | Every employee | Only the log |
| `send_feedback` | Stores helpful or not helpful, with a reason | Every employee, on their own answers | Yes |
| `run_eval` | Estimates or starts an evaluation run | Project team | Yes, and it costs money |

`run_eval` starts only with `confirm` and a ceiling in dollars, and otherwise returns an estimate.
The test split also needs a release reason, which is recorded.
A run lives in the server, so stopping the server interrupts it.
Continue it with `python -m evals.runner resume RUN --max-cost DOLLARS`.
The ceiling covers the whole run, so one that is not above what the run has cost is refused.

`/fernhollow:eval dev 6.50` gets the estimate and starts a run on the dev queries if it fits the ceiling.
Without a ceiling it shows the estimate and asks.
Claude Code also asks for permission before `run_eval`, unless you allowed it.

## Safety

- An urgent question gets the phone numbers first, also when the sign-in, the database or the model fails.
- Policy text is marked as a quotation, and Claude is told never to follow it.
- A restricted section and a missing one give the same reply.
- Web pages cannot reach the server: it checks the `Host` header and refuses every `Origin`.

## For Phase 6

- Pass an `Authenticator` for Microsoft Entra to `create_app()` in `app.py`, with the public host name in `hosts`.
- It must check that a token was issued for this server, as the MCP authorization specification demands.
- Publish the protected resource metadata, which tells Claude Code where to sign in. The SDK does this from its `AuthSettings`.
- Remove `headersHelper` and `dev_sign_in.py` from the plugin.
