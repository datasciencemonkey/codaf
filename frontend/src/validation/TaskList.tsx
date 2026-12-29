import type { ValidationSummary } from "../api/validations";
import { Mark, Score } from "./parts";
import { nameText, refusedWords, stageName, STAGES, typeName } from "./words";

function Task({ task, href }: { task: ValidationSummary; href: string }) {
  const at = task.sent_at ? STAGES.length : STAGES.findIndex((s) => s.id === task.stage);
  const { who, text } = task.next_step;
  const refused = refusedWords(task.next_step);
  return (
    <li>
      <article className="fp-val-task">
        <div>
          <h3 className="fp-val-task-name">
            {/* The link covers the card */}
            <a className="fp-val-task-link" href={href}>{nameText(task.product_name)}</a>
          </h3>
          <p className="fp-val-note">{nameText(task.partner_name)}, {typeName(task.track).toLowerCase()}{task.cycle_number > 1 && `, check ${task.cycle_number}`}</p>
        </div>
        <div className="fp-val-task-stage">
          <span className="fp-val-pips" aria-hidden="true">
            {STAGES.map((s, i) => <span key={s.id} data-state={i < at ? "done" : i === at ? "now" : "todo"} />)}
          </span>
          <span>{stageName(task)}</span>
        </div>
        <p className="fp-val-task-next">
          <Mark kind={who === "you" ? "waiting" : who === "app" ? "working" : "shipped"} />
          <span>
            {text}{refused && ` ${refused}`}
            {task.open_alerts > 0 && <strong> It is time to look at this again.</strong>}
          </span>
        </p>
        {task.items_total > 0 && (
          <div className="fp-val-task-score">
            <Score score={task.score} brief />
            <p className="fp-val-note">{task.items_verified} of {task.items_total} items have their evidence</p>
          </div>
        )}
      </article>
    </li>
  );
}

/** Every validation, one card each (#379), under the one that needs the partner most recently. */
export function TaskList({ tasks, hrefOf, newHref }: { tasks: readonly ValidationSummary[]; hrefOf(id: string): string; newHref: string }) {
  const mine = tasks.filter((t) => t.next_step.who === "you");
  // Once sent, there is only somebody to tell: what is still open comes first
  const next = mine.find((t) => t.sent_at === null) ?? mine[0];
  const refused = next && refusedWords(next.next_step);
  return (
    <>
      <header className="fp-val-top fp-val-top-row">
        <h2 className="fp-val-name-big" id="validation-title">Your validations</h2>
        {next && <a className="fp-val-quiet" href={newHref}>Start another</a>}
      </header>
      <section className="fp-val-desk" aria-labelledby="val-next">
        <p className="fp-val-desk-who">
          <Mark kind={next ? "waiting" : "shipped"} />
          {next ? `Your next step for ${nameText(next.product_name)}` : "Nothing needs you now"}
        </p>
        <h3 className="fp-val-desk-title" id="val-next">{next ? next.next_step.text : "Start another whenever you are ready."}</h3>
        {refused && <p className="fp-val-error">{refused}</p>}
        <div className="fp-val-row fp-val-actions">
          <a className="fp-val-lava" href={next ? hrefOf(next.validation_id) : newHref}>{next ? `Continue with ${nameText(next.product_name)}` : "Start a validation"}</a>
        </div>
      </section>
      <ul className="fp-val-tasks" aria-label="Validations">
        {tasks.map((t) => <Task key={t.validation_id} task={t} href={hrefOf(t.validation_id)} />)}
      </ul>
    </>
  );
}
