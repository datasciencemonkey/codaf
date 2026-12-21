import type { ReactNode } from "react";

/**
 * A Floor section: a mono label, a hairline to the edge, and its count (spec §2.3). A count
 * the Floor could not read is a dash, never a zero (#269).
 */
export function Section({
  id,
  label,
  count,
  note,
  adornment,
  children,
}: {
  id: string;
  label: string;
  count: number | null;
  /** Words before the count, for what the count leaves out ("2 need you", #302). */
  note?: string | null;
  /** A small picture after the label (the Working header's belt, #293). */
  adornment?: ReactNode;
  children: ReactNode;
}) {
  const headingId = `floor-section-${id}`;
  return (
    <section className="fp-section" aria-labelledby={headingId} data-section={id} data-flip={`section:${id}`} data-flip-kind="section">
      <h2 className="fp-section-head" id={headingId} tabIndex={-1}>
        <span className="fp-label">{label}</span>
        {adornment}
        <span className="fp-section-rule" aria-hidden="true" />
        {note && <span className="fp-section-note">{note}</span>}
        <span className="fp-count" data-tick={`section:${id}`}>
          {count ?? "–"}
        </span>
      </h2>
      {children}
    </section>
  );
}
