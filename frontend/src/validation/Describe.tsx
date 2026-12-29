import { useId, useRef, useState } from "react";
import { usePage } from "./page";
import { Go, Outcome, Panel, Said } from "./parts";
import { focusField, useArrive } from "./unsaved";
import { useDoing, useDraft } from "./useValidation";
import { readUserAgent } from "./userAgent";

const MOST = 8000;

/** What the pasted User-Agent will be used for, or what is wrong with it, as it is typed. */
function UserAgentField({ value, onChange, inputRef }: { value: string; onChange(value: string): void; inputRef?: React.Ref<HTMLInputElement> }) {
  const id = useId();
  const read = readUserAgent(value);
  const wrong = read !== null && "problem" in read;
  return (
    <div className="fp-val-field">
      <label htmlFor={id}>The User-Agent your product sends</label>
      <input ref={inputRef} id={id} className="fp-val-input fp-val-mono" value={value} placeholder="Acme_Sync/1.2" autoComplete="off" autoCapitalize="none" spellCheck={false}
        maxLength={2048} aria-invalid={wrong} aria-describedby={`${id}-note`} onChange={(e) => onChange(e.target.value)} />
      <p className="fp-val-note" id={`${id}-note`} data-tone={wrong ? "warn" : undefined} aria-live="polite">
        {read === null
          ? "Paste it exactly as it is sent. It earns credit once it is seen in your logs or your code."
          : "problem" in read
            ? read.problem
            : `We will look for ${read.product}. It earns credit once it is seen in your logs or your code.`}
      </p>
    </div>
  );
}

/** The User-Agent alone, for an item that needs it. */
export function UserAgentForm({ item, primary, onDone }: { item: string; primary: boolean; onDone?(): void }) {
  const { id: validation, view, write } = usePage();
  const [text, setText, saved] = useDraft(`${validation}:agent`, view.user_agent_product ?? "", { kind: "item", item, way: "log" });
  const { busy, error, run } = useDoing();
  const read = readUserAgent(text);
  const product = read && "product" in read ? read.product : null;
  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (product) void run(() => write((api, id) => api.setUserAgent(id, product))).then((ok) => {
          if (!ok) return;
          saved();
          onDone?.();
        });
      }}
    >
      <UserAgentField value={text} onChange={setText} />
      <div className="fp-val-row fp-val-actions">
        <Go primary={primary} busy={busy} busyLabel="Saving" disabled={!product}>
          Save the User-Agent
        </Go>
      </div>
      <Outcome error={error} />
    </form>
  );
}

/** Stage one: what the integration should do, in the partner's words, and its User-Agent. */
export function DescribeForm({ primary, onDone }: { primary: boolean; onDone?(): void }) {
  const { id: validation, view, write } = usePage();
  const [text, setText, saved] = useDraft(`${validation}:expectations`, view.expectations ?? "", { kind: "describe" });
  const [agent, setAgent, savedAgent] = useDraft(`${validation}:agent`, view.user_agent_product ?? "", { kind: "describe" });
  const { busy, error, run } = useDoing();
  const agentInput = useRef<HTMLInputElement>(null);
  const compared = view.items.some((i) => i.evidence.some((e) => e.source !== "partner"));
  const id = useId();
  const read = readUserAgent(agent);
  return (
    <form
      className="fp-val-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!text.trim()) return;
        if (read && "problem" in read) return agentInput.current?.focus();
        void run(async () => {
          // First, because saving the description moves the page on
          if (read && read.product !== view.user_agent_product) await write((api, v) => api.setUserAgent(v, read.product));
          await write((api, v) => api.setExpectations(v, text));
          saved();
          savedAgent();
          onDone?.();
        });
      }}
    >
      <div className="fp-val-field">
        <label htmlFor={id}>What it does with Databricks</label>
        <textarea id={id} className="fp-val-input fp-val-area" rows={6} maxLength={MOST} value={text} onChange={(e) => setText(e.target.value)} aria-describedby={`${id}-note`}
          placeholder="A person signs in, picks tables, and our product cleans them and writes the result back." />
        <p className="fp-val-note" id={`${id}-note`}>
          {text.length > MOST - 500
            ? `${MOST - text.length} characters left.`
            : compared
              ? "After a change you may be asked to check your evidence again. What is proven stays if the app can tell that only the wording changed."
              : "Three or four sentences do: who signs in, what it reads and writes, and what the customer gets."}
        </p>
      </div>
      <UserAgentField value={agent} onChange={setAgent} inputRef={agentInput} />
      <div className="fp-val-row fp-val-actions">
        <Go primary={primary} busy={busy} busyLabel="Saving" disabled={!text.trim()}>
          Save the description
        </Go>
        {onDone && (
          <button type="button" className="fp-text-btn" onClick={() => { saved(); savedAgent(); onDone(); }}>
            Cancel
          </button>
        )}
        {!text.trim() ? <p className="fp-val-note">Write a sentence or two first.</p> : !agent && <p className="fp-val-note">You can add the User-Agent later.</p>}
      </div>
      <Outcome error={error} />
    </form>
  );
}

/** Stage one once it is saved: what was said, with a way to change it. */
export function DescribePanel() {
  const { view, editable } = usePage();
  const [editing, setEditing] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useArrive((l) => l.place?.kind === "describe", (going) => {
    setEditing(true);
    going.done();
    focusField(() => box.current);
  });
  if (view.expectations === null) {
    return <Panel title="Your description" note="Nothing yet. The step above is where to write it." />;
  }
  if (editing) {
    return (
      <Panel title="Your description">
        <div ref={box}><DescribeForm primary={false} onDone={() => setEditing(false)} /></div>
      </Panel>
    );
  }
  return (
    <Panel
      title="Your description"
      action={editable && <button type="button" className="fp-val-quiet" onClick={() => setEditing(true)}>Change it</button>}
    >
      <Said by="partner">{view.expectations}</Said>
      <dl className="fp-val-facts">
        <dt>User-Agent</dt>
        <dd>
          {view.user_agent_product ? (
            <>
              <span className="fp-val-mono">{view.user_agent_product}</span>
              <span className="fp-val-note">It earns credit once it is seen in your logs or your code.</span>
            </>
          ) : (
            <span className="fp-val-note">Not given yet. Some items need it.</span>
          )}
        </dd>
      </dl>
    </Panel>
  );
}
