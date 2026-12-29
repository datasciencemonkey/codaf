import { usePage } from "./page";
import { Copy, Outcome } from "./parts";
import { useDoing } from "./useValidation";
import { nameText } from "./words";

/**
 * After a send (#438): the package is in the partner's own outbox and nothing tells Databricks. It
 * says where, and whom to tell. PartyFact cannot know if they did: "I told them" is their own word (#511), and
 * a receipt can take its place later (#381). `path` is null only if the record does not have it.
 */
export function HandOver({ path }: { path: string | null }) {
  const { view, write } = usePage();
  const { busy, error, run } = useDoing();
  const told = view.told_databricks_at !== null;
  const message = `Our validation package for ${nameText(view.product_name)} is ready for Databricks to review. It is in our own Databricks workspace${path ? `, at:\n${path}` : "."}\nHow would you like to get it?`;
  return (
    <>
      {path && (
        <div className="fp-val-code">
          <div className="fp-val-row">
            <p className="fp-val-code-title">Where it is, in your own workspace</p>
            <Copy text={path} label="Copy the path" />
          </div>
          <div className="fp-val-message fp-val-mono">{path}</div>
        </div>
      )}
      <div className="fp-val-code">
        <p className="fp-val-code-title">A message to send</p>
        <div className="fp-val-message" tabIndex={0} role="group" aria-label="A message to send">{message}</div>
      </div>
      <div className="fp-val-row fp-val-actions">
        <Copy text={message} label="Copy the message" primary={!told} />
        {/* Not before the page has heard of the send: until then there is nothing to say it about */}
        {view.sent_at !== null && (
          <button type="button" className="fp-val-quiet" disabled={busy} onClick={() => void run(() => write((api, id) => api.setTold(id, view.cycle_number, !told)))}>{told ? "I have not told them yet" : "I told them"}</button>
        )}
      </div>
      <Outcome error={error} />
      <p className="fp-val-note">PartyFact does not tell Databricks, and cannot see if you did. If they ask for something, copy it in below.</p>
    </>
  );
}
