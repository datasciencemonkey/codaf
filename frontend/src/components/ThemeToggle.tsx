import type { ThemeMode } from "../home/theme";
import { MoonIcon, SunIcon } from "./Icons";

interface ThemeToggleProps {
  theme: ThemeMode;
  onToggle: () => void;
  /** The workstation rail uses the shared `btn-icon`; Home and Launch pass their own class. */
  className?: string;
}

/** The light/dark switch shared by the workstation rail and the Home/Launch top bar. */
export function ThemeToggle({ theme, onToggle, className = "btn-icon" }: ThemeToggleProps) {
  const label = `Switch to ${theme === "light" ? "dark" : "light"} theme`;
  return (
    <button
      type="button"
      className={className}
      aria-label={label}
      title={label}
      data-testid="theme-toggle"
      onClick={onToggle}
    >
      {theme === "light" ? <MoonIcon size={15} /> : <SunIcon size={15} />}
    </button>
  );
}
