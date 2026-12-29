import { useEffect, useId, useRef, useState } from "react";
import { ChecklistPanel } from "./Checklist";
import { CopiedPanel } from "./Copied";
import { Logs, Repo } from "./Item";
import { CodePanel } from "./NewCheck";
import { usePage } from "./page";
import { Panel } from "./parts";
import { QuestionsPanel } from "./QuestionSet";
import { focusField, useArrive } from "./unsaved";

export type ListPart = "questions" | "copied";

/**
 * Behind one quiet link (#567): the checklist with its questions, and code and logs. Nothing in it is needed to send, and no
 * step leads here. `asked`: something above it did, so that is where the reader goes.
 */
export function FullChecklist({ open, onOpen, asked }: { open: boolean; onOpen(open: boolean): void; asked: { at: ListPart } | null }) {
  const { view } = usePage();
  const id = useId();
  const questions = useRef<HTMLElement>(null);
  const copied = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!asked) return;
    const to = (asked.at === "copied" ? copied : questions).current;
    to?.focus({ preventScroll: true });
    to?.scrollIntoView?.({ block: "start" });
  }, [asked]);
  // It is chosen for the partner type, so there is none before that
  if (view.items.length === 0) return null;
  return (
    <>
      <div className="fp-val-row fp-val-full">
        <button type="button" className="fp-val-quiet" aria-expanded={open} aria-controls={id} onClick={() => onOpen(!open)}>{open ? "Hide the full checklist" : "See the full checklist"}</button>
        {!open && <p className="fp-val-note">Score {view.score} of 100</p>}
      </div>
      <div id={id} hidden={!open}>
        {open && (
          <>
            <CopiedPanel ref={copied} />
            <ChecklistPanel />
            <QuestionsPanel ref={questions} />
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
