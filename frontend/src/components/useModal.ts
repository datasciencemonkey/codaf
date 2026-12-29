import { useEffect, useLayoutEffect, useRef, type RefObject } from "react";

/**
 * What every dialog of the app shares (#503): the page behind it is inert, Tab stays inside, Escape
 * closes the top one only, and focus goes back to where it was. The dialog renders its host into
 * `document.body` (`Modal.tsx`), so "everything behind it" is the body's other children.
 *
 * With one dialog over another, the lower one is inert too, until the upper one is closed.
 */
interface Open {
  host: HTMLElement;
  panel: () => HTMLElement | null;
  /** What had the focus before it opened. */
  from: Element | null;
  close: () => void;
}

const open: Open[] = [];
const top = () => open[open.length - 1];
/** What is inert because of a dialog. What was inert before is never touched. */
const held = new Set<Element>();
/** While one dialog gives way to another in the same render: where the first one came from. */
let handedOn: Element | null = null;

function holdThePage() {
  const free = top()?.host;
  for (const el of held) {
    if (free && el !== free && el.isConnected) continue;
    el.removeAttribute("inert");
    held.delete(el);
  }
  if (!free) return;
  for (const el of document.body.children) {
    if (el === free || el.hasAttribute("inert")) continue;
    el.setAttribute("inert", "");
    held.add(el);
  }
}

function onKey(e: KeyboardEvent) {
  // A control inside that used the key itself, to step back, has stopped or prevented it
  if (e.key !== "Escape" || e.defaultPrevented) return;
  e.preventDefault();
  top()?.close();
}

function enter(modal: Omit<Open, "from">): Open {
  const at = document.activeElement;
  const leaving = !at || at === document.body || (at.closest("[data-modal]") !== null && !open.some((m) => m.host.contains(at)));
  const entry = { ...modal, from: (leaving && handedOn) || at };
  if (open.length === 0) document.addEventListener("keydown", onKey);
  open.push(entry);
  holdThePage();
  return entry;
}

function leave(entry: Open) {
  open.splice(open.indexOf(entry), 1);
  if (open.length === 0) document.removeEventListener("keydown", onKey);
  handedOn = entry.from;
  holdThePage();
}

/** Only when the focus went with the dialog: something else may have taken it by now. */
function giveBack({ host, from }: Open) {
  handedOn = null;
  const at = document.activeElement;
  if (at && at !== document.body && !host.contains(at)) return;
  if (from instanceof HTMLElement) from.focus({ preventScroll: true });
  // Gone, hidden or disabled by now. The page then has the focus nowhere, and its own rules apply
  if (from !== document.activeElement) top()?.panel()?.focus({ preventScroll: true });
}

const STOPS = "a[href], button, input, select, textarea, summary, iframe, video, [tabindex]";

/** Focus the first or the last control of the dialog. The browser says which ones can take it. */
export function focusEnd(host: HTMLElement, end: "first" | "last"): void {
  const stops = [...host.querySelectorAll<HTMLElement>(STOPS)].filter((el) => el.tabIndex >= 0 && el.dataset.modalEdge === undefined);
  for (const el of end === "first" ? stops : stops.reverse()) {
    el.focus();
    if (document.activeElement === el) return;
  }
}

export function useModal({ isOpen, hostRef, focusRef, onClose }: {
  isOpen: boolean;
  hostRef: RefObject<HTMLElement | null>;
  /** What takes the focus as it opens. */
  focusRef: RefObject<HTMLElement | null>;
  onClose: () => void;
}): void {
  const close = useRef(onClose);
  close.current = onClose;
  const entry = useRef<Open | null>(null);

  // Before the next paint, so no press and no key reaches what is no longer there for them
  useLayoutEffect(() => {
    if (!isOpen || !hostRef.current) return;
    const mine = enter({ host: hostRef.current, panel: () => focusRef.current, close: () => close.current() });
    entry.current = mine;
    return () => leave(mine);
  }, [isOpen, hostRef, focusRef]);

  // After it: React puts the focus back to where it was when a render began
  useEffect(() => {
    const mine = entry.current;
    if (!isOpen || !mine) return;
    focusRef.current?.focus({ preventScroll: true });
    return () => giveBack(mine);
  }, [isOpen, focusRef]);
}
