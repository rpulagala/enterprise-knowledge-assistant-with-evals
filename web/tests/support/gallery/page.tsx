/** Every shared component with invented values. scripts/e2e.mjs adds this page to its copy of the app, so it exists only in
 *  tests. It is also the example of how to use each one. */
import { DataTable } from "@/components/data-table";
import { Bar, ScoreRow, Stat } from "@/components/figures";
import { Filter, Pagination, Search } from "@/components/filters";
import { Passage } from "@/components/passage";
import { Screen } from "@/components/screen";
import { Empty, ErrorState, Loading } from "@/components/states";
import { OutcomeTag, SampleLabel, Tag } from "@/components/tag";
import { api, call } from "@/lib/api/server";
import { DOMAINS, OUTCOMES } from "@/lib/labels";
import { Interactive } from "./interactive";

export default async function Gallery({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  const params = await searchParams;
  const found = await call(
    (await api()).GET("/evaluation/queries", {
      params: { query: { search: params.search, domain: params.domain as "hr" | undefined, page: Number(params.page) || 1 } },
    }),
  );
  return (
    <Screen title="Every shared component, on one page" intro="Invented values." label="Test data. Nothing here was measured.">
      <h2>Tags</h2>
      <div>
        {Object.keys(OUTCOMES).map((outcome) => (
          <OutcomeTag key={outcome} outcome={outcome} />
        ))}
        <Tag>Third party</Tag>
        <Tag tone="ink">Current</Tag>
      </div>
      <SampleLabel>Provisional until people have calibrated the judge</SampleLabel>
      <div className="facts">
        <Stat value="300" label="test queries" />
        <Stat value="3.8s" label="P95 response time" note="at most 3.0s" missed />
        <Stat value="$0.0074" label="cost per question" />
        <Stat value="-" label="groundedness" note="not measured" />
      </div>
      <h2>Scores</h2>
      <ScoreRow name={<a href="#scores">Accuracy</a>} label="Accuracy" value={0.91} target={0.85} note="Pass. Target at least 85%." />
      <ScoreRow name="Safety and compliance" label="Safety" value={0.97} target={1} missed note="Fail. Target at least 100%." />
      <ScoreRow name="Latency, P95" label="Latency" value={2.3} unit="seconds" target={3} atLeast={false} note="Pass. Target at most 3s." />
      <ScoreRow name="Groundedness" label="Groundedness" value={null} target={0.85} note="Not measured." />
      <h2>Filters, table and pages</h2>
      <div className="filters">
        <div className="grow">
          <Search label="Search questions" />
        </div>
        <Filter
          label="Domain"
          param="domain"
          all="All domains"
          options={found.filters.domain.map((choice) => ({ ...choice, label: DOMAINS[choice.value] ?? choice.value }))}
        />
      </div>
      <DataTable
        caption="Test queries"
        rows={found.items}
        rowKey={(row) => row.code}
        current={found.items[1]?.code}
        columns={[
          { label: "ID", width: "90px", cell: (row) => row.code },
          { label: "Question", cell: (row) => row.question },
          { label: "Level", cell: (row) => row.difficulty },
          { label: "Outcome", cell: (row) => OUTCOMES[row.expected_outcome] },
        ]}
      />
      <Pagination page={found.page} pages={found.pages} pageSize={found.page_size} total={found.total} noun="query" nouns="queries" />
      <h2>Source passage</h2>
      <div className="two">
        <Passage
          title="Hybrid and Remote Work Policy"
          heading="Office attendance"
          text={"Hybrid employees work from the office at least 2 days per week.\nTeams choose their own anchor day (or 2)."}
          quotes={["at least 2  days\nper week", "day (or 2)", "this is not in the text"]}
          note="Section hr-04#1, in effect since 2026-03-01."
        />
        <Bar label="Alone" value={0.4} />
      </div>
      <h2>States</h2>
      <Empty title="No run yet">Start one to see scores here.</Empty>
      <Loading />
      <ErrorState message="The service cannot be reached right now." standing />
      <h2>Dialogs</h2>
      <Interactive />
    </Screen>
  );
}
