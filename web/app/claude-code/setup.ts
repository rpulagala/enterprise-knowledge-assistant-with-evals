/** The commands of mcp_server/README.md. Change both together. They run in the root of the repository. */
/** Where the server listens unless --port says otherwise. */
export const DEFAULT_URL = "http://127.0.0.1:8010/mcp";
export const COMMANDS = {
  start: "ASSISTANT_ENV=development ASSISTANT_DEV_SIGN_IN=1 ASSISTANT_STAND_IN=1 python -m mcp_server",
  plugin: "FERNHOLLOW_TEST_PERSON=test-project-team claude --plugin-dir mcp_server/plugin",
  server: `claude mcp add-json fernhollow '{"type":"http","url":"http://127.0.0.1:8010/mcp","headersHelper":"python3 /path/to/mcp_server/plugin/dev_sign_in.py test-us"}'`,
  later: "claude mcp add --transport http fernhollow https://assistant.fernhollow.example/mcp",
};

export const TOOLS = [
  { name: "ask_policy", does: "Returns the answer, its outcome type and the cited sections", who: "Every employee" },
  { name: "open_section", does: "Returns one policy section, if the caller may read it", who: "Every employee" },
  { name: "send_feedback", does: "Records helpful or not helpful, with a reason", who: "Every employee, on their own answers" },
  { name: "run_eval", does: "Estimates the cost of scoring a version, and starts the run once it has a ceiling in dollars", who: "Project team" },
];
