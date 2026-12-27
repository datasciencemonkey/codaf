import { useEffect, useId, useRef, useState } from "react";
import type { ReusableSandboxView, SandboxSettingsView } from "../api/sandboxes";
import type { AgentAction } from "../state/agentActions";
import { HoldButton } from "../components/HoldButton";
import "./needsYou.styles.css";
import "./sandboxes.styles.css";

/** The one switch for where new runs go (#318): on is `reuse`, off is `new_each_run` (#312). */
export const PREFER_LABEL = "Prefer same Sandbox when available";
/** The one line under it (the design's own words). */
export const PREFER_COPY =
  "New runs join this Sandbox when there's room, each in its own folder. Otherwise they get their own.";

/** The confirm a row's Stop or Delete opens before the write. */
type Confirm = { name: string; kind: "stop" | "delete" };

/** Whether the backend reports how many runs are in a Sandbox (#312; null until it does). */
const reportsRuns = (box: ReusableSandboxView) => box.active_runs !== null && box.capacity !== null;

/**
 * One reusable Sandbox's state, in plain words. Once the backend reports the runs in it, their
 * count (`boxLoad`) says what "In use by run …" said for one run at a time.
 */
export function boxWords(box: ReusableSandboxView): string {
  if (box.status === "creating") return "Being created…";
  if (box.status === "failed") return box.status_reason ? `Failed: ${box.status_reason}` : "Failed";
  if (box.status === "retired") return box.status_reason ?? "No longer used for runs";
  if (box.in_use_by_run_id && !reportsRuns(box)) return `In use by run ${box.in_use_by_run_id}`;
  switch (box.state) {
    case "running":
      return "Running";
    case "starting":
      return "Starting…";
    case "stopping":
      return "Stopping…";
    case "stopped":
      return "Stopped · the next run starts it again";
    case "gone":
      return "Deleted outside PartyFact";
    default:
      return "Ready";
  }
}

/**
 * A Sandbox's runs out of its room (#318): "2 of 4 in use", open chats included. Null while the
 * backend doesn't report it, and for one no run can be in (being created, failed, retired, or
 * stopped or gone with none).
 */
export function boxLoad(box: ReusableSandboxView): string | null {
  if (!reportsRuns(box) || box.status !== "ready") return null;
  if ((box.state === "stopped" || box.state === "gone") && box.active_runs === 0) return null;
  return `${box.active_runs} of ${box.capacity} in use`;
}

/** Delete's warning when runs are still in the Sandbox: their chats close with it (#318). */
export function closesChats(runs: number): string {
  return runs === 1
    ? "1 run is in it now. Deleting it closes that run's chat."
    : `${runs} runs are in it now. Deleting it closes their chats.`;
}

/**
 * Stop's warning (#318): a Stop closes the open chats in the Sandbox (#315). Stop is offered only
 * while no run works in it, so then `active_runs` counts open chats alone; null: not counted.
 */
export function stopsChats(chats: number | null): string {
  if (chats === null) return "Stopping closes any open chats in this Sandbox.";
  return chats === 1 ? "Stopping closes 1 open chat." : `Stopping closes ${chats} open chats.`;
}

/** The slots drawn beside the count, up to this many; a larger room is the count alone. */
const MAX_SLOTS = 8;

/**
 * One slot per place in a Sandbox, filled where a run holds it. Drawn in SVG with presentation
 * attributes, not one CSS rule per part: every selector a Floor stylesheet adds is matched by
 * jsdom in every Floor test (see project-knowhow/prefer-same-sandbox-ui-318.md).
 */
function Slots({ taken, room }: { taken: number; room: number }) {
  return (
    <svg width={room * 9 - 3} height="12" viewBox={`0 0 ${room * 9 - 3} 12`} aria-hidden="true">
      {Array.from({ length: room }, (_, i) => (
        <rect key={i} x={i * 9 + 0.5} y="0.5" width="5" height="11" rx="1" stroke="currentColor" fill={i < taken ? "currentColor" : "none"} />
      ))}
    </svg>
  );
}

/**
 * The Agent sheet's Sandboxes section (#290, #318): one switch, "Prefer same Sandbox when
 * available". Off (the default), each new run gets a new Sandbox; on, new runs join the picked
 * PartyFact Sandbox while it has room, each in its own folder, and otherwise get their own. Below
 * it, the picker of PartyFact's Sandboxes, plus creating, stopping and deleting them. Only the
 * Sandboxes the backend lists are shown; a write's refusal comes back in the backend's own words,
 * beside the control it is about.
 */
export function SandboxSettings({
  settings,
  busy,
  errors,
  onAct,
}: {
  /** `AgentView.sandboxes`; null on a build that has no Sandbox setting. */
  settings: SandboxSettingsView | null;
  busy: ReadonlySet<string>;
  errors: Record<string, string>;
  onAct: (key: string, action: AgentAction) => void;
}) {
  const id = useId();
  // The switch turned on here, before a Sandbox is picked: nothing is written until one is
  const [reuseOpen, setReuseOpen] = useState(false);
  // Once one is picked the switch follows the saved setting only: a Delete that makes the backend
  // fall back to a new Sandbox for each run turns it off
  const saved = settings?.mode;
  useEffect(() => {
    if (saved === "reuse") setReuseOpen(false);
  }, [saved]);
  // The one confirm open: Delete's always, Stop's when it would close open chats
  const [confirming, setConfirming] = useState<Confirm | null>(null);
  const openers = useRef(new Map<string, HTMLButtonElement>());
  const openerKey = (c: Confirm) => `${c.kind}:${c.name}`;

  // A run took the box meanwhile: the confirm goes, and does not come back on its own
  const target = settings?.sandboxes.find((b) => b.name === confirming?.name);
  const allowed = confirming?.kind === "stop" ? (target?.can_stop ?? false) : (target?.can_delete ?? false);
  useEffect(() => {
    if (confirming && !allowed) setConfirming(null);
  }, [confirming, allowed]);

  const stepBack = (c: Confirm) => {
    setConfirming(null);
    window.setTimeout(() => openers.current.get(openerKey(c))?.focus(), 0);
  };
  const toggle = (c: Confirm) =>
    setConfirming(confirming?.name === c.name && confirming.kind === c.kind ? null : c);
  const opener = (c: Confirm) => (el: HTMLButtonElement | null) => {
    if (el) openers.current.set(openerKey(c), el);
    else openers.current.delete(openerKey(c));
  };

  if (!settings) {
    return <p className="fp-muted">Every run gets a new Sandbox.</p>;
  }
  const reuse = settings.mode === "reuse" || reuseOpen;
  // On here, with nothing saved yet: the picker says what the switch waits for
  const pending = reuse && settings.mode !== "reuse";
  // Every setting write is one key, so two never race; a busy radio stays focusable
  const modeBusy = busy.has("sandbox:mode");
  const boxes = settings.sandboxes;

  return (
    <div className="fp-boxes-area">
      <div className="fp-switch-row">
        <span id={`${id}-prefer`}>{PREFER_LABEL}</span>
        <button
          type="button"
          role="switch"
          className="fp-switch"
          aria-checked={reuse}
          aria-labelledby={`${id}-prefer`}
          aria-describedby={pending ? `${id}-copy ${id}-pick` : `${id}-copy`}
          aria-disabled={modeBusy || undefined}
          aria-busy={modeBusy || undefined}
          onClick={() => {
            if (modeBusy) return;
            if (!reuse) return setReuseOpen(true);
            setReuseOpen(false);
            if (settings.mode !== "new_each_run") onAct("sandbox:mode", { type: "set_sandbox_mode", mode: "new_each_run" });
          }}
        >
          <span className="fp-switch-knob" aria-hidden="true" />
        </button>
      </div>
      <p className="fp-muted" id={`${id}-copy`}>
        {PREFER_COPY}
      </p>
      {errors["sandbox:mode"] && (
        <p className="fp-sheet-error" role="alert">
          {errors["sandbox:mode"]}
        </p>
      )}

      {reuse && (
        <div className="fp-box-picker">
          {pending && (
            <p className="fp-muted" id={`${id}-pick`}>
              Pick one: new runs join it from then on.
            </p>
          )}
          {boxes.length === 0 ? (
            <p className="fp-muted">No reusable Sandbox yet.</p>
          ) : (
            <div role="radiogroup" aria-label="Sandbox runs go to">
            <ul className="fp-box-list" aria-label="Reusable Sandboxes">
              {boxes.map((box) => {
                const stopKey = `box:${box.name}:stop`;
                const deleteKey = `box:${box.name}:delete`;
                const rowBusy = busy.has(stopKey) || busy.has(deleteKey);
                const copyId = `${id}-del-${box.name}`;
                const warnId = `${id}-warn-${box.name}`;
                const stateId = `${id}-state-${box.name}`;
                const loadId = `${id}-load-${box.name}`;
                const confirmId = `${id}-confirm-${box.name}`;
                const problem = errors[stopKey] ?? errors[deleteKey];
                const load = boxLoad(box);
                const inIt = box.active_runs ?? 0;
                // Stop asks first only when it may close open chats (#315); otherwise it just stops
                const stopAsks = box.active_runs === null || box.active_runs > 0;
                const open = confirming?.name === box.name ? confirming.kind : null;
                const stop: Confirm = { name: box.name, kind: "stop" };
                const del: Confirm = { name: box.name, kind: "delete" };
                return (
                  <li className="fp-box-row" key={box.name} data-status={box.status} data-selected={box.selected || undefined}>
                    <label className="fp-box-pick">
                      <input
                        type="radio"
                        name={`${id}-box`}
                        checked={box.selected}
                        disabled={!box.can_select}
                        aria-disabled={modeBusy || rowBusy || undefined}
                        aria-describedby={[stateId, load && loadId, `${id}-copy`].filter(Boolean).join(" ")}
                        onChange={() => {
                          if (modeBusy || rowBusy) return;
                          onAct("sandbox:mode", { type: "use_sandbox", name: box.name });
                        }}
                      />
                      <span className="fp-box-name">{box.name}</span>
                    </label>
                    <span className="fp-box-state">
                      <span id={stateId}>{boxWords(box)}</span>
                      {load && (
                        <span className="fp-box-load" id={loadId}>
                          {box.capacity! <= MAX_SLOTS && <Slots taken={box.active_runs!} room={box.capacity!} />}
                          {load}
                        </span>
                      )}
                    </span>
                    <span className="fp-box-actions">
                      {box.can_stop &&
                        (stopAsks ? (
                          <button
                            type="button"
                            className="fp-text-btn"
                            aria-label={`Stop ${box.name}`}
                            aria-expanded={open === "stop"}
                            aria-controls={open === "stop" ? confirmId : undefined}
                            disabled={rowBusy}
                            ref={opener(stop)}
                            onClick={() => toggle(stop)}
                          >
                            {busy.has(stopKey) ? "Stopping…" : "Stop"}
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="fp-text-btn"
                            aria-label={`Stop ${box.name}`}
                            disabled={rowBusy}
                            onClick={() => onAct(stopKey, { type: "stop_sandbox", name: box.name })}
                          >
                            {busy.has(stopKey) ? "Stopping…" : "Stop"}
                          </button>
                        ))}
                      {box.can_delete && (
                        <button
                          type="button"
                          className="fp-text-btn"
                          aria-label={`Delete Sandbox ${box.name}`}
                          aria-expanded={open === "delete"}
                          aria-controls={open === "delete" ? confirmId : undefined}
                          disabled={rowBusy}
                          ref={opener(del)}
                          onClick={() => toggle(del)}
                        >
                          Delete Sandbox
                        </button>
                      )}
                    </span>
                    {open && (open === "stop" ? box.can_stop : box.can_delete) && (
                      <div
                        className="fp-box-confirm"
                        id={confirmId}
                        role="group"
                        aria-label={`${open === "stop" ? "Stop" : "Delete"} ${box.name}`}
                        onKeyDown={(e) => {
                          if (e.key !== "Escape") return;
                          // The sheet closes on Escape at the document; here it only steps back
                          e.stopPropagation();
                          stepBack({ name: box.name, kind: open });
                        }}
                      >
                        {open === "stop" ? (
                          <>
                            <p className="fp-box-copy" id={copyId}>
                              Stop {box.name}? Its files stay, and the next run starts it again.
                            </p>
                            <p className="fp-box-copy fp-box-warn" id={warnId}>
                              {stopsChats(box.active_runs)}
                            </p>
                          </>
                        ) : (
                          <>
                            <p className="fp-box-copy" id={copyId}>
                              Delete {box.name}? Its files go with it, earlier runs' folders too. Your runs, pull requests and run folders stay.
                            </p>
                            {inIt > 0 && (
                              <p className="fp-box-copy fp-box-warn" id={warnId}>
                                {closesChats(inIt)}
                              </p>
                            )}
                          </>
                        )}
                        <span className="fp-box-confirm-actions">
                          {open === "stop" ? (
                            <HoldButton
                              key={`stop:${box.name}`}
                              label="Hold to stop"
                              stepLabel="Stop"
                              confirmLabel="Confirm stop"
                              busyLabel="Stopping…"
                              busy={busy.has(stopKey)}
                              describedBy={`${copyId} ${warnId}`}
                              onConfirm={() => {
                                setConfirming(null);
                                onAct(stopKey, { type: "stop_sandbox", name: box.name });
                              }}
                            />
                          ) : (
                            <HoldButton
                              key={`delete:${box.name}`}
                              label="Hold to delete"
                              stepLabel="Delete"
                              confirmLabel="Confirm delete"
                              busyLabel="Deleting…"
                              busy={busy.has(deleteKey)}
                              describedBy={inIt > 0 ? `${copyId} ${warnId}` : copyId}
                              onConfirm={() => {
                                setConfirming(null);
                                onAct(deleteKey, { type: "delete_sandbox", name: box.name });
                              }}
                            />
                          )}
                          <button type="button" className="fp-text-btn" onClick={() => stepBack({ name: box.name, kind: open })}>
                            Keep it
                          </button>
                        </span>
                      </div>
                    )}
                    {problem && (
                      <p className="fp-box-problem" role="alert">
                        {problem}
                      </p>
                    )}
                  </li>
                );
              })}
            </ul>
            </div>
          )}
          <div className="fp-box-create">
            <button
              type="button"
              className="fp-box-create-btn"
              disabled={!settings.can_create || busy.has("sandbox:create")}
              aria-describedby={settings.create_blocked_reason ? `${id}-why` : undefined}
              onClick={() => onAct("sandbox:create", { type: "create_sandbox" })}
            >
              {busy.has("sandbox:create") ? "Creating…" : "Create a reusable Sandbox"}
            </button>
            {settings.create_blocked_reason && (
              <span className="fp-muted" id={`${id}-why`}>
                {settings.create_blocked_reason}
              </span>
            )}
          </div>
          {errors["sandbox:create"] && (
            <p className="fp-sheet-error" role="alert">
              {errors["sandbox:create"]}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
