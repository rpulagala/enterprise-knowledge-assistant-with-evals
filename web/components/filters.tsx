"use client";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState, useTransition } from "react";
import { address, type Changes } from "@/lib/address";
import { count, plural } from "@/lib/format";

/** Filters, search and pages live in the address, so a view can be shared, reloaded and reached with the back button.
 *  The page reads them from `searchParams`. A changed filter returns to page 1. */
function useAddress() {
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const [waiting, start] = useTransition();
  const to = (changes: Changes) => address(path, params, changes);
  const go = (changes: Changes) =>
    start(() => router.replace(to({ page: null, ...changes }), { scroll: false }));
  return { params, to, go, waiting };
}

export type Option = { value: string; label: string; count: number };

/** A choice with the number of rows behind each option. `param` is its name in the address. Give `clears` for the names of
 *  other parameters that a change makes meaningless. */
export function Filter(props: { label: string; param: string; all?: string; total?: number; options: Option[]; clears?: string[] }) {
  const { params, go, waiting } = useAddress();
  const value = params.get(props.param) ?? "";
  const total = props.total ?? props.options.reduce((sum, option) => sum + option.count, 0);
  return (
    <select
      aria-label={props.label}
      value={value}
      aria-busy={waiting}
      onChange={(event) => go({ ...Object.fromEntries((props.clears ?? []).map((name) => [name, null])), [props.param]: event.target.value })}
    >
      {props.all && <option value="">{`${props.all} (${count(total)})`}</option>}
      {props.options.map((option) => (
        <option key={option.value} value={option.value} disabled={option.count === 0 && option.value !== value}>
          {`${option.label} (${count(option.count)})`}
        </option>
      ))}
    </select>
  );
}

export function Search({ label, param = "search" }: { label: string; param?: string }) {
  const { params, go } = useAddress();
  const current = params.get(param) ?? "";
  const [text, setText] = useState(current);
  const [seen, setSeen] = useState(current);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  if (current !== seen) {
    setSeen(current);
    if (current !== text.trim()) setText(current); // the back button changed it
  }
  useEffect(() => () => clearTimeout(timer.current), []);
  const search = (value: string) => {
    clearTimeout(timer.current);
    if (value.trim() !== current) go({ [param]: value.trim() || null });
  };
  return (
    <input
      type="search"
      aria-label={label}
      placeholder={label}
      maxLength={200}
      value={text}
      onChange={(event) => {
        const { value } = event.target;
        setText(value);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => search(value), 300);
      }}
      onKeyDown={(event) => event.key === "Enter" && search(text)}
    />
  );
}

/** "31 to 45 of 300 queries" with Previous and Next. */
export function Pagination(props: { page: number; pages: number; pageSize: number; total: number; noun: string; nouns?: string }) {
  const { to: linkTo } = useAddress();
  const { page, pages, pageSize, total } = props;
  if (total <= pageSize) return <p className="s">{plural(total, props.noun, props.nouns)}</p>;
  const link = (to: number, text: string) =>
    to < 1 || to > pages ? (
      <button type="button" disabled>
        {text}
      </button>
    ) : (
      <Link className="button" href={linkTo({ page: to === 1 ? null : String(to) })} scroll={false}>
        {text}
      </Link>
    );
  return (
    <nav className="pages" aria-label="Pages">
      {link(page - 1, "Previous")}
      {link(page + 1, "Next")}
      <span className="s" role="status">
        {count((page - 1) * pageSize + 1)} to {count(Math.min(page * pageSize, total))} of {plural(total, props.noun, props.nouns)}
      </span>
    </nav>
  );
}
