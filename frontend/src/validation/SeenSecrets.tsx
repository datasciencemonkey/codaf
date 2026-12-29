import { useState } from "react";
import { useApi } from "../api/context";
import type { PackageView, SeenSecret } from "../api/validations";
import { ConfirmButton } from "../floor/ConfirmButton";
import { usePage } from "./page";
import { Outcome } from "./parts";
import { useDoing } from "./useValidation";
import { nameText, placeIn } from "./words";

/** The places that still stop the approval and the send. */
export const unanswered = (seen: readonly SeenSecret[]) => seen.filter((s) => !s.not_real);

/** The server says the same when it refuses (`IF_REAL` in `package.py`). */
export const IF_REAL = "If it is real, make it invalid first, because others may have seen it. Then hide it, upload the file again and remove the old one. Changing your words does not take it out of the file.";
const SHOWN = 3;

/**
 * What the app read in a file and that looks like a password or a token (#510): the file and the
 * place, never the text. It stops the package. The way on is another file, or the partner's word for
 * this one place, which can be taken back. `onAnswered` gets the package as it is after that.
 * `look`: what else to do before the approval. With all of it answered the places are folded when the page opens, and
 * never while somebody answers here (#512).
 */
export function SeenSecrets(props: { seen: readonly SeenSecret[]; look?: string | false; onAnswered(now: PackageView): void }) {
  return props.seen.length === 0 ? null : <Box {...props} />;
}

function Box({ seen, look, onAnswered }: Parameters<typeof SeenSecrets>[0]) {
  const left = unanswered(seen).length;
  const [open, setOpen] = useState(left > 0);
  if (left > 0 && !open) setOpen(true);
  // Never in another order after an answer: a row would come under the pointer
  const rest = seen.slice(SHOWN);
  const list = (some: readonly SeenSecret[]) => (
    <ul className="fp-val-plain fp-val-places">
      {some.map((s) => <Place key={`${s.file_id}:${s.start_s}:${s.page}`} seen={s} onAnswered={onAnswered} />)}
    </ul>
  );
  return (
    <section className="fp-val-confirm" aria-label="Passwords or tokens in your files">
      {left > 0 && <p>{`${left === 1 ? "One place in your files looks" : `${left} places in your files look`} like a password or a token, so this package cannot be approved or sent.`}</p>}
      {left > 0 && <p className="fp-val-note">{IF_REAL}</p>}
      <details className="fp-val-fold" open={open} onToggle={(e) => { if (e.target === e.currentTarget) setOpen(e.currentTarget.open); }}>
        <summary hidden={left > 0}>You said that what the app found in your files is not a real password or token.</summary>
        {list(seen.slice(0, SHOWN))}
        {rest.length > 0 && (
          <details className="fp-val-fold">
            <summary>and {rest.length} more{unanswered(rest).length > 0 && `, ${unanswered(rest).length} without your answer`}</summary>
            {list(rest)}
          </details>
        )}
      </details>
      {look && <p className="fp-val-note">{look}</p>}
    </section>
  );
}

function Place({ seen: s, onAnswered }: { seen: SeenSecret; onAnswered(now: PackageView): void }) {
  const { id, write } = usePage();
  const { validations } = useApi();
  const removing = useDoing();
  const answering = useDoing();
  const name = nameText(s.name);
  const say = s.not_real ? "Take that back" : "I looked, it is not a real one";
  return (
    <li>
      <span><strong>{name}</strong>{placeIn(s)} looks like {s.looks_like}.</span>
      <span className="fp-val-row">
        {/* First, and nothing above it changes: a second press at the same place must never land on Remove. One button for both answers, and never disabled, so that the keyboard stays on it */}
        <button type="button" className="fp-val-quiet fp-val-place-say" aria-busy={answering.busy || undefined} aria-label={`${say}: ${name}${placeIn(s)}`} onClick={() => void answering.run(async () => onAnswered(await validations.answerSeenSecret(id, s, !s.not_real)))}>
          {say}
        </button>
        {s.not_real ? <span className="fp-val-note">You said that it is not a real one.</span> : (
          <ConfirmButton label={`Remove ${name}`} note="It stops counting." busy={removing.busy} onConfirm={() => void removing.run(() => write((api) => api.removeFile(id, s.file_id)))}>
            Remove this file
          </ConfirmButton>
        )}
      </span>
      <Outcome error={removing.error ?? answering.error} />
    </li>
  );
}
