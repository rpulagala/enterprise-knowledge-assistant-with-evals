import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Screen } from "@/components/screen";
import { api, call } from "@/lib/api/server";
import { count, plural } from "@/lib/format";
import { DOMAINS } from "@/lib/labels";
import { openScreen } from "@/lib/open-screen";
import { DocumentTags } from "../document-tags";
import { Upload } from "../upload";
import { Access } from "./access";
import styles from "./document.module.css";
import { Rerun } from "./rerun";
import { Versions } from "./versions";

export const metadata: Metadata = { title: "Documents" };

export default async function Page({ params }: { params: Promise<{ code: string }> }) {
  const { viewer, blocked } = await openScreen("/operations/documents");
  if (blocked) return blocked;
  const { code } = await params;
  const { documents, groups } = await call((await api()).GET("/operations/documents"));
  const row = documents.find((document) => document.code === code);
  if (!row) notFound();
  const project = viewer.role === "project_team";
  const mayChange = project && row.readable; // nobody changes a document that they may not read. The API refuses it as well
  return (
    <>
      <Link className={styles.back} href="/operations/documents">
        All documents
      </Link>
      <Screen title={row.title ?? row.code} intro={`${row.title ? `${row.code}, ` : ""}${DOMAINS[row.domain] ?? row.domain}.${row.owner ? ` Owned by ${row.owner}.` : ""}`}>
        <div>
          <DocumentTags row={row} />
        </div>
        {!row.readable && (
          <p>
            You are not in a group that may read this document, so its title, owner, versions and text are hidden here as well.
            {project && " Only a member of the project team who may read it can upload or publish a version, or change who may read it."}
          </p>
        )}
        <Rerun rerun={row.rerun} mayChange={project} />
        {row.readable && (
          <>
            <h2>Versions</h2>
            <p>A new version takes two people. One uploads it, somebody else approves it, and then the project team publishes it.</p>
            <Versions row={row} mayChange={mayChange} />
          </>
        )}
        {mayChange && (
          <div style={{ marginTop: 16 }}>
            <Upload label="Upload a new version" />
          </div>
        )}
        <div className="two" style={{ marginTop: 36 }}>
          <section>
            <h2 className={styles.first}>Access</h2>
            <Access code={row.code} groups={row.groups} all={groups} mayChange={mayChange} />
          </section>
          <section>
            <h2 className={styles.first}>Test coverage</h2>
            <p>
              {row.untested
                ? "No test query depends on this document. Mistakes in answers that use it would go unnoticed."
                : `${plural(row.test_queries, "test query needs", "test queries need")} this document. ${row.sections_tested > row.sections ? `They cover ${plural(row.sections_tested, "section")}` : `They cover ${count(row.sections_tested)} of ${plural(row.sections, "section")}`}.`}
            </p>
            {!row.untested && (
              <p>
                <Link href={`/console/queries?document=${row.code}`}>Open {row.test_queries === 1 ? "this test query" : "these test queries"}</Link>
              </p>
            )}
          </section>
        </div>
      </Screen>
    </>
  );
}
