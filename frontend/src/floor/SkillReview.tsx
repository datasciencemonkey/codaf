import { Fragment, useCallback, useEffect, useId, useRef, useState, type Ref } from "react";
import type { SkillAdditionView } from "../api/types";
import { checkShownBundle, type BundleCheck } from "../state/agentActions";
import { AgentText } from "./ApprovalCard";
import { textSize } from "./approvalText";
import { SOURCE_KIND_LABEL, hiddenCount, revealFile, size } from "./agentSheetText";

/** Read (a check in the ring) or not yet (the ring). */
function ReadMark({ read }: { read: boolean }) {
  return (
    <svg className="fp-read-mark" data-read={read || undefined} viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
      <circle cx="8" cy="8" r="6.25" />
      {read && <path d="M5.2 8.2 7.1 10l3.7-4" />}
    </svg>
  );
}

/**
 * A file's path, plain text with hidden characters revealed, that wraps only after a slash
 * (`assets/` then `logo.png`): on a phone a long name broke mid-word (#260).
 */
function ReviewPath({ path }: { path: string }) {
  // Each segment keeps its slash (no lookbehind: Safari before 16.4 can't parse one)
  const parts = path.match(/[^/]*\/|[^/]+$/g) ?? [path];
  return (
    <span className="fp-review-path">
      {parts.map((part, i) => (
        <Fragment key={i}>
          <AgentText text={part} />
          {i < parts.length - 1 && <wbr />}
        </Fragment>
      ))}
    </span>
  );
}

/** Where the browser can tell; without it, opening a file is the best sign it was read. */
const canSeeEnds = () => typeof IntersectionObserver !== "undefined";

/**
 * The end of a file: once it has been in view (inside the file's own scroll box and the sheet's),
 * the file counts as read. Blank lines can push a payload far below what opens on screen (#191).
 */
function EndOfFile({ path, onSeen }: { path: string; onSeen(path: string): void }) {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || !canSeeEnds()) return;
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        io.disconnect();
        onSeen(path);
      }
    });
    io.observe(el);
    return () => io.disconnect();
  }, [path, onSeen]);
  return <span ref={ref} className="fp-review-end" aria-hidden="true" />;
}

function FileText({ text }: { text: string }) {
  return (
    <>
      {revealFile(text).map((part, i) =>
        part.hidden ? (
          <span key={i} className="fp-hidden-char" title="A character that would not show">
            {part.text}
          </span>
        ) : (
          part.text
        )
      )}
    </>
  );
}

function stateLine(
  check: BundleCheck | null,
  unread: number,
  total: number,
  images: number,
  blocked: string | null
): { text: string; tone: "ok" | "warn" | "err" | "muted" } {
  if (blocked) return { text: blocked, tone: "muted" };
  if (check === null) return { text: "Checking the files…", tone: "muted" };
  if (check.kind === "mismatch") {
    return { text: "What's shown here isn't what you'd approve. Discard it and check the skill again.", tone: "err" };
  }
  if (check.kind === "no_crypto") return { text: "This browser can't check the files, so the skill can't be approved here.", tone: "err" };
  if (unread > 0) {
    return { text: `Read ${total - unread} of ${total} files. A file counts once you reach its end.`, tone: "muted" };
  }
  if (check.kind === "unshown") {
    const n = check.paths.length;
    return {
      text: `${n === 1 ? "1 image isn't" : `${n} images aren't`} shown here. Approve only if you trust where this skill came from.`,
      tone: "warn",
    };
  }
  if (images > 0) {
    // The hash binds the image's bytes, but the owner has not seen them
    return {
      text: `${images === 1 ? "1 image isn't" : `${images} images aren't`} shown here, but ${images === 1 ? "it matches" : "they match"} what you would approve. Approve only if you trust where this skill came from.`,
      tone: "warn",
    };
  }
  return { text: "What you see here is exactly what you would approve.", tone: "ok" };
}

/**
 * One added skill waiting for the owner (spec §2.7 "Add a skill", #187): every file as plain
 * text with hidden characters revealed, then Approve or Discard. Approve waits until every text
 * file has been opened and the browser's hash of them matches `bundle_sha256`
 * (`checkShownBundle`); it hands back the very view this card rendered. Key the card by
 * `bundle_sha256`, so a changed bundle starts its review again.
 */
export function SkillReview({
  addition,
  blocked,
  canDiscard,
  busy,
  error,
  onApprove,
  onDiscard,
  headingRef,
}: {
  addition: SkillAdditionView;
  /** Why it can't be approved yet (signed out, no catalog), or null. */
  blocked: string | null;
  /** Signed out, nothing can be decided: Discard is a write too. */
  canDiscard: boolean;
  busy: boolean;
  error: string | null;
  onApprove(addition: SkillAdditionView): void;
  onDiscard(addition: SkillAdditionView): void;
  headingRef?: Ref<HTMLHeadingElement>;
}) {
  const headId = useId();
  const stateId = useId();
  const [check, setCheck] = useState<BundleCheck | null>(null);
  const [read, setRead] = useState<ReadonlySet<string>>(() => new Set(canSeeEnds() ? [] : ["SKILL.md"]));
  const markRead = useCallback(
    (path: string) => setRead((prev) => (prev.has(path) ? prev : new Set(prev).add(path))),
    []
  );

  useEffect(() => {
    let live = true;
    void checkShownBundle(addition).then((c) => live && setCheck(c));
    return () => {
      live = false;
    };
  }, [addition]);

  const textOf = (path: string) =>
    path === "SKILL.md" ? addition.skill_md : addition.text_files.find((f) => f.path === path)?.text;
  const texts = addition.files.filter((f) => textOf(f.path) !== undefined);
  const unread = texts.filter((f) => !read.has(f.path)).length;
  const hidden = texts.reduce((n, f) => n + hiddenCount(revealFile(textOf(f.path) ?? "")), 0);
  const total = addition.files.reduce((n, f) => n + f.size, 0);
  const state = stateLine(check, unread, texts.length, addition.files.length - texts.length, blocked);
  const approvable = !blocked && !busy && unread === 0 && (check?.kind === "verified" || check?.kind === "unshown");

  return (
    <article className="fp-review" aria-labelledby={headId}>
      <header className="fp-review-head">
        <h4 className="fp-review-name" id={headId} tabIndex={-1} ref={headingRef}>
          <AgentText text={addition.name} />
        </h4>
        <p className="fp-review-desc">
          <AgentText text={addition.description} />
        </p>
        <p className="fp-review-meta">
          {SOURCE_KIND_LABEL[addition.source_kind]} · <AgentText text={addition.source_ref} /> · {addition.files.length}{" "}
          {addition.files.length === 1 ? "file" : "files"} · {size(total)} ·{" "}
          <span title={addition.bundle_sha256}>sha256 {addition.bundle_sha256.slice(0, 12)}</span>
        </p>
      </header>
      <p className="fp-review-lead">Review every file before you approve. Shown as plain text.</p>
      <ol className="fp-review-files">
        {addition.files.map((f) => {
          const text = textOf(f.path);
          if (text === undefined) {
            return (
              <li key={f.path} className="fp-review-file" data-kind="image">
                <span className="fp-review-row">
                  <svg className="fp-read-mark" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
                    <rect x="2.5" y="2.5" width="11" height="11" strokeDasharray="2 2" />
                  </svg>
                  <ReviewPath path={f.path} />
                  <span className="fp-review-size">image, not shown · {size(f.size)}</span>
                </span>
              </li>
            );
          }
          return (
            <li key={f.path} className="fp-review-file">
              <details
                open={f.path === "SKILL.md"}
                onToggle={(e) => {
                  if (e.currentTarget.open && !canSeeEnds()) markRead(f.path);
                }}
              >
                <summary className="fp-review-row">
                  <ReadMark read={read.has(f.path)} />
                  <ReviewPath path={f.path} />
                  <span className="fp-review-size">{textSize(text)}</span>
                  <svg className="fp-chevron" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">
                    <path d="M3.5 2.5 6 5 3.5 7.5" fill="none" stroke="currentColor" strokeWidth="1.25" />
                  </svg>
                </summary>
                <pre className="fp-review-pre" tabIndex={0} role="region" aria-label={`${f.path}, as plain text`}>
                  <FileText text={text} />
                  <EndOfFile path={f.path} onSeen={markRead} />
                </pre>
              </details>
            </li>
          );
        })}
      </ol>
      {hidden > 0 && (
        <p className="fp-review-state" data-tone="warn">
          {hidden === 1
            ? "1 character that would not show is marked with its code, like U+202E."
            : `${hidden} characters that would not show are marked with their codes, like U+202E.`}
        </p>
      )}
      <p className="fp-review-state" data-tone={state.tone} id={stateId}>
        {state.tone === "ok" && <ReadMark read />}
        {state.text}
      </p>
      {error && (
        <p className="fp-sheet-error" role="alert">
          <AgentText text={error} />
        </p>
      )}
      <div className="fp-review-actions">
        <button
          type="button"
          className="fp-review-discard"
          disabled={busy || !canDiscard}
          aria-describedby={canDiscard ? undefined : stateId}
          onClick={() => onDiscard(addition)}
        >
          Discard
        </button>
        <button
          type="button"
          className="fp-review-approve"
          disabled={!approvable}
          aria-describedby={stateId}
          aria-busy={busy || undefined}
          onClick={() => onApprove(addition)}
        >
          Approve
        </button>
      </div>
    </article>
  );
}
