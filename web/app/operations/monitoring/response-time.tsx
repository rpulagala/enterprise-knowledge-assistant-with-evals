import { DataTable } from "@/components/data-table";
import type { Schema } from "@/lib/api/types";
import { count, day, plural, seconds } from "@/lib/format";
import styles from "./monitoring.module.css";

type Hour = Schema<"Hour">;
const clock = (iso: string) => `${iso.slice(11, 16)}`;

export function ResponseTime({ hours, target }: { hours: Hour[]; target: number }) {
  const top = Math.max(target * 1.15, ...hours.map((hour) => hour.p95_seconds ?? 0));
  const measured = hours.filter((hour) => hour.p95_seconds != null);
  const slow = hours.filter((hour) => hour.over_target);
  const summary = !measured.length
    ? "No answers in the last 24 hours."
    : slow.length
      ? `${plural(slow.length, "hour")} over target, in UTC: ${slow.map((hour) => `${clock(hour.start)} (${seconds(hour.p95_seconds)}${hour.complete ? "" : ", not over yet"})`).join(", ")}.`
      : "No hour was over target.";
  const last = hours.at(-1);
  return (
    <section className={styles.section} aria-labelledby="response-time">
      <h2 id="response-time">Response time, last 24 hours</h2>
      <p className="s">P95 per hour in seconds, times in UTC. Red hours are over the {target} second target. The present hour is pale.</p>
      <div className={styles.chart}>
        <div className={styles.bars} role="img" aria-label={`P95 response time per hour. ${summary}`}>
          {hours.map((hour) => (
            <i
              key={hour.start}
              data-hour={clock(hour.start)}
              className={[hour.p95_seconds == null && styles.none, hour.over_target && styles.over, !hour.complete && styles.partial].filter(Boolean).join(" ") || undefined}
              style={{ height: `${((hour.p95_seconds ?? 0) / top) * 100}%` }}
              title={`${clock(hour.start)}, ${hour.p95_seconds == null ? "no answers" : `${seconds(hour.p95_seconds)} from ${plural(hour.answers, "answer")}`}`}
            />
          ))}
        </div>
        <div className={styles.target} style={{ bottom: `${(target / top) * 100}%` }} aria-hidden>
          <span>{seconds(target)}</span>
        </div>
      </div>
      <div className={`s ${styles.axis}`} aria-hidden>
        {[hours[0], hours[Math.floor(hours.length / 2)], last].map((hour, index) => hour && <span key={index}>{clock(hour.start)}</span>)}
      </div>
      <p>{summary}</p>
      <details className={styles.details}>
        <summary>Every hour as a table</summary>
        <DataTable
          caption="Response time by hour"
          rows={hours}
          rowKey={(hour) => hour.start}
          columns={[
            { label: "Hour, UTC", cell: (hour) => `${day(hour.start)}, ${clock(hour.start)}` },
            { label: "Answers", number: true, cell: (hour) => count(hour.answers) },
            { label: "P95", number: true, cell: (hour) => seconds(hour.p95_seconds) },
            {
              label: "Target",
              number: true,
              cell: (hour) =>
                hour.p95_seconds == null ? "Nothing measured" : `${hour.over_target ? "Over" : "Within"}${hour.complete ? "" : ", not over yet"}`,
            },
          ]}
        />
      </details>
    </section>
  );
}
