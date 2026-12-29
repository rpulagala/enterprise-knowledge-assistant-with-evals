"use client";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useOptimistic, useTransition } from "react";
import { address } from "@/lib/address";
import styles from "../console.module.css";

/** A choice kept in the address, for lists where a count beside each option would mean nothing. See Filter for the others. */
export function ParamSelect(props: {
  label: string;
  param: string;
  value: string;
  options: { value: string; label: string }[];
  clears?: string[];
}) {
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const [waiting, start] = useTransition();
  const [shown, setShown] = useOptimistic(props.value);
  return (
    <label className={styles.choice}>
      {props.label}
      <span className={styles.picker}>
        <select
          value={shown}
          aria-busy={waiting}
          onChange={(event) => {
            const { value } = event.target;
            const cleared = Object.fromEntries((props.clears ?? []).map((name) => [name, null]));
            start(() => {
              setShown(value);
              router.replace(address(path, Object.fromEntries(params), { ...cleared, [props.param]: value }), { scroll: false });
            });
          }}
        >
          {props.options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <span aria-hidden>{props.options.find((option) => option.value === shown)?.label}</span>
      </span>
    </label>
  );
}
