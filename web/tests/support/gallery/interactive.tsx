"use client";
import { useState } from "react";
import { Dialog, SpendDialog } from "@/components/dialog";
import { ApiError, api, call } from "@/lib/api/browser";

export function Interactive() {
  const [open, setOpen] = useState("");
  const [started, setStarted] = useState(0);
  return (
    <div className="row">
      <button type="button" onClick={() => setOpen("plain")}>
        Open dialog
      </button>
      <button type="button" className="go" onClick={() => setOpen("spend")}>
        Start a run
      </button>
      {started > 0 && <span role="status">Ceiling {started}</span>}
      <Dialog open={open === "plain"} onClose={() => setOpen("")} title="A dialog">
        <p>Some text.</p>
      </Dialog>
      <SpendDialog
        open={open === "spend"}
        onClose={() => setOpen("")}
        title="Start an evaluation run"
        loadEstimate={() => call(api.POST("/evaluation/runs/estimate", { body: { split: "dev", repetitions: 1 } }))}
        onStart={async (ceiling) => {
          if (ceiling === 13) throw new ApiError(409, "Another run of this version is going on.");
          setStarted(ceiling);
        }}
      >
        <p>This asks a paid model.</p>
      </SpendDialog>
    </div>
  );
}
