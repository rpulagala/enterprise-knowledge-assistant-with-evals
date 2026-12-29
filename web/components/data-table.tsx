import type { Key, ReactNode } from "react";

export type Column<Row> = { label: string; cell: (row: Row) => ReactNode; number?: boolean; width?: string };

/** A table that becomes labelled blocks on a phone. The roles are written out because `display: grid` removes them there.
 *  To make a row open something, return a link or <button className="link"> from its first cell and set `current`.
 *  Works in server and client components. Columns hold functions, so define them on the same side as the table. */
export function DataTable<Row>(props: {
  caption: string;
  columns: Column<Row>[];
  rows: readonly Row[];
  rowKey: (row: Row) => Key;
  current?: Key | null;
}) {
  return (
    <table className="stack" role="table">
      <caption className="hidden">{props.caption}</caption>
      <thead role="rowgroup">
        <tr role="row">
          {props.columns.map((column) => (
            <th key={column.label} role="columnheader" scope="col" className={column.number ? "n" : undefined} style={{ width: column.width }}>
              {column.label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody role="rowgroup">
        {props.rows.map((row) => {
          const key = props.rowKey(row);
          return (
            <tr key={key} role="row" aria-current={props.current != null && key === props.current ? true : undefined}>
              {props.columns.map((column) => (
                <td key={column.label} role="cell" data-label={column.label} className={column.number ? "n" : undefined}>
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
