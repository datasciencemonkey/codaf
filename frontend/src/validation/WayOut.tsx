import { useEffect, useRef } from "react";
import type { ChecklistItem, ValidationFile, ValidationView } from "../api/validations";
import { ConfirmButton } from "../floor/ConfirmButton";
import { NewCheck } from "./NewCheck";
import { usePage } from "./page";
import { Outcome } from "./parts";
import { useDoing } from "./useValidation";
import { FILE_NAME, nameText } from "./words";

/**
 * What clears an item the evidence speaks against (#439). More proof beside it never does: a file
 * counts until it is removed, and code until a newer commit is read in a new check.
 */
export interface Against {
  /** The files that speak against it. An uploaded code bundle is one too. */
  files: ValidationFile[];
  /** The code of a repository does. */
  code: boolean;
  /** The one thing to do first. `upload`: there is no proof without that file yet. */
  main: "remove" | "code" | "upload" | null;
}

export function againstOf(view: ValidationView, item: ChecklistItem): Against {
  const against = item.evidence.filter((e) => e.answer === "contradicts");
  const { source_file_id: bundle } = view.cycle;
  const ids = against.map((e) => (e.source === "repo" ? bundle : e.file_id));
  const files = view.files.filter((f) => ids.includes(f.file_id));
  const code = bundle === null && against.some((e) => e.source === "repo");
  const main = files.length > 0 ? (item.unmet.length > 0 ? "upload" : "remove") : code ? "code" : null;
  return { files, code, main };
}

/** How many other items' titles are named before "and N more". */
const NAMED = 3;

function FileOut({ file, main }: { file: ValidationFile; main: boolean }) {
  const { view, write } = usePage();
  const { busy, error, run } = useDoing();
  const name = nameText(file.name);
  const kind = FILE_NAME[file.kind].toLowerCase();
  const others = view.items.filter((i) => i.status !== "not_applicable" && i.evidence.some((e) => e.file_id === file.file_id && e.answer === "supports"));
  const titles = others.slice(0, NAMED).map((i) => i.title).join(", ");
  const needed = file.kind === "demo" || file.kind === "diagram";
  const only = needed && view.files.filter((f) => f.kind === file.kind && (f.state === "received" || f.state === "checked")).length === 1;
  return (
    <li className="fp-val-out">
      <div className="fp-val-out-text">
        <p className="fp-val-file-name">{name}</p>
        <p className="fp-val-note">This {kind} speaks against the item, and counts until you remove it.</p>
        {others.length > 0 && (
          <p className="fp-val-note">
            Removing it also takes away what it shows for {others.length} other {others.length === 1 ? "item" : "items"}: {titles}{others.length > NAMED && ` and ${others.length - NAMED} more`}.
          </p>
        )}
        {only && <p className="fp-val-note">It is your only {kind}, so you will be asked for a new one.</p>}
      </div>
      <span className="fp-val-out-act" data-main={main || undefined}>
        <ConfirmButton label={`Remove ${name}`} note="It stops counting." busy={busy} onConfirm={() => void run(() => write((api, id) => api.removeFile(id, file.file_id)))}>
          Remove
        </ConfirmButton>
      </span>
      <Outcome error={error} />
    </li>
  );
}

export function WayOut({ item, primary }: { item: ChecklistItem; primary: boolean }) {
  const { view } = usePage();
  const { files, code, main } = againstOf(view, item);
  const box = useRef<HTMLDivElement>(null);
  // Removing one of two takes the focused button away: focus goes on to the next one
  const before = useRef(files.length);
  useEffect(() => {
    if (files.length < before.current && document.activeElement === document.body) box.current?.querySelector("button")?.focus();
    before.current = files.length;
  }, [files.length]);
  if (files.length === 0 && !code) return null;
  return (
    <div className="fp-val-outs" ref={box}>
      {files.length > 0 && (
        <ul className="fp-val-out-list" aria-label="Files that speak against it">
          {files.map((f, i) => <FileOut key={f.file_id} file={f} main={primary && main === "remove" && i === 0} />)}
        </ul>
      )}
      {code && (
        <>
          <p className="fp-val-note">
            Your code was read at commit <span className="fp-val-mono">{(view.cycle.commit_sha ?? item.evidence.find((e) => e.source === "repo" && e.answer === "contradicts")?.commit_sha)?.slice(0, 12)}</span>. Push your fix first. Then the newest commit is read in a new check.
          </p>
          <NewCheck primary={primary && main === "code"} />
        </>
      )}
      <p className="fp-val-note">Your package will still say what spoke against this item, and why it no longer counts. That does not stop you from sending.</p>
    </div>
  );
}
