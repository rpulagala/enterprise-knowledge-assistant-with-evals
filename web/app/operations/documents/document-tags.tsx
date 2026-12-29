import { Tag } from "@/components/tag";
import type { Schema } from "@/lib/api/types";
import { plural } from "@/lib/format";
import { GROUP_NAMES } from "@/lib/labels";

type Row = Schema<"DocumentRow">;

export const groupName = (group: string) => GROUP_NAMES[group] ?? group;
export const readers = (groups: string[]) => (groups.length ? `${groups.map(groupName).join(", ")} only` : "Nobody can read it");

/** Everything about the state of a document that a person should notice in the list. */
export function DocumentTags({ row }: { row: Row }) {
  const waiting = row.versions.filter((version) => version.state === "draft" || version.state === "approved");
  const old = row.versions.filter((version) => version.state === "superseded").length;
  return (
    <>
      {!row.readable ? <Tag>Not open to you</Tag> : row.current ? <Tag tone="ink">Current</Tag> : <Tag tone="red">Not published</Tag>}
      {row.restricted && <Tag tone="red">{readers(row.groups)}</Tag>}
      {row.trust === "third_party" && <Tag>Third party</Tag>}
      {row.untested && <Tag tone="red">No test queries</Tag>}
      {waiting.map((version) => (
        <Tag key={version.id}>
          {version.version} {version.state === "draft" ? "waits for approval" : "approved, not published"}
        </Tag>
      ))}
      {row.rerun && <Tag tone="red">Rerun waiting</Tag>}
      {old > 0 && <Tag>{plural(old, "old version")}, not used</Tag>}
    </>
  );
}
