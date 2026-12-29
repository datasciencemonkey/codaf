import { useEffect, useRef } from "react";
import type { ChecklistItem, ValidationFile, ValidationView } from "../api/validations";
import { ConfirmButton } from "../floor/ConfirmButton";
import { CheckAgain } from "./Item";
import { NewCheck } from "./NewCheck";
import { usePage } from "./page";
import { Outcome } from "./parts";
import { useDoing } from "./useValidation";
import { FILE_NAME, nameText } from "./words";

/**
 * What clears an item the evidence speaks against (#439). More proof beside it never does: a file
 * counts until it is removed, and code until the code that is named now was read for the item (#560).
 */
export interface Against {
  /** The files that speak against it. The uploaded code bundle that is named now is one too. */
  files: ValidationFile[];
  /** Other code does, at this commit. `older`: it is the last code that was read, and not known to be the one named now. */
  code: { commit: string; older: boolean } | null;
}

export function againstOf(view: ValidationView, item: ChecklistItem): Against {
  const against = item.evidence.filter((e) => e.answer === "contradicts");
  const { source_file_id: bundle, commit_sha } = view.cycle;
  const said = against.find((e) => e.source === "repo")?.commit_sha ?? null;
  const older = said !== commit_sha;
  const ids = against.map((e) => (e.source === "repo" ? (older ? null : bundle) : e.file_id));
  const files = view.files.filter((f) => ids.includes(f.file_id));
  const code = said !== null && (older || bundle === null) ? { commit: said, older } : null;
  return { files, code };
}

/** How many other items' titles are named before "and N more". */
const NAMED = 3;

function FileOut({ file }: { file: ValidationFile }) {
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
      <span className="fp-val-out-act">
        <ConfirmButton label={`Remove ${name}`} note="It stops counting." busy={busy} onConfirm={() => void run(() => write((api, id) => api.removeFile(id, file.file_id)))}>
          Remove
        </ConfirmButton>
      </span>
      <Outcome error={error} />
    </li>
  );
}

/** Why the look-up of the named code failed, where its name or its access can be the reason (`repo_source.PROBLEMS`). */
const WRONG_NAME: readonly (string | null)[] = ["private_or_missing", "commit_not_found", "no_head", "bad_commit", "not_public_github"];

/** What an item needs whose finding is about other code than the one named now. The view does not say which code that was, only its
 * commit, so nothing here says that a bundle can be removed for it. */
function OlderCode({ commit }: { commit: string }) {
  const { view } = usePage();
  const { repo, source_file_id: bundle } = view.cycle;
  const named = repo !== null || bundle !== null;
  const review = view.work.filter((w) => w.kind === "repo_review" && w.file_id === bundle).at(-1);
  const comes = named && review !== undefined && ["ready", "running", "waiting"].includes(review.state);
  return (
    <>
      <p className="fp-val-note">
        This is about the last code that was read, commit <span className="fp-val-mono">{commit.slice(0, 12)}</span>.
        {!named && " Point to the public repository that your code is in now."}
        {comes && " The code you point to now is not read yet. If it is fixed there, this clears by itself."}
        {named && !comes && ` The code you point to now was not compared with this item. ${repo !== null && WRONG_NAME.includes(review?.error_code ?? null) ? "Make sure that the repository is public and its name is right, then check it again." : "Check it again."}`}
      </p>
      {named && !comes && <CheckAgain primary={false} label="Check my code again" />}
    </>
  );
}

export function WayOut({ item }: { item: ChecklistItem }) {
  const { view } = usePage();
  const { files, code } = againstOf(view, item);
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
          {files.map((f) => <FileOut key={f.file_id} file={f} />)}
        </ul>
      )}
      {code?.older && <OlderCode commit={code.commit} />}
      {code && !code.older && (
        <>
          <p className="fp-val-note">Your code was read at commit <span className="fp-val-mono">{code.commit.slice(0, 12)}</span>. Push your fix first. Then the newest commit is read in a new check.</p>
          <NewCheck />
        </>
      )}
      <p className="fp-val-note">Your package will still say what spoke against this item, and why it no longer counts.</p>
    </div>
  );
}
