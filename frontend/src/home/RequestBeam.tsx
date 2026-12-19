import { MotionSlot } from "./MotionSlot";

/**
 * The request line (design spec §6.2): a field from the left margin into the detector centre,
 * joined by a hairline to the round Lava vertex button at the collision point. Home draws it on
 * the stage and again in the close section; submitting either goes to Launch.
 */

export const FIELD_NAME = "What do you want validated?";

export function VertexArrow() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.4"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M4 12h15M13 5.5 19.5 12 13 18.5" />
    </svg>
  );
}

export interface RequestBeamProps {
  text: string;
  onText: (text: string) => void;
  placeholder: string;
  /** Pressing the vertex or Enter in the field. Empty text is allowed on Home (§6.2). */
  onSubmit: () => void;
}

export function RequestBeam({ text, onText, placeholder, onSubmit }: RequestBeamProps) {
  return (
    <form
      className="pf-beam"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      {/* The joining hairline turns ink while the field has text (§9) */}
      <label className={text.trim() ? "pf-field has-text" : "pf-field"}>
        <input
          className="pf-field-input"
          aria-label={FIELD_NAME}
          placeholder={placeholder}
          value={text}
          onChange={(e) => onText(e.target.value)}
        />
      </label>
      <MotionSlot name="vertex" inputs={{ armed: text.trim().length > 0 }}>
        <button type="submit" className="pf-vertex" aria-label="Launch the agent">
          <VertexArrow />
        </button>
      </MotionSlot>
    </form>
  );
}
