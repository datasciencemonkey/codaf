import { useApi } from "../api/context";
import type { PackageView, SeenSecret } from "../api/validations";
import { ConfirmButton } from "../floor/ConfirmButton";
import { usePage } from "./page";
import { Outcome } from "./parts";
import { useDoing } from "./useValidation";
import { nameText, placeIn } from "./words";

/** The places that still stop the approval and the send. */
export const unanswered = (seen: readonly SeenSecret[]) => seen.filter((s) => !s.not_real);

/**
 * What a reader wrote down from a file and that reads like a password or a token (#510): the file and
 * the place, never the text. It stops the package. The way on is another file, or the partner's word
 * for this one place, which can be taken back. `onAnswered` gets the package as it is after that.
 */
export function SeenSecrets({ seen, onAnswered }: { seen: readonly SeenSecret[]; onAnswered(now: PackageView): void }) {
  if (seen.length === 0) return null;
  const left = unanswered(seen);
  return (
    <section className="fp-val-confirm" aria-label="Passwords or tokens in your files">
      {left.length > 0 ? (
        <>
          <p>{left.length === 1 ? "One place in your files looks" : `${left.length} places in your files look`} like a password or a token. This package cannot be approved or sent like this.</p>
          <p className="fp-val-note">
            If it is real: hide it, remove the file here and upload the new one. Then make the token or password invalid, because others may have seen it. Changing your words does not take it out of the file.
          </p>
        </>
      ) : <p>You looked at every place that looks like a password or a token.</p>}
      <ul className="fp-val-plain fp-val-copies">
        {seen.map((s) => <Place key={`${s.file_id}:${s.start_s}:${s.page}`} seen={s} onAnswered={onAnswered} />)}
      </ul>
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
      <p>
        <strong>{name}</strong>{placeIn(s)} looks like {s.looks_like}.
        {s.not_real && <span className="fp-val-seen">You looked, and it is not a real one. The package says that you said so.</span>}
      </p>
      <div className="fp-val-row">
        {!s.not_real && (
          <ConfirmButton label={`Remove ${name}`} note="It stops counting." busy={removing.busy} onConfirm={() => void removing.run(() => write((api) => api.removeFile(id, s.file_id)))}>
            Remove this file
          </ConfirmButton>
        )}
        {/* One button for both answers, and never disabled, so that the keyboard stays on it */}
        <button type="button" className="fp-val-quiet" aria-busy={answering.busy || undefined} aria-label={`${say}: ${name}${placeIn(s)}`} onClick={() => void answering.run(async () => onAnswered(await validations.answerSeenSecret(id, s, !s.not_real)))}>
          {say}
        </button>
      </div>
      <Outcome error={removing.error ?? answering.error} />
    </li>
  );
}
