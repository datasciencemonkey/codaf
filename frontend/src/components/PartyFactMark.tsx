/**
 * The PartyFact mark: three concentric circles (docs/design/home-launch/reference.html).
 * Home's top bar and the workstation rail draw the same SVG; each passes its own class for size
 * and colour. The drawing is decorative: the brand name beside it is the accessible text.
 */
export function PartyFactMark({ className }: { className: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 22 22"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      aria-hidden="true"
      focusable="false"
    >
      <circle cx="11" cy="11" r="10" />
      <circle cx="11" cy="11" r="5.5" />
      <circle cx="11" cy="11" r="1.8" fill="currentColor" stroke="none" />
    </svg>
  );
}
