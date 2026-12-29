"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { SpendDialog } from "@/components/dialog";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { dollars, plural } from "@/lib/format";

const estimate = (version: number) => call(api.GET("/operations/reruns/{version_id}/estimate", { params: { path: { version_id: version } } }));

/** The queue after publishing. Nothing runs until a person gives a ceiling. */
export function Rerun({ rerun, mayChange }: { rerun: Schema<"Rerun"> | null; mayChange: boolean }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [started, setStarted] = useState<Schema<"Started"> | null>(null);
  if (started && !rerun) {
    return (
      <div className="box quiet" role="status" style={{ marginTop: 16 }}>
        <p>
          Run {started.run_id} has started and stops at {dollars(Number(started.max_cost_usd))}. Its scores appear on the{" "}
          <Link href={`/console/scorecard?run=${started.run_id}`}>Scorecard</Link>.
        </p>
      </div>
    );
  }
  if (!rerun) return null;
  const dev = rerun.dev_queries.length;
  const version = rerun.version ? `version ${rerun.version}` : "the new version"; // its number is hidden from who may not read it
  return (
    <section className="box" aria-label="Rerun waiting" style={{ marginTop: 16 }}>
      <h2 style={{ fontSize: 17 }}>Rerun waiting</h2>
      <p>
        {dev
          ? `${plural(dev, "dev query depends", "dev queries depend")} on ${version} and ${dev === 1 ? "has" : "have"} not been scored with it. Nothing has started.`
          : `No dev query depends on ${version}.`}
        {rerun.test_queries_held > 0 &&
          ` ${plural(rerun.test_queries_held, "test query", "test queries")} ${rerun.test_queries_held === 1 ? "is" : "are"} held back, because the test split is scored only at a release decision.`}
      </p>
      {dev > 0 && (
        <details>
          <summary>Which dev queries</summary>
          <p>{rerun.dev_queries.join(", ")}</p>
        </details>
      )}
      {dev > 0 && mayChange && (
        <>
          <Cost version={rerun.version_id} />
          <button type="button" className="go" onClick={() => setOpen(true)}>
            Start the rerun
          </button>
          <SpendDialog
            open={open}
            onClose={() => setOpen(false)}
            title="Start the rerun"
            startLabel="Start the rerun"
            loadEstimate={() => estimate(rerun.version_id)}
            onStart={async (ceiling) => {
              setStarted(
                await call(
                  api.POST("/operations/reruns/{version_id}/start", {
                    params: { path: { version_id: rerun.version_id } },
                    body: { max_cost_usd: ceiling },
                  }),
                ),
              );
              router.refresh();
            }}
          >
            <p>
              This asks the live version {plural(dev, "question")} again and has the answers scored. It costs money.
            </p>
          </SpendDialog>
        </>
      )}
    </section>
  );
}

function Cost({ version }: { version: number }) {
  const [text, setText] = useState("Working out the cost.");
  useEffect(() => {
    let wanted = true;
    estimate(version).then(
      (found) => wanted && setText(`A rerun would cost about ${dollars(found.total_usd)}, based on ${found.basis}.`),
      (error) => wanted && setText(`The cost is not known. ${messageOf(error)}`),
    );
    return () => {
      wanted = false;
    };
  }, [version]);
  return <p>{text}</p>;
}
