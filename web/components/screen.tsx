import type { ReactNode } from "react";
import { SampleLabel } from "./tag";
import { ViewerTimeZone } from "./viewer-time-zone";

/** The frame of every screen: the heavy rule, the only h1 and the introduction. `label` is the dashed red remark. */
export function Screen(props: { title: ReactNode; intro?: ReactNode; label?: ReactNode; children?: ReactNode }) {
  return (
    <div className="screen">
      <header>
        <h1>{props.title}</h1>
        {props.intro && <p>{props.intro}</p>}
        {props.label && <SampleLabel>{props.label}</SampleLabel>}
      </header>
      {props.children}
      <ViewerTimeZone />
    </div>
  );
}
