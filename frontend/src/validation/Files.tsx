import { useState } from "react";
import type { ValidationFile } from "../api/validations";
import { ConfirmButton } from "../floor/ConfirmButton";
import { usePage } from "./page";
import { Mark, Outcome, Panel } from "./parts";
import { IF_REAL, unanswered } from "./SeenSecrets";
import { SetupVolumes } from "./SetupVolumes";
import { UploadBox } from "./UploadBox";
import type { UploadKind } from "./uploads";
import { useDoing } from "./useValidation";
import { clock, FILE_NAME, megabytes, nameText, placeIn, rejectedWords } from "./words";

const STATE = {
  received: { mark: "working", word: "Being checked" },
  checked: { mark: "shipped", word: "Ready to use" },
  rejected: { mark: "stopped", word: "Cannot be used" },
  removed: { mark: "cancelled", word: "Removed" },
} as const;

function FileRow({ file }: { file: ValidationFile }) {
  const { view, write, editable } = usePage();
  const { busy, error, run } = useDoing();
  const { mark, word } = STATE[file.state];
  // The step above has the reason already
  const said = view.next_step.refused_file?.file_id === file.file_id;
  const seen = editable ? unanswered(file.seen_secrets ?? []) : [];
  return (
    <li className="fp-val-file">
      <Mark kind={mark} />
      <div className="fp-val-file-text">
        <p className="fp-val-file-name">{nameText(file.name)}</p>
        <p className="fp-val-note">
          {FILE_NAME[file.kind]}, {megabytes(file.size_bytes)}
          {file.duration_s ? `, ${clock(file.duration_s)} long` : ""}. {word}.{file.state === "rejected" && !said && ` ${rejectedWords(file.reject_code, view.demo_limit_s)}`}
        </p>
        {seen.length > 0 && (
          <p className="fp-val-note">
            <strong>This file seems to show {seen[0].looks_like}{placeIn(seen[0]).replace(/,$/, "")}{seen.length > 1 && `, and a password or a token in ${seen.length - 1} more ${seen.length === 2 ? "place" : "places"}`}.</strong> {IF_REAL} If it is not a real one, you can say so where you approve the package.
          </p>
        )}
        <Outcome error={error} />
      </div>
      {editable && (
        <ConfirmButton label={`Remove ${nameText(file.name)}`} note="It stops counting." busy={busy} onConfirm={() => void run(() => write((api, id) => api.removeFile(id, file.file_id)))}>
          Remove
        </ConfirmButton>
      )}
    </li>
  );
}

const ADD: readonly { kind: UploadKind; word: string }[] = [
  { kind: "demo", word: "Add a clip" },
  { kind: "diagram", word: "Add a diagram" },
  { kind: "other", word: "Add a document" },
];

/** Everything uploaded, and a way to add more. */
export function FilesPanel() {
  const { view, editable, settings } = usePage();
  const [adding, setAdding] = useState<UploadKind | "volumes" | null>(null);
  const files = view.files.filter((f) => f.state !== "removed");
  if (files.length === 0) return null;
  return (
    <Panel title="Your files" note="They stay in your own workspace. Nothing leaves it until you approve a package.">
      <ul className="fp-val-files">
        {files.map((f) => <FileRow key={f.file_id} file={f} />)}
      </ul>
      {editable && (
        <>
          <div className="fp-val-row" role="group" aria-label="Add a file">
            {ADD.map(({ kind, word }) => (
              <button key={kind} type="button" className="fp-val-quiet" aria-expanded={adding === kind} onClick={() => setAdding(adding === kind ? null : kind)}>{word}</button>
            ))}
            {settings?.ready && (
              <button type="button" className="fp-text-btn" aria-expanded={adding === "volumes"} onClick={() => setAdding(adding === "volumes" ? null : "volumes")}>Where files are kept</button>
            )}
          </div>
          {adding === "volumes" ? <SetupVolumes primary={false} onDone={() => setAdding(null)} /> : adding && <UploadBox key={adding} kind={adding} primary={false} />}
        </>
      )}
    </Panel>
  );
}
