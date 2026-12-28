import { useEffect, useRef, useState } from "react";
import { usePage } from "./page";
import { Go, Outcome, Panel } from "./parts";
import { useDoing } from "./useValidation";

/** What a new check brings along, and what it looks at again. */
export function Kept() {
  const { view } = usePage();
  const code = view.cycle.repo !== null || view.cycle.source_file_id !== null;
  const logs = view.items.some((i) => i.evidence.some((e) => e.source === "log"));
  const what = [code && "your newest code", logs && "your logs"].filter(Boolean).join(" and ");
  return (
    <>
      Your description, files, points, answers and what you told us in words stay, and so does what we already compared.
      {what && ` We look at ${what} again first. Until that is done, what was found there before still counts, and you cannot approve a package.`}
    </>
  );
}

/**
 * A new round of checking (#379): for newer code, or for changes after sending. It cannot be taken
 * back, so it says first what stays and what is looked at again. `primary`: it is the next step.
 */
export function NewCheck({ primary = false }: { primary?: boolean }) {
  const { view, write } = usePage();
  const [asking, setAsking] = useState(false);
  const { busy, error, run } = useDoing();
  const [all, setAll] = useState(false);
  const cancel = useRef<HTMLButtonElement>(null);
  const opener = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (asking) cancel.current?.focus();
  }, [asking]);
  const { repo } = view.cycle;
  if (!asking) {
    const open = repo ? "Check my latest code" : "Start a new check";
    return (
      <div className="fp-val-row" ref={opener}>
        {primary ? <Go type="button" primary onClick={() => setAsking(true)}>{open}</Go> : <button type="button" className="fp-val-quiet" onClick={() => setAsking(true)}>{open}</button>}
      </div>
    );
  }
  const close = () => {
    setAsking(false);
    window.setTimeout(() => opener.current?.querySelector("button")?.focus(), 0);
  };
  const start = (everything: boolean) => {
    setAll(everything);
    void run(() => write((api, id) => api.startNewCheck(id, everything))).then((ok) => ok && setAsking(false));
  };
  return (
    <div className="fp-val-confirm" role="group" aria-label="Start a new check" onKeyDown={(e) => e.key === "Escape" && !busy && close()}>
      <p className="fp-val-ask-title">Start a new check{repo ? ` of the newest commit in ${repo}` : ""}?</p>
      <p className="fp-val-note">
        <Kept />
        {view.next_step.code === "send_package" && " The package you approved is not sent."}
        {view.sent_at && " The package in your outbox stays as it is."}
      </p>
      <div className="fp-val-row fp-val-actions">
        <button ref={cancel} type="button" className="fp-text-btn" disabled={busy} onClick={close}>Cancel</button>
        <Go type="button" primary={primary} busy={busy} busyLabel={all ? "Start a new check" : "Starting"} onClick={() => start(false)}>Start a new check</Go>
        <button type="button" className="fp-val-quiet" disabled={busy} onClick={() => start(true)}>{busy && all ? "Starting" : "Check everything again"}</button>
      </div>
      <p className="fp-val-note">“Check everything again” also compares again what did not change. It takes longer. What was found before counts until it is compared again.</p>
      <Outcome error={error} />
    </div>
  );
}

/** The code that is read, once a repository was given. */
export function CodePanel() {
  const { view, editable } = usePage();
  const { repo, commit_sha } = view.cycle;
  if (!repo) return null;
  return (
    <Panel title="Your code">
      <p><span className="fp-val-mono">{repo}</span></p>
      <p className="fp-val-note">
        {commit_sha ? <>Read at commit <span className="fp-val-mono">{commit_sha.slice(0, 12)}</span>. Newer commits are not looked at until you ask.</> : "The newest commit is looked up when it is read."}
      </p>
      {editable && <NewCheck />}
    </Panel>
  );
}
