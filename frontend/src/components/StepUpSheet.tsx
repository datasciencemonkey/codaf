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

export function StepUpSheet({ state, onDismiss }: Props) {
  if (!state) return null;

  return (
    <div
      className="codaf-palette-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Passkey Verification"
      data-testid="stepup-sheet"
    >
      <div className="codaf-stepup-card">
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

        <p className="codaf-muted">
          {state.status === "waiting"
            ? `Touch your hardware key or biometric authenticator to authorize: ${state.actionLabel}`
            : state.message || `Action "${state.actionLabel}" was not completed.`}
        </p>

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
