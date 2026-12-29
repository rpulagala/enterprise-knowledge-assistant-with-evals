import type { Metadata } from "next";
import { DataTable } from "@/components/data-table";
import { Screen } from "@/components/screen";
import { openScreen } from "@/lib/open-screen";
import styles from "./claude-code.module.css";
import { COMMANDS, DEFAULT_URL, TOOLS } from "./setup";

export const metadata: Metadata = { title: "Claude Code" };

/** Each line with its indentation, which the lines that a narrow screen adds keep as well. */
const SESSION: [number, string, string?][] = [
  [0, "> my vpn says error 4021, what do i do"],
  [0, ""],
  [2, "fernhollow - ask_policy"],
  [4, 'question: "my vpn says error 4021, what do i do"'],
  [2, "Your device certificate has expired. The service desk must renew it, at extension 4100."],
  [2, "Sources: VPN, Wi-Fi and Remote Access, section 3", styles.sources],
  [0, ""],
  [0, "> /fernhollow:eval dev 6.50"],
  [0, ""],
  [2, "fernhollow - run_eval"],
  [2, "The estimate fits your ceiling of $6.50. The run on the dev queries has started, and it stops at the ceiling."],
];

export default async function Page() {
  const { blocked } = await openScreen("/claude-code");
  if (blocked) return blocked;
  const running = process.env.FERNHOLLOW_MCP_URL; // set by web/scripts/start.mjs, which starts the server with the web app
  const moved = running && running !== DEFAULT_URL ? running : null;
  const start = <Command label="Start command">{COMMANDS.start}</Command>;
  return (
    <Screen
      title="The same assistant inside Claude Code"
      intro="It uses the same engine, permissions and logs as the web app, so one evaluation covers both."
    >
      <h2>Set it up</h2>
      {running ? (
        <>
          <p>
            1. Nothing to start. The server was started together with this web app and runs at <code>{running}</code>.
          </p>
          <details>
            <summary>Start the server alone, without the web app</summary>
            <p>Run this in the root of the repository. It uses the stand-in, so nothing costs money and every reply says that no model was used.</p>
            {start}
          </details>
        </>
      ) : (
        <>
          <p>1. Start the server in the root of the repository. This uses the stand-in, so nothing costs money and every reply says that no model was used.</p>
          {start}
        </>
      )}
      <p>
        2. Open Claude Code with the plugin, in {running ? "another" : "a second"} terminal in the root of the repository. It brings the four tools and the command <code>/fernhollow:eval</code>, lasts for
        one session and changes no settings.
      </p>
      <Command label="Setup command">{`${moved ? `FERNHOLLOW_MCP_URL=${moved} ` : ""}${COMMANDS.plugin}`}</Command>
      <details>
        <summary>Add only the server, without the command</summary>
        <p>Replace /path/to with the folder of the repository.</p>
        <Command label="Setup command for the server alone">{COMMANDS.server.replace(DEFAULT_URL, running ?? DEFAULT_URL)}</Command>
      </details>
      <p>
        You act as a test person until company sign-in exists in phase 6. From then on, one line is enough:
      </p>
      <Command label="Setup command after phase 6">{COMMANDS.later}</Command>
      <h2>What it looks like</h2>
      <p>An example of a session, written by hand. It is not a recording.</p>
      <pre tabIndex={0} role="region" aria-label="Example session" className={styles.session}>
        {SESSION.map(([indent, text, tone], index) => (
          <span key={index} className={tone} style={text.startsWith(">") ? { paddingLeft: "2ch", textIndent: "-2ch" } : { paddingLeft: `${indent}ch` }}>
            {text}
          </span>
        ))}
      </pre>
      <h2>Tools it offers</h2>
      <DataTable
        caption="Tools"
        rows={TOOLS}
        rowKey={(tool) => tool.name}
        columns={[
          { label: "Tool", width: "20%", cell: (tool) => <b>{tool.name}</b> },
          { label: "What it does", cell: (tool) => tool.does },
          { label: "Who may call it", width: "24%", cell: (tool) => tool.who },
        ]}
      />
      <p>
        There is no shared key: each person has their own rights. The tools only read, apart from feedback and evaluation runs. A run needs a
        ceiling in dollars, and Claude Code asks for your permission before it starts one.
      </p>
    </Screen>
  );
}

function Command({ label, children }: { label: string; children: string }) {
  return (
    <pre tabIndex={0} role="region" aria-label={label} className={styles.command}>
      $ {children}
    </pre>
  );
}
