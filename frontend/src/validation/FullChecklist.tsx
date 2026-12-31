import { useEffect, useId, useRef, useState } from "react";
import { ChecklistPanel } from "./Checklist";
import { CopiedPanel } from "./Copied";
import { Logs, Repo } from "./Item";
import { CodePanel } from "./NewCheck";
import { usePage } from "./page";
import { Panel } from "./parts";
import { QuestionsPanel } from "./QuestionSet";
import { focusField, useArrive } from "./unsaved";

/**
 * Behind one quiet link (#567): the checklist with its questions, and code and logs. Nothing in it is needed to send, and no
 * step leads here. `asked`: something above it did, so the reader goes to the copied questions. `came`: from the demo script, so
 * the reader goes to its start. Each press counts. `linked`: the script has the way here, so it is not said twice.
 */
export function FullChecklist({ open, onOpen, asked, came, linked }: { open: boolean; onOpen(open: boolean): void; asked: number; came: number; linked: boolean }) {
  const { view } = usePage();
  const id = useId();
  const copied = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!asked) return;
    copied.current?.focus({ preventScroll: true });
    copied.current?.scrollIntoView?.({ block: "start" });
  }, [asked]);
  const row = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!came) return;
    row.current?.querySelector("button")?.focus({ preventScroll: true });
    row.current?.scrollIntoView?.({ block: "start" });
  }, [came]);
  // Whoever hides it again is on this button, so from then on it stays
  const [used, setUsed] = useState(open);
  if (open && !used) setUsed(true);
  // It is chosen for the partner type, so there is none before that
  if (view.items.length === 0) return null;
  return (
    <>
      {(used || !linked) && <div className="fp-val-row fp-val-full" ref={row}>
        <button type="button" className="fp-val-quiet" aria-expanded={open} aria-controls={id} onClick={() => onOpen(!open)}>{open ? "Hide the full checklist" : "See the full checklist"}</button>
        {!open && <p className="fp-val-note">Score {view.score} of 100</p>}
      </div>}
      <div id={id} hidden={!open}>
        {open && (
          <>
            <CopiedPanel ref={copied} />
            <ChecklistPanel />
            <QuestionsPanel />
            <CodePanel />
            <Share />
          </>
        )}
      </div>
    </>
  );
}

/** Code and logs are optional and never a step: one quiet line, and each form a press away. */
function Share() {
  const { view, editable } = usePage();
  const [picked, setPicked] = useState<"repo" | "log" | null>(null);
  const shared = useRef<HTMLDivElement>(null);
  const at = useRef(picked);
  useEffect(() => {
    if (at.current !== picked && picked) focusField(() => shared.current);
    at.current = picked;
  }, [picked]);
  useArrive((l) => l.place?.kind === "share", (going) => {
    if (going.left.place?.kind !== "share") return;
    setPicked(going.left.place.way);
    going.done();
  });
  if (!editable) return null;
  // Once the code was given it has a panel of its own
  const code = view.cycle.repo === null && view.cycle.source_file_id === null;
  const way = picked === "repo" && !code ? null : picked;
  return (
    <Panel title={code ? "Your code and logs" : "Your logs"} note={`Share your ${code ? "code or logs" : "logs"}, and what they show earns full points. You do not need to.`}>
      <div className="fp-val-ways">
        <div className="fp-val-row">
          {code && <button type="button" className="fp-val-quiet" aria-expanded={way === "repo"} onClick={() => setPicked(way === "repo" ? null : "repo")}>Share your code</button>}
          <button type="button" className="fp-val-quiet" aria-expanded={way === "log"} onClick={() => setPicked(way === "log" ? null : "log")}>Share your logs</button>
        </div>
        {way && <div className="fp-val-form" ref={shared}>{way === "repo" ? <Repo place={{ kind: "share", way }} /> : <Logs item={null} place={{ kind: "share", way }} />}</div>}
      </div>
    </Panel>
  );
}
