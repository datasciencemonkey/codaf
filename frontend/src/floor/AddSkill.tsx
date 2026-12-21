import { useEffect, useId, useRef, useState } from "react";
import type { SkillInput } from "../api/skills";
import type { AgentView } from "../api/types";
import { AgentText } from "./ApprovalCard";
import { SOURCE_KIND_LABEL, size } from "./agentSheetText";

type Source = SkillInput["source"];

/**
 * The upload cap when the view does not say (a backend before #233): `skills/bundle.py`
 * `MAX_ARCHIVE_BYTES`. The view's `max_upload_bytes` wins.
 */
const DEFAULT_MAX_UPLOAD = 700 * 1024;

const SOURCES: Source[] = ["upload", "git", "uc"];

/** The file's bytes as base64 (FileReader: it reads any Blob, in every browser). */
async function fileBase64(file: File): Promise<string> {
  const buf = await new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(file);
  });
  const bytes = new Uint8Array(buf);
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

/**
 * "Add a skill" (spec §2.7): an upload, a GitHub URL or a catalog name, then "Check skill".
 * The check only validates; nothing is added until the owner approves the review it makes.
 */
export function AddSkill({
  location,
  maxUploadBytes,
  busy,
  error,
  onCheck,
}: {
  location: AgentView["skills_location"];
  /** `AgentView.max_upload_bytes`: the largest file an upload may send. */
  maxUploadBytes: number | null;
  busy: boolean;
  error: string | null;
  /** Resolves true when the check passed (the review is then listed). */
  onCheck(input: SkillInput): Promise<boolean>;
}) {
  const formId = useId();
  const reasonId = useId();
  const [open, setOpen] = useState(false);
  const [source, setSource] = useState<Source>("upload");
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);

  // Opened, focus goes to the chosen source
  useEffect(() => {
    if (open) form.current?.querySelector<HTMLInputElement>("input[type=radio]:checked")?.focus();
  }, [open]);

  /** Cancel hands focus back to the opener; a passed check leaves it to the new review. */
  const close = (refocus: boolean) => {
    setOpen(false);
    setFile(null);
    setUrl("");
    setName("");
    setProblem(null);
    if (refocus) window.setTimeout(() => opener.current?.focus(), 0);
  };

  const ready = source === "upload" ? file !== null : (source === "git" ? url : name).trim() !== "";

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setProblem(null);
    let input: SkillInput;
    if (source === "upload") {
      if (!file) return;
      const cap = maxUploadBytes ?? DEFAULT_MAX_UPLOAD;
      if (file.size > cap) return setProblem(`Uploads can be at most ${size(cap)}.`);
      input = { source, filename: file.name, content_base64: await fileBase64(file) };
    } else if (source === "git") {
      input = { source, url: url.trim() };
    } else {
      input = { source, name: name.trim() };
    }
    if (await onCheck(input)) close(false);
  };

  if (!open) {
    return (
      <div className="fp-add">
        <button
          ref={opener}
          type="button"
          className="fp-add-open"
          aria-expanded={false}
          aria-describedby={location.can_write ? undefined : reasonId}
          disabled={!location.can_write}
          onClick={() => setOpen(true)}
        >
          <span aria-hidden="true">+</span> Add a skill
        </button>
        <span className="fp-muted" id={reasonId}>
          {location.can_write ? "Upload · GitHub URL · Catalog name" : (location.blocked_reason ?? "Sign in with a code first.")}
        </span>
      </div>
    );
  }

  const shown = problem ?? error;
  return (
    <form ref={form} className="fp-add-form" id={formId} aria-labelledby={`${formId}-title`} onSubmit={(e) => void submit(e)}>
      <p className="fp-label" id={`${formId}-title`}>
        Add a skill
      </p>
      <div className="fp-seg" role="radiogroup" aria-label="Where the skill comes from">
        {SOURCES.map((s) => (
          <label className="fp-seg-opt" key={s}>
            <input
              type="radio"
              name={`${formId}-source`}
              value={s}
              checked={source === s}
              onChange={() => {
                setSource(s);
                setFile(null);
                setProblem(null);
              }}
            />
            <span>{SOURCE_KIND_LABEL[s]}</span>
          </label>
        ))}
      </div>
      {source === "upload" && (
        <label className="fp-add-field">
          <span>A .zip that contains SKILL.md, or a SKILL.md file</span>
          <input
            className="fp-add-file"
            type="file"
            accept=".zip,.md,application/zip,text/markdown"
            onChange={(e) => setFile(e.currentTarget.files?.[0] ?? null)}
          />
        </label>
      )}
      {source === "git" && (
        <div className="fp-add-field">
          <label htmlFor={`${formId}-field`}>GitHub URL</label>
          <input
            id={`${formId}-field`}
            className="fp-add-input"
            type="url"
            value={url}
            spellCheck={false}
            autoComplete="off"
            placeholder="https://github.com/owner/repo/tree/main/skills/name"
            aria-describedby={`${formId}-hint`}
            onChange={(e) => setUrl(e.target.value)}
          />
          <span className="fp-muted" id={`${formId}-hint`}>
            A repo, or a folder in one.
          </span>
        </div>
      )}
      {source === "uc" && (
        <div className="fp-add-field">
          <label htmlFor={`${formId}-field`}>Catalog name</label>
          <input
            id={`${formId}-field`}
            className="fp-add-input"
            value={name}
            spellCheck={false}
            autoComplete="off"
            placeholder="catalog.schema.skill"
            aria-describedby={`${formId}-hint`}
            onChange={(e) => setName(e.target.value)}
          />
          <span className="fp-muted" id={`${formId}-hint`}>
            A skill already in Unity Catalog.
          </span>
        </div>
      )}
      <p className="fp-muted">PartyFact checks the files and never runs them. Nothing is added until you approve it.</p>
      {shown && (
        <p className="fp-sheet-error" role="alert">
          <AgentText text={shown} />
        </p>
      )}
      <div className="fp-add-actions">
        <button type="button" className="fp-text-btn" onClick={() => close(true)}>
          Cancel
        </button>
        <button type="submit" className="fp-add-check" disabled={!ready || busy} aria-busy={busy || undefined}>
          {busy ? "Checking…" : "Check skill"}
        </button>
      </div>
    </form>
  );
}
