import { useState } from "react";
import { useOverlayPresence } from "../motion/useMotion";
import { AlertIcon, CloseIcon, ShieldIcon } from "./Icons";

export interface StepUpSheetState {
  status: "waiting" | "cancelled" | "error";
  actionLabel: string;
  message?: string;
}

interface Props {
  state: StepUpSheetState | null;
  onDismiss: () => void;
}

export function StepUpSheet({ state: liveState, onDismiss }: Props) {
  // Keep the last prompt on screen while the sheet plays its exit
  const [shown, setShown] = useState(liveState);
  if (liveState && liveState !== shown) setShown(liveState);
  const { present, backdropRef, panelRef } = useOverlayPresence(liveState !== null);
  const state = liveState ?? shown;

  if (!present || !state) return null;

  return (
    <div
      ref={backdropRef}
      className="codaf-palette-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Passkey Verification"
      data-testid="stepup-sheet"
      inert={liveState === null}
    >
      <div ref={panelRef} className="codaf-stepup-card">
        <div className="codaf-item-row">
          <div className="codaf-item-title-group">
            {state.status === "waiting" ? <ShieldIcon size={17} /> : <AlertIcon size={17} />}
            <strong>
              {state.status === "waiting"
                ? "Confirm with your Passkey"
                : state.status === "cancelled"
                  ? "Passkey Confirmation Cancelled"
                  : "Passkey Verification Failed"}
            </strong>
          </div>
          <button
            type="button"
            className="btn-ghost btn-icon"
            aria-label="Dismiss passkey prompt"
            onClick={onDismiss}
          >
            <CloseIcon size={14} />
          </button>
        </div>

        <div className="codaf-stepup-body">
          <p className="codaf-muted">
            {state.status === "waiting"
              ? "Touch your hardware key or biometric authenticator to authorize:"
              : state.message || "This action was not completed:"}
          </p>
          <p className="codaf-stepup-action" data-testid="stepup-action-label">
            {state.actionLabel}
          </p>
        </div>

        {state.status !== "waiting" && (
          <div className="codaf-input-row">
            <button type="button" onClick={onDismiss}>
              Dismiss
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
