"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Dialog } from "@/components/dialog";
import { api, ApiError, call, messageOf } from "@/lib/api/browser";
import type { Schema } from "@/lib/api/types";

const LONGEST = 200_000; // characters, the same limit as the API
const EXAMPLE = `---
id: hr-06
title: Learning and Development
domain: hr
owner: People Operations
version: 2.0
status: current
effective: 2026-01-31
audience: all_employees
---
## 1. First section
The text of the section.`;

export function Upload({ label = "Upload a document" }: { label?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="go" onClick={() => setOpen(true)}>
        {label}
      </button>
      <Dialog open={open} onClose={() => setOpen(false)} title="Upload a document">
        <UploadForm onClose={() => setOpen(false)} />
      </Dialog>
    </>
  );
}

function UploadForm({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [stored, setStored] = useState<Schema<"Uploaded"> | null>(null);

  async function send(form: FormData) {
    setBusy(true);
    setProblem("");
    try {
      const file = form.get("file") as File;
      const content = await file.text();
      if (!content.trim()) throw new ApiError(422, "The file is empty.");
      if (content.length > LONGEST) throw new ApiError(422, `The file can have at most ${LONGEST.toLocaleString("en-US")} characters.`);
      setStored(await call(api.POST("/operations/documents/versions", { body: { content, trust: form.get("outside") ? "third_party" : null } })));
      router.refresh();
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  }

  if (stored) {
    return (
      <div role="status">
        <p>
          Version {stored.version.version} of <b>{stored.version.title}</b> is stored as a draft. Answers do not use it until somebody
          else approves it, a reviewer or a colleague on the project team, and it is published. You cannot approve your own upload.
        </p>
        {stored.notes.map((note) => (
          <p key={note}>{note}</p>
        ))}
        <div className="row" style={{ marginTop: 16 }}>
          <Link className="button go" href={`/operations/documents/${stored.code}`} onClick={onClose}>
            Open the document
          </Link>
        </div>
      </div>
    );
  }
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void send(new FormData(event.currentTarget));
      }}
    >
      <p>
        A Markdown file. The <code>id</code> in it says which document it belongs to, and a new <code>id</code> adds a document. The old version stays
        in use until the new one is published. Use a new version number, because an upload never replaces a version that somebody approved.
      </p>
      <label>
        File
        <input type="file" name="file" accept=".md,.markdown,text/markdown,text/plain" required />
      </label>
      <label style={{ marginTop: 14 }}>
        <input type="checkbox" name="outside" />
        It comes from outside the company
      </label>
      <details style={{ marginTop: 14 }}>
        <summary>What the file looks like</summary>
        <pre>{EXAMPLE}</pre>
      </details>
      {problem && (
        <p className="bad" role="alert">
          {problem}
        </p>
      )}
      <div className="row" style={{ marginTop: 16 }}>
        <button type="submit" className="go" disabled={busy}>
          {busy ? "Uploading" : "Upload as a draft"}
        </button>
        <button type="button" onClick={onClose}>
          Cancel
        </button>
      </div>
    </form>
  );
}
