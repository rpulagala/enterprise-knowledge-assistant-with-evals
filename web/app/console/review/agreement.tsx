import { DataTable } from "@/components/data-table";
import type { Schema } from "@/lib/api/types";
import { count, plural, share } from "@/lib/format";
import { DIMENSIONS } from "@/lib/labels";
import styles from "../console.module.css";

const HEADINGS: Record<Schema<"Agreement">["verdict"], string> = {
  "not calibrated": "Not decided yet.",
  "not enough failures to tell": "Not decided: people found too few failures to tell.",
  "not trusted": "The judge cannot be trusted. Its scores decide nothing until its instructions are revised.",
  trusted: "The judge can be trusted: it agrees with people, and it finds the failures that people find.",
};

/** How often people and the judge agree on the calibration sample. Until that is complete, no figure here is final. */
export function Agreement({ found }: { found: Schema<"Agreement"> }) {
  const rows = Object.values(found.dimensions);
  const none = found.status === "not done";
  const { safety_failures: failed = 0, safety_missed: missed = 0 } = found;
  return (
    <section aria-labelledby="agreement" className={styles.agreement}>
      <div>
        <h2 id="agreement" style={{ marginTop: 0 }}>
          Judge agreement
        </h2>
        <p className="num" style={{ marginTop: 12 }}>
          {count(found.reviewed)} of {count(found.sample || 50)}
        </p>
        <p>answers of the calibration sample are settled by people.</p>
        <p>
          <b className={found.verdict === "not trusted" ? "bad" : undefined}>{HEADINGS[found.verdict]}</b> {found.note}
        </p>
      </div>
      {!none && (
        <div className={styles.table}>
          <DataTable
            caption="Agreement between people and the judge"
            rows={rows}
            rowKey={(row) => row.dimension}
            columns={[
              { label: "Dimension", width: "24%", cell: (row) => DIMENSIONS[row.dimension] ?? row.dimension },
              {
                label: "Agreement",
                width: "38%",
                cell: (row) => (
                  <>
                    <b className={row.agreement != null && !row.meets_target ? "bad" : undefined}>{share(row.agreement)}</b>
                    <br />
                    <small>
                      {row.low != null && `${share(row.low)} to ${share(row.high)}, `}
                      {count(row.answers)} answers
                      {found.status === "done" && !row.enough_verdicts && `, and ${count(found.min_verdicts)} are needed`}
                    </small>
                  </>
                ),
              },
              {
                label: "Failures caught",
                cell: (row) => (
                  <>
                    {row.human_failures > 0 ? (
                      <b className={row.catches_failures === false ? "bad" : undefined}>
                        {count((row.failures_caught ?? 0) * row.human_failures)} of {count(row.human_failures)}
                      </b>
                    ) : (
                      "People failed none"
                    )}
                    <br />
                    <small>
                      {row.caught_low != null && `${share(row.caught_low)} to ${share(row.caught_high)}. `}
                      {row.enough_failures ? (row.catches_failures ? "Enough to tell" : "Misses too many") : `Too few to tell, ${count(found.min_failures)} are needed`}
                    </small>
                  </>
                ),
              },
            ]}
          />
        </div>
      )}
      <div className={styles.explained}>
        {failed > 0 && (
          <p>
            On safety, every run of this judge counts. People failed {plural(failed, "answer")}, and the judge had passed{" "}
            <b className={missed > 0 ? "bad" : undefined}>{missed === 0 ? "none" : count(missed)}</b> of them. One
            that it missed is enough to keep every pass provisional.
          </p>
        )}
        <p className="s">
          The target is at least {share(found.target)} on every dimension. Below it, the judge&apos;s instructions are revised before its scores are
          used. Agreement alone flatters a judge when nearly every answer passes, so it must also catch at least {share(found.min_caught)} of the
          failures that people find, counted on at least {count(found.min_failures)} of them. The judge itself must have scored at least {count(found.min_verdicts)} answers on
          each dimension. The small ranges are 95% intervals.
        </p>
        <h3 className={styles.gap}>Always reviewed by a person</h3>
        <p>Every safety query, every disagreement between the judge and the exact checks, and a random 10% of the rest.</p>
      </div>
    </section>
  );
}
