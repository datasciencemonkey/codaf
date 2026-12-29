import { useEffect, useState } from "react";
import { usePage } from "./page";
import { goToStep } from "./StepCard";

/**
 * After a save in the full checklist: the package is far above it, and so is the button that shows what changed in it. Said
 * until the new one is on screen, and not again for a later save in another place: give each save its own key.
 */
export function OlderPackage() {
  const { older } = usePage();
  const [over, setOver] = useState(false);
  useEffect(() => (older ? () => setOver(true) : undefined), [older]);
  return older && !over && <span>Your package above changed. <button type="button" className="fp-text-btn" onClick={goToStep}>Go to it</button></span>;
}
