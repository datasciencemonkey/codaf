import { useId, useState } from "react";
import type { ReusableSandboxView, SandboxSettingsView } from "../api/sandboxes";
import type { AgentAction } from "../state/agentActions";
import { HoldButton } from "./HoldButton";
import "./needsYou.styles.css";
import "./sandboxes.styles.css";

/** What the sheet says about sharing one Sandbox (#290). */
export const REUSE_COPY =
  "Runs share this Sandbox one at a time and can see earlier runs' files. It keeps running until its 24-hour limit; if it stops, the next run restarts it.";

/** One reusable Sandbox's state, in plain words. */
export function boxWords(box: ReusableSandboxView): string {
  if (box.status === "creating") return "Being created…";
  if (box.status === "failed") return box.status_reason ? `Failed: ${box.status_reason}` : "Failed";
  if (box.status === "retired") return box.status_reason ?? "No longer used for runs";
  if (box.in_use_by_run_id) return `In use by run ${box.in_use_by_run_id}`;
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
 * The Agent sheet's Sandboxes section (#290): where runs go, a new Sandbox for each run (the
 * default) or one reusable Sandbox PartyFact created and hardened, plus creating, stopping and
 * deleting those. Only the Sandboxes the backend lists are shown; a write's refusal comes back
 * in the backend's own words, beside the control it is about.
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
  // "Reuse a Sandbox" picked here, before a Sandbox is: nothing is written until one is picked
  const [reuseOpen, setReuseOpen] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);

  if (!settings) {
    return <p className="fp-muted">Every run gets a new Sandbox.</p>;
  }
  const reuse = settings.mode === "reuse" || reuseOpen;
  const modeBusy = busy.has("sandbox:mode");
  const boxes = settings.sandboxes;

  return (
    <div className="fp-boxes-area">
      <div className="fp-box-modes" role="radiogroup" aria-label="Where runs go">
        <label className="fp-box-mode">
          <input
            type="radio"
            name={`${id}-mode`}
            checked={!reuse}
            disabled={modeBusy}
            onChange={() => {
              setReuseOpen(false);
              if (settings.mode !== "new_each_run") onAct("sandbox:mode", { type: "set_sandbox_mode", mode: "new_each_run" });
            }}
          />
          <span>New Sandbox for each run (default)</span>
        </label>
        <label className="fp-box-mode">
          <input type="radio" name={`${id}-mode`} checked={reuse} disabled={modeBusy} onChange={() => setReuseOpen(true)} />
          <span>Reuse a Sandbox</span>
        </label>
      </div>
      {errors["sandbox:mode"] && (
        <p className="fp-sheet-error" role="alert">
          {errors["sandbox:mode"]}
        </p>
      )}

      {reuse && (
        <div className="fp-box-picker">
          <p className="fp-muted" id={`${id}-copy`}>
            {REUSE_COPY}
          </p>
          {settings.mode === "reuse" ? null : (
            <p className="fp-muted">Pick one: new runs go to it from then on.</p>
          )}
          {boxes.length === 0 ? (
            <p className="fp-muted">No reusable Sandbox yet.</p>
          ) : (
            <ul className="fp-box-list" aria-label="Reusable Sandboxes">
              {boxes.map((box) => {
                const key = `box:${box.name}`;
                const rowBusy = busy.has(key);
                const copyId = `${id}-del-${box.name}`;
                return (
                  <li className="fp-box-row" key={box.name} data-status={box.status} data-selected={box.selected || undefined}>
                    <label className="fp-box-pick">
                      <input
                        type="radio"
                        name={`${id}-box`}
                        checked={box.selected}
                        disabled={!box.can_select || rowBusy || modeBusy}
                        aria-describedby={`${id}-copy`}
                        onChange={() => onAct(key, { type: "use_sandbox", name: box.name })}
                      />
                      <span className="fp-box-name">{box.name}</span>
                    </label>
                    <span className="fp-box-state">{boxWords(box)}</span>
                    <span className="fp-box-actions">
                      {box.can_stop && (
                        <button type="button" className="fp-text-btn" disabled={rowBusy} onClick={() => onAct(key, { type: "stop_sandbox", name: box.name })}>
                          {rowBusy ? "Stopping…" : "Stop"}
                        </button>
                      )}
                      {box.can_delete && deleting !== box.name && (
                        <button type="button" className="fp-text-btn" disabled={rowBusy} onClick={() => setDeleting(box.name)}>
                          Delete Sandbox
                        </button>
                      )}
                    </span>
                    {box.can_delete && deleting === box.name && (
                      <div className="fp-box-confirm">
                        <p className="fp-box-copy" id={copyId}>
                          Delete {box.name}? Its files go with it, earlier runs' folders too. Your runs, pull requests and run folders stay.
                        </p>
                        <span className="fp-box-confirm-actions">
                          <HoldButton
                            key={box.name}
                            label="Hold to delete"
                            stepLabel="Delete"
                            confirmLabel="Confirm delete"
                            busyLabel="Deleting…"
                            busy={rowBusy}
                            describedBy={copyId}
                            onConfirm={() => {
                              setDeleting(null);
                              onAct(key, { type: "delete_sandbox", name: box.name });
                            }}
                          />
                          <button type="button" className="fp-text-btn" onClick={() => setDeleting(null)}>
                            Keep it
                          </button>
                        </span>
                      </div>
                    )}
                    {errors[key] && (
                      <p className="fp-box-problem" role="alert">
                        {errors[key]}
                      </p>
                    )}
                  </li>
                );
              })}
            </ul>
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
