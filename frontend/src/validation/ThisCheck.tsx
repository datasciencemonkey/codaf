import type { CopiedQuestion } from "../api/validations";
import { Stops } from "./PackageContents";
import { usePage } from "./page";
import { Mark, Panel, Said } from "./parts";
import { nameText } from "./words";

/** What is left to do in a check after a send, in order. The last one is the step after the send. */
const NEXT = ["Read the new package.", "Approve it.", "Send it.", "Tell your Databricks partner contact that it is ready."] as const;

/** As in the package's own part: a long question is cut, and the whole of it is under "Questions you copied in". */
const MOST = 160;

interface Props {
  /** The full checklist is open, and in it the questions, each with its answer. */
  full: boolean;
  /** To the questions in the full checklist. */
  onGoTo(): void;
  /** To one question, with its answer open. */
  onAnswer(question: string): void;
}

/**
 * A check after a send (#464), while it is open: what is in it, the question and whether it has its answer, and what comes
 * next. Not what opened it: the record cannot tell a question from "Start a new check". The step above says what the app does
 * now. The check that was sent keeps its own page, once this one is sent too.
 *
 * Each thing is said once on the page (#512). While the full checklist is open, the questions are there. While the package is
 * there to approve, it has their words, and the step and the line above Approve say that one has no answer. While the app
 * works, the step says what holds the package.
 */
export function ThisCheck({ full, onGoTo, onAnswer }: Props) {
  const { view } = usePage();
  const last = view.last_sent_check;
  if (last === null || !view.cycle.is_open) return null;
  const questions = view.questions ?? [];
  const many = questions.length > 1;
  const step = view.next_step.code;
  const waits = step.startsWith("wait_for_");
  const now = step === "review_package" ? 0 : step === "send_package" ? 2 : -1;
  // The words of each question, until the package has them. That one has none, unless the step and the line above Approve say it
  const words = step !== "review_package" && step !== "send_package";
  const state = (q: CopiedQuestion) => (q.answer !== null ? "Your answer is in." : step === "review_package" ? null : "No answer yet.");
  const has = questions.length > 0 ? `This check has the question${many ? "s" : ""} you copied in from Databricks. ` : "";
  return (
    <Panel title={`Check ${view.cycle_number}`} note={`${has}Check ${last} was sent and stays as it is.`}>
      {questions.length > 0 && full && (
        <div className="fp-val-row">
          <p className="fp-val-note">{many ? "They are" : "It is"} under “Questions you copied in”, below.</p>
          <button type="button" className="fp-text-btn" onClick={onGoTo}>Go to {many ? "them" : "it"}</button>
        </div>
      )}
      {questions.length > 0 && !full && (
        <ul className="fp-val-plain fp-val-copies">
          {questions.map((q) => (
            <li key={q.question_id}>
              {words ? <Said by="copied">{nameText(q.words.length > MOST ? `${q.words.slice(0, MOST)}…` : q.words)}</Said> : <p className="fp-val-ask-title">{q.title ?? "Not about one item"}</p>}
              <div className="fp-val-row">
                {state(q) && <p className="fp-val-note">{state(q)}</p>}
                <button type="button" className="fp-text-btn" onClick={() => onAnswer(q.question_id)}>{q.answer === null ? "Answer it" : "Change the answer"}</button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <div>
        <p className="fp-val-ask-title" id="val-round-next">What comes next</p>
        <ol className="fp-val-round" aria-labelledby="val-round-next">
          {NEXT.map((text, i) => (
            <li key={text} aria-current={i === now ? "step" : undefined} data-done={i < now || undefined}>
              {i < now && <Mark kind="shipped" size={14} />}
              {text}
              {i < now && <span className="fp-visually-hidden"> Done.</span>}
            </li>
          ))}
        </ol>
      </div>
      {words && <Stops stops={waits ? view.stops.filter((s) => s !== "still_checking") : view.stops} />}
    </Panel>
  );
}
