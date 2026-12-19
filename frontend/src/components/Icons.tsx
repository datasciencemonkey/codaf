import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement> & { size?: number };

function IconBase({ size = 16, children, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.65}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...rest}
    >
      {children}
    </svg>
  );
}

export function InboxIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M2.5 9.5L4 3.5h8l1.5 6" />
      <path d="M2.5 9.5v3a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1v-3H10.5l-1 1.75h-3L5.5 9.5H2.5z" />
    </IconBase>
  );
}

export function SparkIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M8 2l1.4 3.8L13.2 7.2 9.4 8.6 8 12.4 6.6 8.6 2.8 7.2l3.8-1.4L8 2z" />
      <path d="M12.5 11.5l.6 1.4 1.4.6-1.4.6-.6 1.4-.6-1.4-1.4-.6 1.4-.6.6-1.4z" />
    </IconBase>
  );
}

/** An open book: the Skills view (#187). */
export function BookIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M8 4.25C6.6 3.2 4.6 2.75 2.25 3v9.25c2.35-.25 4.35.2 5.75 1.25" />
      <path d="M8 4.25c1.4-1.05 3.4-1.5 5.75-1.25v9.25c-2.35-.25-4.35.2-5.75 1.25" />
      <path d="M8 4.25v9.25" />
    </IconBase>
  );
}

export function LayersIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M8 2.25L2.25 5.5 8 8.75l5.75-3.25L8 2.25z" />
      <path d="M2.25 8.5L8 11.75l5.75-3.25" />
      <path d="M2.25 11.25L8 14.5l5.75-3.25" />
    </IconBase>
  );
}

export function TerminalIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <rect x="2" y="2.75" width="12" height="10.5" rx="1.75" />
      <path d="M4.75 6.25L7 8.25l-2.25 2" />
      <path d="M8.5 10.25h2.75" />
    </IconBase>
  );
}

export function SlidersIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M2.5 4.25h11M2.5 8h11M2.5 11.75h11" />
      <circle cx="5.5" cy="4.25" r="1.4" fill="var(--surface)" />
      <circle cx="10.5" cy="8" r="1.4" fill="var(--surface)" />
      <circle cx="6.5" cy="11.75" r="1.4" fill="var(--surface)" />
    </IconBase>
  );
}

export function ShieldIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M8 2.25l5 1.75v3.75c0 3-2.1 5.15-5 6-2.9-.85-5-3-5-6V4l5-1.75z" />
      <path d="M5.75 8.25l1.5 1.5 3-3.25" />
    </IconBase>
  );
}

export function SearchIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <circle cx="7.25" cy="7.25" r="4.5" />
      <path d="M10.75 10.75L13.75 13.75" />
    </IconBase>
  );
}

export function SunIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <circle cx="8" cy="8" r="2.75" />
      <path d="M8 1.75v1.5M8 12.75v1.5M1.75 8h1.5M12.75 8h1.5M3.6 3.6l1.05 1.05M11.35 11.35l1.05 1.05M12.4 3.6l-1.05 1.05M4.65 11.35L3.6 12.4" />
    </IconBase>
  );
}

export function MoonIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M12.75 9.8A5 5 0 0 1 6.2 3.25a5.25 5.25 0 1 0 6.55 6.55z" />
    </IconBase>
  );
}

export function RefreshIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M13.25 8a5.25 5.25 0 1 1-1.3-3.45" />
      <path d="M13.25 2.5v2.5h-2.5" />
    </IconBase>
  );
}

export function BellIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M4.25 6.75a3.75 3.75 0 0 1 7.5 0c0 2.9 1.1 4.1 1.75 4.75h-11c.65-.65 1.75-1.85 1.75-4.75z" />
      <path d="M6.6 13.6a1.6 1.6 0 0 0 2.8 0" />
    </IconBase>
  );
}

/** The Bell with a slash: desktop notifications are muted. */
export function BellOffIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M4.25 6.75a3.75 3.75 0 0 1 7.5 0c0 2.9 1.1 4.1 1.75 4.75h-11c.65-.65 1.75-1.85 1.75-4.75z" />
      <path d="M6.6 13.6a1.6 1.6 0 0 0 2.8 0" />
      <path d="M2.25 1.75l11.5 12.5" />
    </IconBase>
  );
}

export function AlertIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M8 2.25L14 13H2L8 2.25z" />
      <path d="M8 6.25v3.25" />
      <circle cx="8" cy="11.25" r="0.5" fill="currentColor" />
    </IconBase>
  );
}

export function CheckIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M3.25 8.5L6.5 11.75 12.75 4.75" />
    </IconBase>
  );
}

export function CloseIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M4 4l8 8M12 4l-8 8" />
    </IconBase>
  );
}

export function CopyIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <rect x="5.5" y="5.5" width="8" height="8" rx="1.25" />
      <path d="M10.5 5.5V3.75a1.25 1.25 0 0 0-1.25-1.25h-5.5A1.25 1.25 0 0 0 2.5 3.75v5.5a1.25 1.25 0 0 0 1.25 1.25H5.5" />
    </IconBase>
  );
}

export function PauseIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <rect x="4" y="3" width="2.75" height="10" rx="0.75" />
      <rect x="9.25" y="3" width="2.75" height="10" rx="0.75" />
    </IconBase>
  );
}

export function PlayIcon(props: IconProps) {
  return (
    <IconBase {...props}>
      <path d="M4.5 3.25L12.5 8l-8 4.75V3.25z" />
    </IconBase>
  );
}

export function ChevronIcon({
  direction = "down",
  ...props
}: IconProps & { direction?: "up" | "down" }) {
  return (
    <IconBase {...props}>
      <path d={direction === "up" ? "M3.75 10L8 5.75 12.25 10" : "M3.75 6L8 10.25 12.25 6"} />
    </IconBase>
  );
}
