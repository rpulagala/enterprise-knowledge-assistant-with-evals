import type { Metadata } from "next";
import Link from "next/link";
import { DataTable } from "@/components/data-table";
import { Screen } from "@/components/screen";
import { Empty } from "@/components/states";
import { api, call } from "@/lib/api/server";
import { count, plural } from "@/lib/format";
import { DOMAINS } from "@/lib/labels";
import { openScreen } from "@/lib/open-screen";
import { DocumentTags } from "./document-tags";
import { Upload } from "./upload";

export const metadata: Metadata = { title: "Documents" };

export default async function Page() {
  const { viewer, blocked } = await openScreen("/operations/documents");
  if (blocked) return blocked;
  const { documents, dataset } = await call((await api()).GET("/operations/documents"));
  const untested = documents.filter((row) => row.untested).length;
  const waiting = documents.filter((row) => row.rerun).length;
  return (
    <Screen title="Documents" intro="What the assistant may use, who may see it and how well each document is tested.">
      <div className="filters">
        {viewer.role === "project_team" ? <Upload /> : <span className="s">The project team uploads and publishes. You can approve what somebody else uploaded.</span>}
        <span className="s">
          {plural(documents.length, "document")}
          {dataset && (untested ? `, ${count(untested)} without a test query` : ", each with at least one test query")}
          {waiting > 0 && `, ${plural(waiting, "rerun")} waiting`}
        </span>
      </div>
      {documents.length ? (
        <DataTable
          caption="Documents"
          rows={documents}
          rowKey={(row) => row.code}
          columns={[
            {
              label: "Document",
              width: "42%",
              cell: (row) => (
                <>
                  <Link href={`/operations/documents/${row.code}`}>
                    <b>{row.title ?? row.code}</b>
                  </Link>
                  <br />
                  <small>
                    {row.title && `${row.code}, `}
                    {DOMAINS[row.domain] ?? row.domain}
                    {!row.title && ", title hidden because you may not read it"}
                  </small>
                </>
              ),
            },
            { label: "Sections", width: "12%", cell: (row) => count(row.sections) },
            { label: "Test uses", width: "12%", cell: (row) => count(row.test_queries) },
            { label: "State", cell: (row) => <DocumentTags row={row} /> },
          ]}
        />
      ) : (
        <Empty title="No documents yet">Upload the first one, or load the corpus folder.</Empty>
      )}
    </Screen>
  );
}
