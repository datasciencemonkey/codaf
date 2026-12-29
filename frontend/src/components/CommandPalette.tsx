import { useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useOverlayPresence } from "../motion/useMotion";
import { CloseIcon, SearchIcon } from "./Icons";
import { ModalHost } from "./Modal";
import { useModal } from "./useModal";

export interface PaletteCommand {
  id: string;
  label: string;
  group: string;
  shortcut?: string;
  /** Short muted note on the right, e.g. why an action is unavailable. */
  hint?: string;
  run: () => void;
}

interface Props {
  open: boolean;
  onClose: () => void;
  commands: PaletteCommand[];
}

export function CommandPalette({ open, onClose, commands }: Props) {
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [wasOpen, setWasOpen] = useState(open);
  const inputRef = useRef<HTMLInputElement | null>(null);

  // Start every opening from a clean list. Done while rendering (not in an effect) so the rows
  // the reveal staggers are the ones that will actually be on screen.
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) {
      setQuery("");
      setActiveIndex(0);
    }
  }
  const { present, backdropRef, panelRef } = useOverlayPresence(open, ".codaf-palette-item");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter(
      (c) => c.label.toLowerCase().includes(q) || c.group.toLowerCase().includes(q)
    );
  }, [commands, query]);

  const hostRef = useRef<HTMLDivElement | null>(null);
  useModal({ isOpen: open, hostRef, focusRef: inputRef, onClose });

  useEffect(() => {
    if (activeIndex >= filtered.length) {
      setActiveIndex(0);
    }
  }, [filtered.length, activeIndex]);

  // The list scrolls (a repo per command outgrows it), so keep the selection visible.
  // Keyed on the selection and query, not the list: the app rebuilds its commands on every
  // live-state poll, which must not yank a list the user scrolled by hand.
  useEffect(() => {
    if (!open) return;
    panelRef.current
      ?.querySelector<HTMLElement>(".codaf-palette-item.is-selected")
      ?.scrollIntoView?.({ block: "nearest" });
  }, [open, activeIndex, query, panelRef]);

  if (!present) return null;

  const execute = (cmd: PaletteCommand | undefined) => {
    if (!cmd) return;
    // Closed first, all the way: a command may move the focus, and the page is inert until then
    flushSync(onClose);
    cmd.run();
  };

  return (
    <ModalHost hostRef={hostRef} isOpen={open}>
      <div
        ref={backdropRef}
        className="codaf-palette-backdrop"
        role="dialog"
        aria-modal="true"
        aria-label="Command Palette"
        data-testid="command-palette"
        inert={!open}
        onClick={(e) => {
          if (e.target === e.currentTarget) onClose();
        }}
      >
        <div ref={panelRef} className="codaf-palette">
          <div className="codaf-palette-head">
            <SearchIcon size={16} />
            <input
              ref={inputRef}
              aria-label="Filter commands"
              placeholder="Go to a view or a repo's runs, or run an action..."
              value={query}
              onChange={(e) => {
                // Enter runs the best (first) match: a row hovered before typing never keeps the
                // selection (Chrome fires mouseenter on rows that open under a resting pointer)
                setQuery(e.target.value);
                setActiveIndex(0);
              }}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown") {
                  e.preventDefault();
                  setActiveIndex((i) => (filtered.length ? (i + 1) % filtered.length : 0));
                } else if (e.key === "ArrowUp") {
                  e.preventDefault();
                  setActiveIndex((i) =>
                    filtered.length ? (i - 1 + filtered.length) % filtered.length : 0
                  );
                } else if (e.key === "Enter") {
                  e.preventDefault();
                  execute(filtered[activeIndex]);
                }
              }}
            />
            <button
              type="button"
              className="btn-ghost btn-icon"
              aria-label="Close command palette"
              onClick={onClose}
            >
              <CloseIcon size={15} />
            </button>
          </div>

          <div className="codaf-palette-list" role="listbox">
            {filtered.length === 0 ? (
              <div className="codaf-palette-empty">No matching commands for “{query}”.</div>
            ) : (
              filtered.map((cmd, idx) => (
                <button
                  key={cmd.id}
                  type="button"
                  role="option"
                  aria-selected={idx === activeIndex}
                  className={`codaf-palette-item ${idx === activeIndex ? "is-selected" : ""}`}
                  title={cmd.label}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={() => execute(cmd)}
                >
                  <span className="codaf-palette-label">
                    <span className="codaf-palette-group">{cmd.group}</span>
                    <span className="codaf-palette-text">{cmd.label}</span>
                  </span>
                  {cmd.hint && <span className="codaf-palette-hint">{cmd.hint}</span>}
                  {cmd.shortcut && <kbd className="codaf-kbd">{cmd.shortcut}</kbd>}
                </button>
              ))
            )}
          </div>
        </div>
      </div>
    </ModalHost>
  );
}
