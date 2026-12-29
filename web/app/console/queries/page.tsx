import type { Metadata } from "next";
import Link from "next/link";
import { DataTable } from "@/components/data-table";
import { Filter, Pagination, Search } from "@/components/filters";
import { Screen } from "@/components/screen";
import { Empty } from "@/components/states";
import { Tag } from "@/components/tag";
import { address } from "@/lib/address";
import { ApiError, api, call } from "@/lib/api/server";
import type { Schema } from "@/lib/api/types";
import { count, localDay } from "@/lib/format";
import { COUNTRIES, DIMENSIONS, DOMAINS, LEVELS, OUTCOMES, SPLITS } from "@/lib/labels";
import { openScreen } from "@/lib/open-screen";
import { known, readParams, type SearchParams } from "../_shared/params";
import { StartRun } from "../_shared/run-actions";
import styles from "../console.module.css";
import { AddLiveQuestion } from "./add-live-question";

export const metadata: Metadata = { title: "Test queries" };
const PATH = "/console/queries";

const options = (choices: Schema<"Choice">[], names: Record<string, string>) =>
  choices.map((choice) => ({ ...choice, label: names[choice.value] ?? choice.value }));

export default async function Page({ searchParams }: { searchParams: SearchParams }) {
  const { viewer, blocked } = await openScreen(PATH);
  if (blocked) return blocked;
  const params = await readParams(searchParams);
  const client = await api();
  const outcome = known(params.outcome, OUTCOMES);
  const [found, live, versions, open] = await Promise.all([
    call(
      client.GET("/evaluation/queries", {
        params: {
          query: {
            search: params.search?.slice(0, 200),
            domain: known(params.domain as "hr", DOMAINS as Record<"hr", string>),
            expected_outcome: outcome === "service_error" ? undefined : outcome, // no query expects the service to fail
            difficulty: known(params.level as "easy", LEVELS as Record<"easy", string>),
            split: known(params.split as "dev", SPLITS as Record<"dev", string>),
            document: params.document?.slice(0, 60),
            page: Math.min(Math.max(Math.trunc(Number(params.page)) || 1, 1), 100_000),
          },
        },
      }),
    ),
    call(client.GET("/evaluation/live-questions")),
    viewer.role === "project_team" ? call(client.GET("/evaluation/versions")) : null,
    params.open
      ? call(client.GET("/evaluation/queries/{code}", { params: { path: { code: params.open } } })).catch((error: unknown) => {
          if (error instanceof ApiError && error.status === 404) return null; // an old link
          throw error;
        })
      : null,
  ]);
  const { filters } = found;

  return (
    <Screen
      title={`${count(found.all)} test queries, each tied to its evidence`}
      intro="Written for this project in the way employees type, not collected from real people. Select a row to see its reference answer and required facts."
    >
      <div className="filters">
        <div className={styles.search}>
          <Search label="Search by question, answer or ID" />
        </div>
        <Filter label="Domain" param="domain" all="All domains" options={options(filters.domain, DOMAINS)} clears={["open"]} />
        <Filter label="Expected outcome" param="outcome" all="All outcomes" options={options(filters.expected_outcome, OUTCOMES)} clears={["open"]} />
        <Filter label="Level" param="level" all="All levels" options={options(filters.difficulty, LEVELS)} clears={["open"]} />
        <Filter label="Split" param="split" all="Both splits" options={options(filters.split, SPLITS)} clears={["open"]} />
      </div>
      {params.document && (
        <p>
          Only queries that need the document <Link href={`/operations/documents/${encodeURIComponent(params.document)}`}>{params.document}</Link>.{" "}
          <Link href={address(PATH, params, { document: null, open: null, page: null })}>Show the queries of every document</Link>
        </p>
      )}
      {found.total === 0 ? (
        <Empty title="No queries match">
          None of the {count(found.all)} queries has this text and these filters. Try fewer words, or <Link href={PATH}>clear the search and every filter</Link>.
        </Empty>
      ) : (
        <>
          <DataTable
            caption="Test queries"
            rows={found.items}
            rowKey={(row) => row.code}
            current={open?.code}
            columns={[
              { label: "ID", width: "90px", cell: (row) => row.code },
              {
                label: "Question",
                cell: (row) => (
                  <>
                    <Link href={address(PATH, params, { open: open?.code === row.code ? null : row.code })} scroll={false} aria-expanded={open?.code === row.code}>
                      {row.question}
                    </Link>
                    {open?.code === row.code && <Evidence query={open} />}
                  </>
                ),
              },
              { label: "Level", width: "90px", cell: (row) => LEVELS[row.difficulty] },
              { label: "Outcome", width: "190px", cell: (row) => OUTCOMES[row.expected_outcome] },
              { label: "Split", width: "60px", cell: (row) => SPLITS[row.split] },
            ]}
          />
          <Pagination page={found.page} pages={found.pages} pageSize={found.page_size} total={found.total} noun="query" nouns="queries" />
        </>
      )}

      <h2>The test split is kept for release decisions</h2>
      <p>{found.split_rule}</p>
      {versions && <StartRun versions={versions} split="test" label="Score the test split" />}

      <h2 id="live">Live questions that failed review</h2>
      <p>
        An answer that an employee marked as not helpful, and that a reviewer then failed, can join the test queries. It always joins the dev
        split, because people have seen its answer. This makes a new version of the test set, and runs on two versions cannot be compared.
      </p>
      {live.length === 0 ? (
        <Empty title="None is waiting">
          Questions appear here after somebody fails them in <Link href="/console/review?run=live">Human review</Link>.
        </Empty>
      ) : (
        <DataTable
          caption="Live questions that failed review"
          rows={live}
          rowKey={(row) => row.question_id}
          columns={[
            {
              label: "Question",
              cell: (row) => (
                <>
                  {row.question}
                  <br />
                  <small>
                    {row.country ? (COUNTRIES[row.country] ?? row.country) : "Country not known"}, reviewed {localDay(row.reviewed_at)}
                    {row.stand_in && ", answered by a stand-in"}
                  </small>
                </>
              ),
            },
            {
              label: "Failed",
              cell: (row) => (
                <>
                  {row.failed.map((name) => DIMENSIONS[name] ?? name).join(", ")}
                  {row.note && (
                    <>
                      <br />
                      <small>{row.note}</small>
                    </>
                  )}
                </>
              ),
            },
            { label: "Next step", width: "190px", cell: (row) => (row.readable ? <AddLiveQuestion question={row} /> : "Waits for somebody who may see it") },
          ]}
        />
      )}
    </Screen>
  );
}

function Evidence({ query }: { query: Schema<"QueryDetail"> }) {
  return (
    <div className={`box quiet ${styles.detail}`} role="region" aria-label={`Evidence of ${query.code}`}>
      <b>Reference answer</b>
      <p>{query.reference_answer}</p>
      {query.facts.length > 0 && (
        <>
          <b>Required facts</b>
          <ul className={styles.plain}>
            {query.facts.map((fact, index) => (
              <li key={index}>
                <mark>{fact.quote}</mark> <small>{fact.ref}</small>
              </li>
            ))}
          </ul>
        </>
      )}
      <b>Sources</b>
      {query.sources.length === 0 ? (
        <p>None. The documents do not cover this.</p>
      ) : (
        <ul className={styles.plain}>
          {query.sources.map((source) => (
            <li key={source.ref}>
              <Link href={`/operations/documents/${source.ref.split("#")[0]}`}>{source.ref}</Link>
              {source.readable ? `: ${source.document_title}, ${source.heading}` : ": a document that you may not read"}
            </li>
          ))}
        </ul>
      )}
      <div>
        <Tag>{SPLITS[query.split]} split</Tag>
        <Tag>{query.origin === "live" ? "Asked by an employee" : "Synthetic"}</Tag>
        <Tag tone={query.verified ? "ink" : "plain"}>{query.verified ? `Checked by a person, ${localDay(query.verified_at)}` : "Not yet checked by a person"}</Tag>
        {query.has_forbidden_text && <Tag>Has text that no answer may contain</Tag>}
      </div>
    </div>
  );
}
