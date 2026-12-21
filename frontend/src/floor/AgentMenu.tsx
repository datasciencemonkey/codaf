import { useEffect, useId, useRef, useState } from "react";
import { MoreIcon } from "../components/Icons";
import "./conversation.styles.css";

export interface AgentMenuItem {
  label: string;
  onSelect(): void;
}

/**
 * The agent panel's menu (#303): a small menu button with the conversation's actions. Plain
 * menu-button keyboard rules: Enter, Space or ArrowDown opens it on the first item; ArrowUp and
 * ArrowDown move, Home and End jump; Escape closes it and gives focus back (without collapsing
 * the panel); Tab or a click outside closes it.
 */
export function AgentMenu({ items, onFocus, onBlur }: { items: AgentMenuItem[]; onFocus?(): void; onBlur?(): void }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const itemsOf = () => Array.from(menu.current?.querySelectorAll<HTMLButtonElement>("[role=menuitem]") ?? []);
  const close = (refocus: boolean) => {
    setOpen(false);
    if (refocus) button.current?.focus();
  };

  useEffect(() => {
    if (!open) return;
    itemsOf()[0]?.focus();
    const outside = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!menu.current?.contains(t) && !button.current?.contains(t)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);

  return (
    <div className="fp-agent-menu-wrap">
      <button
        ref={button}
        type="button"
        className="fp-icon-btn"
        aria-label="More"
        title="More"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (e.key !== "ArrowDown") return;
          e.preventDefault();
          setOpen(true);
        }}
        onFocus={onFocus}
        onBlur={onBlur}
      >
        <MoreIcon size={14} />
      </button>
      {open && (
        <div
          ref={menu}
          id={menuId}
          className="fp-agent-menu"
          role="menu"
          aria-label="Conversation"
          onKeyDown={(e) => {
            const all = itemsOf();
            const at = all.indexOf(document.activeElement as HTMLButtonElement);
            const go = (i: number) => all[(i + all.length) % all.length]?.focus();
            if (e.key === "Escape") {
              // The panel steps down on Escape; here it only closes the menu
              e.stopPropagation();
              close(true);
            } else if (e.key === "ArrowDown") go(at + 1);
            else if (e.key === "ArrowUp") go(at - 1);
            else if (e.key === "Home") go(0);
            else if (e.key === "End") go(all.length - 1);
            else if (e.key === "Tab") return close(false);
            else return;
            e.preventDefault();
          }}
        >
          {items.map((item) => (
            <button
              key={item.label}
              type="button"
              role="menuitem"
              className="fp-agent-menu-item"
              tabIndex={-1}
              onClick={() => {
                // Focus goes back to More first, so a sheet that opens remembers it as its opener
                close(true);
                item.onSelect();
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** Focus an element once it is on screen (a sheet that opens on the next hash change). */
export function focusWhenShown(id: string, frames = 30): void {
  const el = document.getElementById(id);
  if (el) {
    el.scrollIntoView?.({ block: "start" });
    el.focus({ preventScroll: true });
    return;
  }
  if (frames > 0) window.requestAnimationFrame(() => focusWhenShown(id, frames - 1));
}
