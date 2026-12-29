"use client";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useOptimistic, useRef, useState, useTransition, type ReactNode } from "react";
import { api, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";
import { count } from "@/lib/format";
import { CAUSES } from "@/lib/labels";
import { address } from "@/lib/address";
import styles from "../console.module.css";
import own from "./failures.module.css";

type Cause = Schema<"CauseBody">["cause"];

/** One button for each cause that occurs, with its count. */
export function CauseFilter({ value, total, causes }: { value: string; total: number; causes: Schema<"CauseCount">[] }) {
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const [waiting, start] = useTransition();
  const [shown, setShown] = useOptimistic(value);
  const button = (cause: string, name: string, n: number) => (
    <button
      key={cause}
      type="button"
      aria-pressed={shown === cause}
      onClick={() =>
        start(() => {
          setShown(cause);
          router.replace(address(path, Object.fromEntries(params), { cause, open: null, code: null, page: null }), { scroll: false });
        })
      }
    >
      {name} ({count(n)})
    </button>
  );
  return (
    <div className="row" role="group" aria-label="Cause" aria-busy={waiting}>
      {button("", "All", total)}
      {causes.map((cause) => button(cause.cause, CAUSES[cause.cause], cause.count))}
    </div>
  );
}

/** The details beside the list. On a narrow screen they are below it, so choosing a failure moves there. */
export function Panel({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  const panel = useRef<HTMLElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const before = useRef(id);
  const [more, setMore] = useState(false);
  const measure = () => {
    const box = panel.current;
    const below = !!box && getComputedStyle(box).overflowY === "auto" && box.scrollHeight - box.clientHeight - box.scrollTop > 24;
    setMore(below);
    return below;
  };
  const down = () => {
    panel.current?.scrollBy({ top: panel.current.clientHeight * 0.75 });
    if (!measure()) panel.current?.focus({ preventScroll: true }); // the button goes, and the focus must not go with it
  };
  useEffect(() => {
    const sizes = new ResizeObserver(measure); // it also reports the first size
    if (panel.current) sizes.observe(panel.current);
    if (content.current) sizes.observe(content.current);
    window.addEventListener("resize", measure);
    return () => {
      sizes.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, []);
  useEffect(() => {
    if (before.current === id) return;
    before.current = id;
    panel.current?.scrollTo({ top: 0 });
    if (window.matchMedia("(max-width: 860px)").matches) {
      // focus() alone scrolls only until some of the panel shows, which can leave its heading under the menu.
      panel.current?.scrollIntoView({ block: "start" });
      panel.current?.focus({ preventScroll: true });
    }
  }, [id]);
  return (
    <aside ref={panel} tabIndex={-1} className={`box ${styles.panel} ${styles.quietly}`} aria-label={label} onScroll={measure}>
      <div ref={content} className={own.content}>
        {children}
      </div>
      {more && (
        <div className={own.edge}>
          <button type="button" onClick={down}>
            More below
          </button>
        </div>
      )}
    </aside>
  );
}

/** A person names the cause that the rules could not, or corrects it. */
export function SetCause({ run, failure }: { run: number; failure: Schema<"FailureRow"> }) {
  const router = useRouter();
  const [problem, setProblem] = useState("");
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  async function save(cause: Cause) {
    setBusy(true);
    setProblem("");
    setSaved(false);
    try {
      await call(
        api.PUT("/evaluation/runs/{id}/failures/{code}/cause", {
          params: { path: { id: run, code: failure.code } },
          body: { cause, repetition: failure.repetition },
        }),
      );
      setSaved(true);
      router.refresh();
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }
  return (
    <form
      className={styles.fact}
      onSubmit={(event) => {
        event.preventDefault();
        void save(new FormData(event.currentTarget).get("cause") as Cause);
      }}
    >
      <label>
        {failure.needs_person ? "No rule explains this one. Name the cause" : "Correct the cause"}
        <select name="cause" key={failure.cause} defaultValue={failure.cause ?? failure.suggestion ?? ""} required>
          <option value="" disabled>
            Choose a cause
          </option>
          {Object.entries(CAUSES).map(
            ([cause, name]) =>
              cause !== "needs_person" && (
                <option key={cause} value={cause}>
                  {name}
                </option>
              ),
          )}
        </select>
      </label>
      <div className="row" style={{ marginTop: 8 }}>
        <button type="submit" disabled={busy}>
          Save the cause
        </button>
        {saved && <span role="status">Saved.</span>}
        {problem && (
          <span className="bad" role="alert">
            {problem}
          </span>
        )}
      </div>
    </form>
  );
}
