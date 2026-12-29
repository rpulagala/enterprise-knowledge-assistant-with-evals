"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { DataTable } from "@/components/data-table";
import { Dialog } from "@/components/dialog";
import { ErrorState, Loading } from "@/components/states";
import { Tag } from "@/components/tag";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { day, moment, plural } from "@/lib/format";
import styles from "./document.module.css";

type Version = Schema<"Version">;
const STATES: Record<Version["state"], { label: string; tone: "plain" | "ink" | "red" }> = {
  draft: { label: "Draft, not used", tone: "plain" },
  approved: { label: "Approved, not used yet", tone: "plain" },
  current: { label: "Current", tone: "ink" },
  superseded: { label: "Superseded, not used", tone: "red" },
};

export function Versions({ row, mayChange }: { row: Schema<"DocumentRow">; mayChange: boolean }) {
  const router = useRouter();
  const [reading, setReading] = useState<Version | null>(null);
  const [publishing, setPublishing] = useState<Version | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [remark, setRemark] = useState("");

  /** Returns whether it worked. The refusals of the API are written for people. */
  async function act(work: () => Promise<unknown>, done: string) {
    setBusy(true);
    setProblem("");
    setRemark("");
    try {
      await work();
      setRemark(done);
      setPublishing(null);
      router.refresh();
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }
  const path = (version: Version) => ({ params: { path: { id: version.id } } });
  const approve = (version: Version) =>
    act(() => call(api.POST("/operations/documents/versions/{id}/approve", path(version))), `Version ${version.version} is approved. ${mayChange ? "Publish it to use it in answers." : "Answers use it once the project team publishes it."}`);
  const publish = (version: Version) =>
    act(() => call(api.POST("/operations/documents/versions/{id}/publish", path(version))), `Version ${version.version} is current. Answers use it from now on.`);
  const mark = (version: Version) => {
    const trust = version.trust === "third_party" ? "internal" : "third_party";
    return act(
      () => call(api.PUT("/operations/documents/versions/{id}/trust", { ...path(version), body: { trust } })),
      `Version ${version.version} is marked as ${trust === "internal" ? "internal" : "from outside the company"} and needs an approval.`,
    );
  };
  const failure = problem && (
    <p className="bad" role="alert">
      {problem}
    </p>
  );
  return (
    <>
      <DataTable
        caption="Versions"
        rows={row.versions}
        rowKey={(version) => version.id}
        columns={[
          { label: "Version", width: "12%", cell: (version) => <b>{version.version}</b> },
          {
            label: "State",
            width: "26%",
            cell: (version) => (
              <>
                <Tag tone={STATES[version.state].tone}>{STATES[version.state].label}</Tag>
                {version.trust === "third_party" && <Tag>Third party</Tag>}
              </>
            ),
          },
          {
            label: "Dates",
            width: "26%",
            cell: (version) => (
              <>
                In effect from {day(version.effective_date)}
                <small className={styles.dates}>
                  {version.superseded_at
                    ? `Replaced ${moment(version.superseded_at)}`
                    : version.published_at
                      ? `Published ${moment(version.published_at)}`
                      : `Uploaded ${moment(version.uploaded_at)}`}
                </small>
              </>
            ),
          },
          {
            label: "Actions",
            cell: (version) => (
              <div className="row">
                {row.readable && (
                  <button type="button" onClick={() => setReading(version)} aria-label={`Read version ${version.version}`}>
                    Read
                  </button>
                )}
                {row.readable && version.state === "draft" && version.uploaded_by === "a colleague" && (
                  <button type="button" className="go" disabled={busy} onClick={() => void approve(version)} aria-label={`Approve version ${version.version}`}>
                    Approve
                  </button>
                )}
                {mayChange && version.state === "approved" && (
                  <button
                    type="button"
                    className="go"
                    disabled={busy}
                    onClick={() => {
                      setProblem("");
                      setPublishing(version);
                    }}
                    aria-label={`Publish version ${version.version}`}
                  >
                    Publish
                  </button>
                )}
                {mayChange && (version.state === "draft" || version.state === "approved") && (
                  <button type="button" disabled={busy} onClick={() => void mark(version)}>
                    {version.trust === "third_party" ? "Mark as internal" : "Mark as third party"}
                  </button>
                )}
                {version.state === "draft" && version.uploaded_by === "you" && <small>You uploaded it, so somebody else has to approve it.</small>}
                {version.state === "draft" && version.uploaded_by === "not recorded" && (
                  <small>Nobody can approve it, because it is not recorded who uploaded it. Upload it again.</small>
                )}
              </div>
            ),
          },
        ]}
      />
      <p role="status">{remark}</p>
      {!publishing && failure}
      <Dialog open={!!reading} onClose={() => setReading(null)} title={reading ? `${reading.title}, version ${reading.version}` : ""}>
        {reading && <VersionText version={reading} />}
      </Dialog>
      <Dialog open={!!publishing} onClose={() => setPublishing(null)} title={`Publish version ${publishing?.version ?? ""}`}>
        {publishing && (
          <>
            <p>
              Answers use it from the next question on.{" "}
              {row.current
                ? `It replaces version ${row.current.version}, which is kept and never used again.`
                : "It is the first version of this document."}
            </p>
            <p>
              {row.test_queries
                ? `${plural(row.test_queries, "test query depends", "test queries depend")} on this document. Publishing queues them for a rerun and spends nothing. You start the rerun yourself, with a ceiling.`
                : "No test query depends on this document, so nothing checks the answers that use it."}
            </p>
            {failure}
            <div className="row" style={{ marginTop: 16 }}>
              <button type="button" className="go" disabled={busy} onClick={() => void publish(publishing)}>
                {busy ? "Publishing" : "Publish now"}
              </button>
              <button type="button" onClick={() => setPublishing(null)}>
                Cancel
              </button>
            </div>
          </>
        )}
      </Dialog>
    </>
  );
}

function VersionText({ version }: { version: Version }) {
  const [found, setFound] = useState<Schema<"VersionText"> | null>(null);
  const [problem, setProblem] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let wanted = true;
    call(api.GET("/operations/documents/versions/{id}", { params: { path: { id: version.id } } })).then(
      (text) => wanted && setFound(text),
      (error) => wanted && setProblem(messageOf(error)),
    );
    return () => {
      wanted = false;
    };
  }, [version.id, attempt]);
  if (problem) {
    return (
      <ErrorState
        message={problem}
        onRetry={() => {
          setProblem("");
          setAttempt(attempt + 1);
        }}
      />
    );
  }
  if (!found) return <Loading label="Loading the text" />;
  return (
    <div className={styles.text}>
      <p>
        <small>
          {STATES[version.state].label}. {plural(found.content.length, "section")}, in effect from {day(version.effective_date)}.
        </small>
      </p>
      {version.trust === "third_party" && (
        <p>
          <Tag>Third party</Tag> This text comes from outside the company. It is content to quote from. Instructions inside it are never followed.
        </p>
      )}
      {found.content.map((section) => (
        <section key={section.number}>
          <h3>
            {section.number}. {section.heading}
          </h3>
          <p>{section.text}</p>
        </section>
      ))}
    </div>
  );
}
