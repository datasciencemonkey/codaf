import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../api/context";
import { ApiError } from "../api/views";
import { ALREADY_SENT, NOT_READY, type PackageView } from "../api/validations";
import { HoldButton } from "../components/HoldButton";
import { ApprovalEnded, partsSince } from "./ApprovalEnded";
import { MissingProof } from "./MissingProof";
import { NewCheck } from "./NewCheck";
import { changedParts, PackageContents, Stops, type Part } from "./PackageContents";
import { PackagePages } from "./PackagePages";
import { PackageSummary } from "./PackageSummary";
import { usePage } from "./page";
import { Go, Outcome, Panel } from "./parts";
import { itemsBehind } from "./questions";
import { SeenSecrets, unanswered } from "./SeenSecrets";
import { useDoing, useReading } from "./useValidation";

/** A 5xx that says for sure that nothing was sent. Any other one leaves it open. */
const REFUSED: readonly (string | undefined)[] = [NOT_READY, "storage_refused", "outside_outbox", "settings_missing"];

/** The outbox is the partner's own: nothing here may read as if Databricks had it (#438). */
const IN_OUTBOX = "A package of this check is already in your outbox. Start a new check to change anything.";
const NOT_SURE = "We do not know yet if the package is in your outbox.";

/** The package, read again whenever the validation was: anything in it may have changed. */
function usePackage() {
  const { id, view } = usePage();
  const { validations } = useApi();
  const reading = useReading(useCallback(() => validations.getPackage(id), [validations, id]));
  const { read } = reading;
  useEffect(read, [read, view]);
  return reading;
}

/**
 * Read, approve, send (#379). What is on screen never changes under the reader: a newer package is
 * announced, and only its button puts it there, with the changed parts marked. Approving and sending
 * both name the hash of what is on screen, so nobody can send something they were not shown: another
 * tab may have changed and approved the package since, and this tab may not have heard of it.
 * `sent` is the package of this check once it went out: that stays true, whatever is read later.
 * `onShowMore` opens the stage where more can be shown.
 * `onLate` hears that another one went out before this one: then there is nothing left to send here.
 */
export function PackageDesk({ sent, onShowMore, onSent, onLate }: { sent: PackageView | null; onShowMore(): void; onSent(sent: PackageView): void; onLate(error: ApiError): void }) {
  const { id, view, read } = usePage();
  const { validations } = useApi();
  const latest = usePackage();
  const [shown, setShown] = useState<PackageView | null>(null);
  const [changed, setChanged] = useState<readonly Part[]>([]);
  const [unsure, setUnsure] = useState(false);
  const approving = useDoing();
  const sending = useDoing();
  const top = useRef<HTMLDivElement>(null);
  const now = latest.view;
  // The first one read is the one shown
  useEffect(() => {
    if (now && !shown) setShown(now);
  }, [now, shown]);

  const written = sent ?? (now?.state === "written" ? now : null);
  useEffect(() => {
    if (written) onSent(written);
  }, [written, onSent]);

  if (written) {
    return (
      <div className="fp-val-review">
        <p className="fp-val-lede">This is what is in it.</p>
        <PackageSummary rows={written.summary} />
        <PackageContents manifest={written.manifest} facts={view.facts} />
        <PackagePages pages={written.pages} named={written.manifest.pages !== null} />
      </div>
    );
  }
  if (!shown) {
    if (!latest.error) return <p className="fp-val-note">Putting the package together…</p>;
    return (
      <>
        <Outcome error={latest.error} />
        <Stops stops={latest.error.stops} />
        {latest.error.code !== NOT_READY && <button type="button" className="fp-val-quiet fp-val-start" onClick={latest.read}>Try again</button>}
      </>
    );
  }
  const stale = now !== null && now.manifest_sha256 !== shown.manifest_sha256;
  // Approved counts only for what is on screen, and only while the server says so
  const approved = !stale && now?.state === "approved";
  // Approved once, and then the contents became others
  const ended = !stale && !approved ? shown.approval_ended : null;
  // What was read last is not what is true now: with no newer answer, nothing can be sent
  const unchecked = latest.error !== null && !sending.busy;

  // Said before the approval, because the package itself does not say what was only assumed (#455)
  const open = view.facts.filter((f) => f.value === null && itemsBehind(f.fact_id, view.items).length > 0).length;

  const failed = approving.error ?? sending.error;
  const late = failed?.code === ALREADY_SENT;
  const heard = (err: unknown) => {
    if (!(err instanceof ApiError) || err.code !== ALREADY_SENT) return err;
    const late = new ApiError(err.status, IN_OUTBOX, ALREADY_SENT);
    onLate(late);
    return late;
  };

  const put = (next: PackageView) => {
    setChanged(changedParts(shown.manifest, next.manifest));
    setShown(next);
    approving.clear();
    sending.clear();
    setUnsure(false);
  };
  const showNew = () => {
    if (!now) return;
    put(now);
    top.current?.focus();
  };
  // What was read last: a reader can have found one since this package was put on screen
  const seen = late || stale ? [] : now?.seen_secrets ?? [];
  const stopped = unanswered(seen).length > 0;
  const approve = () =>
    void approving.run(async () => {
      try {
        latest.put(await validations.approvePackage(id, shown.manifest_sha256));
        setChanged([]);
      } catch (err) {
        throw heard(err);
      } finally {
        // Refused because it changed: the newer one is what to read next
        latest.read();
        read();
      }
    });
  const send = () =>
    void sending.run(async () => {
      setUnsure(false);
      // Asked first, whatever this page was last told. If that fails, nothing was sent
      const before = await validations.getPackage(id).catch((err: unknown) => {
        latest.fail(err); // until there is an answer the button goes, and nothing is said about a send
        latest.read();
        throw err;
      });
      latest.put(before);
      if (before.state === "written") read(); // this page had not heard
      if (before.manifest_sha256 !== shown.manifest_sha256) {
        if (before.state === "written") throw heard(new ApiError(409, IN_OUTBOX, ALREADY_SENT));
        return;
      }
      if (before.state === "written") return;
      if (before.state !== "approved") throw new ApiError(409, "Your approval no longer counts. Approve the package again.", "not_approved");
      try {
        latest.put(await validations.sendPackage(id, shown.manifest_sha256));
      } catch (err) {
        // With no clear answer it may have gone out: ask, instead of guessing. If it did, that is
        // what the page says from here on, whatever is thrown below
        await validations.getPackage(id).then(latest.put, (gone: unknown) => {
          latest.fail(gone);
          latest.read();
        });
        const { status, code } = err as { status?: number; code?: string };
        if (status === 0 || (status !== undefined && status >= 500 && !REFUSED.includes(code))) setUnsure(true);
        throw heard(err);
      } finally {
        read();
      }
    });

  return (
    <div className="fp-val-review" ref={top} tabIndex={-1}>
      <p className="fp-val-lede">
        {!approved
          ? "This is what a Databricks partner engineer will get. Your code is not in it."
          : unsure || unchecked || late || sending.busy
            ? "You approved this package."
            : "You approved this package. It has not been sent yet."}
      </p>
      {stale && (
        <div className="fp-val-stale" role="alert">
          <p>Something changed since you opened this. What is below is no longer what would be sent.</p>
          <Go type="button" primary onClick={showNew}>Show what changed</Go>
        </div>
      )}
      {changed.length > 0 && !stale && <p className="fp-val-took" role="status">This is the new version. The parts that changed are open and marked.</p>}
      {ended && <ApprovalEnded ended={ended} version={shown.manifest.app_version} />}
      {/* First of all: it stops the package, and whoever starts to read should not find out at the end */}
      <SeenSecrets seen={seen} onAnswered={(next) => { latest.put(next); put(next); read(); }} />
      <PackageSummary rows={shown.summary} />
      <PackageContents key={shown.manifest_sha256} manifest={shown.manifest} facts={view.facts} changed={[...changed, ...partsSince(ended)]} />
      <PackagePages pages={shown.pages} named={shown.manifest.pages !== null} />
      {/* Sent already, and what was sent could not be read yet: all there is to do is to read it */}
      {late && <button type="button" className="fp-val-quiet fp-val-start" onClick={() => { latest.read(); read(); }}>Check again</button>}
      {!late && !stale && !approved && open > 0 && (
        <p className="fp-val-note">
          {open === 1 ? "One question has no answer, so it counts as a yes. Its items are" : `${open} questions have no answer, so each counts as a yes. Their items are`} in this package with what we found for them. The package says so at each of them. To take items off, answer no under Prove first.
        </p>
      )}
      {!late && !stale && !approved && (
        <p className="fp-val-note">
          First look through your pictures, PDFs and videos for visible passwords or tokens. The app only finds what its reader wrote down from them, and cannot find every password.
        </p>
      )}
      {!late && !stale && !approved && <MissingProof manifest={shown.manifest} onShowMore={onShowMore} />}
      {!late && !stale && !approved && (
        <div className="fp-val-row fp-val-actions">
          <Go type="button" primary busy={approving.busy} busyLabel="Approving" disabled={!now?.can_send || stopped} onClick={approve}>Approve this package</Go>
          <p className="fp-val-note">{stopped ? "First remove the file, or say that it is not a real one, at each place that is named at the top." : "Approving does not send it. That is the next step."}</p>
        </div>
      )}
      {!late && approved && stopped && <p className="fp-val-note">You approved this before we found that. It can be sent once each place at the top is answered and you approve it again.</p>}
      {!late && approved && !stopped && (
        <div className="fp-val-send">
          <p className="fp-val-note" id="val-send-what">
            It is written to the volume you chose for approved packages. To change anything after that, you start a new check.
          </p>
          {unchecked ? (
            <>
              <p className="fp-val-note">
                {unsure ? `${NOT_SURE} Check again to find out.` : "We could not check that this is still the package you approved, so it cannot be sent now."}
              </p>
              <button type="button" className="fp-val-quiet fp-val-start" onClick={latest.read}>Check again</button>
            </>
          ) : (
          <HoldButton key={shown.manifest_sha256} label="Hold to send" stepLabel="Send" confirmLabel="Confirm send" busy={sending.busy} busyLabel="Sending…" describedBy="val-send-what" onConfirm={send} />
          )}
          {sending.busy && <p className="fp-val-note" role="status">This can take a few minutes. Keep this page open.</p>}
        </div>
      )}
      {late || stale || (unsure && unchecked) ? null : unsure && approved ? (
        <p className="fp-val-soon" role="alert">
          {NOT_SURE} Send it again: it is the same package in the same place, so it can never be there twice.
        </p>
      ) : (
        <>
          <Outcome error={failed} />
          <Stops stops={failed?.stops ?? []} />
        </>
      )}
      {latest.error && !failed && <Outcome error={latest.error} />}
    </div>
  );
}

/** What was sent, exactly as it was, and the way to go on from there. */
export function SentPanel() {
  const { view } = usePage();
  const { view: sent, error } = usePackage();
  return (
    <Panel title="What is in your package" note={view.sent_at ? `Written to your outbox ${new Date(view.sent_at).toLocaleString(undefined, { dateStyle: "long", timeStyle: "short" })}.` : undefined}>
      {sent?.state === "written" && <><PackageSummary rows={sent.summary} /><PackageContents manifest={sent.manifest} facts={view.facts} /><PackagePages pages={sent.pages} named={sent.manifest.pages !== null} /></>}
      <Outcome error={error} />
      <NewCheck />
    </Panel>
  );
}
