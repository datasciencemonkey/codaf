import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../api/context";
import { ApiError } from "../api/views";
import { ALREADY_SENT, NOT_READY, type Fact, type PackageView } from "../api/validations";
import { HoldButton } from "../components/HoldButton";
import { ApprovalEnded, partsSince } from "./ApprovalEnded";
import { NewCheck } from "./NewCheck";
import { NoAnswer } from "./NoAnswer";
import { changedBesides, changedParts, PackageContents, Stops, type Part } from "./PackageContents";
import { PackagePages } from "./PackagePages";
import { PackageSummary } from "./PackageSummary";
import { usePage } from "./page";
import { Go, Outcome, Panel } from "./parts";
import { itemsBehind } from "./questions";
import { SeenSecrets, unanswered } from "./SeenSecrets";
import { UnseenList } from "./UnseenList";
import { useDoing, useReading } from "./useValidation";

/** A 5xx that says for sure that nothing was sent. Any other one leaves it open. */
const REFUSED: readonly (string | undefined)[] = [NOT_READY, "storage_refused", "outside_outbox", "settings_missing"];

/** The outbox is the partner's own: nothing here may read as if Databricks had it (#438). */
const IN_OUTBOX = "A package of this check is already in your outbox. Start a new check to change anything.";
const LOOK = "First look through your pictures, PDFs and videos for visible passwords or tokens. The app’s AI model reads them for your evidence, not to find passwords, so it can miss one.";
const NOT_SURE = "We do not know yet if the package is in your outbox.";

/**
 * Once it is approved there is nothing in it to decide: one line, and the rest a press away (#512). The pages are there only
 * while it is open: Chrome keeps the frames of a closed `details` where they were, catching presses.
 */
function Folded({ line, pkg, facts }: { line: string; pkg: PackageView; facts: readonly Fact[] }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="fp-val-fold" open={open}>
      <summary
        onClick={(e) => {
          e.preventDefault();
          setOpen(!open);
        }}
      >
        {line}
      </summary>
      <div className="fp-val-review">
        <PackageSummary rows={pkg.summary} />
        <PackageContents manifest={pkg.manifest} facts={facts} summed={pkg.summary !== null} />
        {open && <PackagePages pages={pkg.pages} named={pkg.manifest.pages !== null} sent={pkg.state === "written"} />}
      </div>
    </details>
  );
}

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
 * `onShowMore` opens the full checklist, where a copied question is answered, and `onCard` the card of what the product does.
 * `onLate` hears that another one went out before this one: then there is nothing left to send here.
 */
export function PackageDesk({ sent, onShowMore, onCard, onSent, onLate }: { sent: PackageView | null; onShowMore(): void; onCard(): void; onSent(sent: PackageView): void; onLate(error: ApiError): void }) {
  const { id, view, read, setOlder } = usePage();
  const { validations } = useApi();
  const latest = usePackage();
  const [shown, setShown] = useState<PackageView | null>(null);
  const [changed, setChanged] = useState<readonly Part[]>([]);
  const [unsure, setUnsure] = useState(false);
  // What the partner just said yes to in the list above, until the package on screen has it (#567)
  const [yes, setYes] = useState<ReadonlySet<string> | null>(null);
  const [editing, setEditing] = useState(false);
  const approving = useDoing();
  const sending = useDoing();
  const top = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const now = latest.view;
  // The first one read is the one shown
  useEffect(() => {
    if (now && !shown) setShown(now);
  }, [now, shown]);

  const written = sent ?? (now?.state === "written" ? now : null);
  useEffect(() => {
    if (written) onSent(written);
  }, [written, onSent]);

  const stale = !written && now !== null && shown !== null && now.manifest_sha256 !== shown.manifest_sha256;
  useEffect(() => {
    setOlder(stale);
    return () => setOlder(false);
  }, [stale, setOlder]);

  if (written) {
    return <Folded line="See what is in it" pkg={written} facts={view.facts} />;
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
    setShown(next);
    approving.clear();
    sending.clear();
    setUnsure(false);
    setYes(null);
  };
  // Their own yes is all that is new: it was read right here, so this is the package to approve, with no press in between. With
  // anything else in it, it is announced like any other
  if (yes && stale && changedBesides(shown.manifest, now.manifest, yes).length === 0) put(now);
  const adding = yes !== null && !stale && !latest.error;
  const showNew = () => {
    if (!now) return;
    setChanged(changedParts(shown.manifest, now.manifest));
    put(now);
    top.current?.focus();
  };
  // What was read last: a reader can have found one since this package was put on screen
  const seen = late || stale ? [] : now?.seen_secrets ?? [];
  const stopped = unanswered(seen).length > 0;
  // To what is around the button and not to the button: an Enter that is held down would press it
  const goToApprove = () => {
    end.current?.focus({ preventScroll: true });
    end.current?.scrollIntoView?.({ block: "center" });
  };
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
      {stale && (
        <div className="fp-val-stale" role="alert">
          <p>Something changed since you opened this. What is below is no longer what would be sent.</p>
          <Go type="button" primary onClick={showNew}>Show what changed</Go>
        </div>
      )}
      {changed.length > 0 && !stale && (
        <div className="fp-val-row">
          <p className="fp-val-took" role="status">This is the new version. What changed is marked.</p>
          {!late && !approved && <button type="button" className="fp-val-quiet" onClick={goToApprove}>Go to Approve</button>}
        </div>
      )}
      {ended && <ApprovalEnded ended={ended} version={shown.manifest.app_version} />}
      {/* Their own answer opens and marks nothing: it is right here, and the summary has it (#512) */}
      {/* First of all: it stops the package, and whoever starts to read should not find out at the end */}
      <SeenSecrets seen={seen} look={!approved && LOOK} onAnswered={(next) => { latest.put(next); put(next); read(); }} />
      {!late && !approved && <UnseenList added={yes === null && !stale} onYes={setYes} onEditing={setEditing} />}
      {!approved && (
        <>
          <PackageSummary rows={shown.summary} />
          <PackageContents key={shown.manifest_sha256} manifest={shown.manifest} facts={view.facts} summed={shown.summary !== null} changed={[...changed, ...partsSince(ended)]} />
          <PackagePages pages={shown.pages} named={shown.manifest.pages !== null} />
        </>
      )}
      {/* Sent already, and what was sent could not be read yet: all there is to do is to read it */}
      {late && <button type="button" className="fp-val-quiet fp-val-start" onClick={() => { latest.read(); read(); }}>Check again</button>}
      {!late && !stale && !approved && seen.length === 0 && <p className="fp-val-note">{LOOK}</p>}
      {!late && !stale && !approved && <NoAnswer manifest={shown.manifest} assumed={open} onShowMore={onShowMore} onCard={onCard} />}
      {!late && !stale && !approved && (
        <div className="fp-val-row fp-val-actions" ref={end} role="group" aria-label="Approve" tabIndex={-1}>
          <Go type="button" primary busy={approving.busy || adding} busyLabel={adding ? "Adding your answers" : "Approving"} disabled={!now?.can_send || stopped} onClick={approve}>Approve this package</Go>
          <p className="fp-val-note">{stopped ? "First answer for each place that is named at the top." : editing ? "Your changes in the list at the top are not saved yet." : `Approving does not send it. ${(view.cycle.repo ?? view.cycle.source_file_id) === null ? "That is the next step." : "Your code is not in it."}`}</p>
        </div>
      )}
      {!late && approved && stopped && <p className="fp-val-note">You approved this before the app found that. Answer for each place at the top, then approve it again.</p>}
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
      {approved && <Folded line="You approved this package. See what is in it" pkg={shown} facts={view.facts} />}
    </div>
  );
}

/** What was sent, exactly as it was, and the way to go on from there. */
export function SentPanel() {
  const { view } = usePage();
  const { view: sent, error } = usePackage();
  return (
    <Panel title="What is in your package" note={view.sent_at ? `Written to your outbox ${new Date(view.sent_at).toLocaleString(undefined, { dateStyle: "long", timeStyle: "short" })}.` : undefined}>
      {view.package_path && <p className="fp-val-note fp-val-mono">{view.package_path}</p>}
      {sent?.state === "written" && <Folded line="Show it" pkg={sent} facts={view.facts} />}
      <Outcome error={error} />
      <NewCheck />
    </Panel>
  );
}
