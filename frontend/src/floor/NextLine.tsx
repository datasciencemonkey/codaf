import type { NextLine as NextLineData } from "./nextLine";

/**
 * The one line at the top of the Floor (spec §2.4). Its button is the only Lava button on the
 * screen: the single next action.
 */
export function NextLine({ line, onAction }: { line: NextLineData; onAction(): void }) {
  return (
    <div className="fp-next" data-testid="next-line">
      <span className="fp-label fp-next-label">Next</span>
      <p className="fp-next-text" aria-live="polite">
        {line.text}
      </p>
      {line.action && (
        <button type="button" className="fp-next-action" data-action={line.action.kind} onClick={onAction}>
          {line.action.label}
        </button>
      )}
    </div>
  );
}
