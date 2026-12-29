import type { Metadata } from "next";
import { DataTable } from "@/components/data-table";
import { ScoreRow, Stat } from "@/components/figures";
import { Screen } from "@/components/screen";
import { Empty } from "@/components/states";
import { api, call } from "@/lib/api/server";
import { count, nearestTenth, plural, share } from "@/lib/format";
import { LEVELS } from "@/lib/labels";
import { openScreen } from "@/lib/open-screen";
import styles from "./overview.module.css";

export const metadata: Metadata = { title: "Overview" };

const WHY: Record<string, string> = {
  easy: "Words match the policy",
  medium: "Some rewording needed",
  hard: "Several sections, traps or odd wording",
};
const SURFACES = [
  { name: "Web app", who: "Every employee", why: "The main surface. Sign in, ask, check the source, give feedback." },
  {
    name: "Claude Code",
    who: "Engineers and IT",
    why: "The same engine as an MCP server, so answers arrive where they already work.",
  },
  {
    name: "Evaluation console",
    who: "The project team and the client's reviewers",
    why: "Scores, failures, experiments, reviews and the release decision.",
  },
];

export default async function Page() {
  const { blocked } = await openScreen("/overview");
  if (blocked) return blocked;
  const found = await call((await api()).GET("/operations/overview"));
  const { baseline } = found;
  const steps = [
    [
      "Test dataset",
      `${found.dataset ? `${count(found.test_queries)} employee-style` : "Employee-style"} queries with reference answers and quoted evidence`,
    ],
    ["Assistant", "Finds the right policy sections, then answers with citations or declines"],
    ["Evaluation engine", "Exact checks, an AI judge and human review"],
    ["Results and analysis", "Eight scores against targets, with every failure given a cause"],
    ["Improve", "Change one thing: chunking, retrieval, prompt, model or guardrail"],
  ];
  return (
    <Screen
      title="An assistant that has to prove its answers"
      intro="Employees ask HR, IT and policy questions and get a cited answer. Every version is scored on eight dimensions before anyone can use it, and failures decide what gets fixed next."
    >
      <ol className={styles.loop} aria-label="The evaluation loop">
        {steps.map(([name, text]) => (
          <li key={name}>
            <h2>{name}</h2>
            <p>{text}</p>
          </li>
        ))}
      </ol>
      <div className={styles.back} aria-hidden />
      <p className={styles.repeat}>Repeat until every target is met, then keep running on live traffic</p>
      {found.dataset ? (
        <section className="facts" aria-label="Counts">
          <Stat value={count(found.test_queries)} label="test queries, all synthetic" />
          <Stat value={count(found.required_facts)} label="required facts, each a word-for-word quote" />
          <Stat
            value={count(found.current_documents)}
            label={`current documents, plus ${plural(found.superseded_versions, "superseded version")} that must never be used`}
          />
          <Stat value={count(found.dimensions)} label="dimensions, seven of them scored on every release and business impact measured in a pilot" />
        </section>
      ) : (
        <div style={{ marginTop: 28 }}>
          <Empty title="No test set is loaded">The counts appear when the documents and the test queries are in the database.</Empty>
        </div>
      )}
      <section aria-labelledby="baseline">
        <h2 id="baseline">Keyword search alone finds the full evidence for {share(nearestTenth(baseline.found))} of questions</h2>
        <p>
          This is measured. It is the share of {count(baseline.queries)} answerable dev queries for which plain keyword search puts every needed
          section in the top five. It measures search only: no model was used, and it says nothing about the quality of answers. It shows how much
          better retrieval has to get, and where.
        </p>
        {baseline.levels.map((level) => (
          <ScoreRow
            key={level.difficulty}
            name={LEVELS[level.difficulty] ?? level.difficulty}
            label={`${LEVELS[level.difficulty] ?? level.difficulty}, full evidence in the top five`}
            value={nearestTenth(level.found)}
            note={`${WHY[level.difficulty] ?? ""}. ${plural(level.queries, "query", "queries")}`}
          />
        ))}
      </section>
      <h2>One engine, three ways in</h2>
      <DataTable
        caption="The three surfaces"
        rows={SURFACES}
        rowKey={(row) => row.name}
        columns={[
          {
            label: "Surface",
            width: "26%",
            cell: (row) => <b>{row.name}</b>,
          },
          { label: "Who uses it", width: "28%", cell: (row) => row.who },
          { label: "Why it is there", cell: (row) => row.why },
        ]}
      />
    </Screen>
  );
}
