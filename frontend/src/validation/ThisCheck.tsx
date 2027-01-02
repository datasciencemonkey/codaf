import { Stops } from "./PackageContents";
import { usePage } from "./page";
import { Mark, Panel, Said } from "./parts";
import { nameText } from "./words";

/** What is left to do in a check after a send, in order. The last one is the step after the send. */
const NEXT = ["Read the new package.", "Approve it.", "Send it.", "Tell your Databricks partner contact that it is ready."] as const;

/** As in the package's own part: a long question is cut, and the whole of it is under "Questions you copied in". */
const MOST = 160;

interface Props {
  /** The package is on screen above, so what holds it is said there. */
  packing: boolean;
  /** The full checklist is open, and in it the questions, each with its answer. */
  full: boolean;
  /** To the questions in the full checklist. */
  onGoTo(): void;
  /** To one question, with its answer open. */
  onAnswer(question: string): void;
}

/**
 * A check after a send (#464), while it is open: why it is there, the question it is for and whether it has its answer, and
 * what comes next. The step above says what the app does now. The check that was sent keeps its own page, once this one is
 * sent too. A question is said once on the page (#512): while the full checklist or the package is on screen, it is there, and
 * this says only whether it has its answer. So is what holds the package: while the app works, the step says it.
 */
export function ThisCheck({ packing, full, onGoTo, onAnswer }: Props) {
  const { view } = usePage();
  const last = view.last_sent_check;
  if (last === null || !view.cycle.is_open) return null;
  const questions = view.questions ?? [];
  const many = questions.length > 1;
  const why = questions.length > 0 ? `A new check, to answer the question${many ? "s" : ""} you copied in from Databricks.` : "A new check.";
  const open = questions.filter((q) => q.answer === null).length;
  const answers = open === 0 ? `Your answer${many ? "s are" : " is"} in.` : open === questions.length ? "No answer yet." : `${open} of ${questions.length} have no answer yet.`;
  const step = view.next_step.code;
  const now = step === "review_package" ? 0 : step === "send_package" ? 2 : -1;
  const it = many ? "them" : "it";
  return (
    <Panel title={`Check ${view.cycle_number}`} note={`${why} Check ${last} was sent and stays as it is.`}>
      {questions.length > 0 && (full || packing) && (
        <div className="fp-val-row">
          <p className="fp-val-note">{answers}{full && ` ${many ? "They are" : "It is"} under “Questions you copied in”, below.`}</p>
          <button type="button" className="fp-text-btn" onClick={onGoTo}>{full ? `Go to ${it}` : `${open > 0 ? "Answer" : "See"} ${it}`}</button>
        </div>
      )}
      {questions.length > 0 && !full && !packing && (
        <ul className="fp-val-plain fp-val-copies">
          {questions.map((q) => (
            <li key={q.question_id}>
              <Said by="copied">{nameText(q.words.length > MOST ? `${q.words.slice(0, MOST)}…` : q.words)}</Said>
              <div className="fp-val-row">
                <p className="fp-val-note">{q.answer === null ? "No answer yet." : "Your answer is in."}</p>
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
      {!packing && <Stops stops={step.startsWith("wait_for_") ? view.stops.filter((s) => s !== "still_checking") : view.stops} />}
    </Panel>
  );
}
