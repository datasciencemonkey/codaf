import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useApi } from "../api/context";
import type { ValidationFile } from "../api/validations";
import { clock, nameText } from "./words";

/** Go to this moment. A new object goes there again. */
export interface Cue {
  at: number;
  play: boolean;
}

export interface RulerMark {
  key: string;
  at: number;
  label: string;
  state: "seen" | "asked" | "now";
}

/** As wide as a mark takes a press. */
const MARK = 24;

export interface MarkGroup {
  /** In per cent of the ruler. */
  left: number;
  marks: RulerMark[];
}

/**
 * Marks that would lie on each other are one mark with their number (#532). `width` is the ruler's, in pixels; not known (0) is
 * wide enough.
 */
export function groupMarks(marks: readonly RulerMark[], total: number, width: number): MarkGroup[] {
  const groups: MarkGroup[] = [...marks].sort((a, b) => a.at - b.at).map((m) => ({ left: Math.min(100, (100 * m.at) / total), marks: [m] }));
  // The two nearest first, so that no group becomes longer than it has to be
  for (;;) {
    let at = -1;
    let least = width > 0 ? (100 * MARK) / width : 0;
    for (let i = 1; i < groups.length; i += 1) {
      const apart = groups[i].left - groups[i - 1].left;
      if (apart < least) [at, least] = [i, apart];
    }
    if (at < 0) break;
    const [a, b] = [groups[at - 1], groups[at]];
    const all = [...a.marks, ...b.marks];
    groups.splice(at - 1, 2, { left: (a.left * a.marks.length + b.left * b.marks.length) / all.length, marks: all });
  }
  return groups;
}

/** Where a press on several goes: the next one that is asked about, or the first. */
const nextOf = (marks: readonly RulerMark[]) => {
  const now = marks.findIndex((m) => m.state === "now");
  const asked = [...marks.slice(now + 1), ...marks.slice(0, now + 1)].find((m) => m.state === "asked");
  return asked ?? marks[Math.max(now, 0)];
};
const stateOf = (marks: readonly RulerMark[]) => (["now", "asked", "seen"] as const).find((s) => marks.some((m) => m.state === s))!;

/**
 * The partner's own demo, and under it a ruler of its length with a mark at every moment that
 * matters (#379). The marks are a second way to reach what the page lists in words, so they are
 * for the pointer only; the video's own controls and those lists serve the keyboard.
 */
export function DemoPlayer({
  id,
  file,
  cue = null,
  marks = [],
  onMark,
  onTime,
}: {
  id: string;
  file: ValidationFile;
  cue?: Cue | null;
  marks?: readonly RulerMark[];
  onMark?(key: string): void;
  onTime?(seconds: number): void;
}) {
  const { validations } = useApi();
  const video = useRef<HTMLVideoElement>(null);
  const [failed, setFailed] = useState(false);
  const [length, setLength] = useState(file.duration_s);
  const [now, setNow] = useState(0);
  const [playing, setPlaying] = useState(false);
  const line = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const ruled = !failed && (length ?? 0) > 0 && marks.length > 0;
  useLayoutEffect(() => {
    const el = line.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const seen = new ResizeObserver(measure);
    seen.observe(el);
    return () => seen.disconnect();
  }, [ruled]);

  const goTo = useCallback((to: Cue | null) => {
    const el = video.current;
    if (!el || !to || el.readyState < 1) return; // not loaded: `onLoadedMetadata` comes back here
    el.currentTime = to.at;
    if (!to.play) {
      el.pause();
      setPlaying(false);
    }
    if (to.play) void el.play()?.catch(() => {}); // the browser may want a press on the video first
  }, []);
  useEffect(() => goTo(cue), [cue, goTo]);

  if (failed) {
    return (
      <div className="fp-val-player" data-failed>
        <p className="fp-val-player-note" role="status">
          This clip cannot be played here yet. Your file is safe in your own volume.
          <button type="button" className="fp-text-btn" onClick={() => setFailed(false)}>
            Try again
          </button>
        </p>
      </div>
    );
  }
  const total = length ?? 0;
  // Shown as a still, the frame is what matters: the controls would cover it on a phone
  const still = cue !== null && !cue.play && !playing;
  return (
    <figure className="fp-val-player">
      <video
        ref={video}
        className="fp-val-video"
        src={validations.fileUrl(id, file.file_id)}
        controls={!still}
        data-still={still || undefined}
        onClick={still ? () => void video.current?.play()?.catch(() => {}) : undefined}
        onPlay={() => setPlaying(true)}
        playsInline
        preload="metadata"
        aria-label={`Your demo, ${nameText(file.name)}`}
        onLoadedMetadata={(e) => {
          if (Number.isFinite(e.currentTarget.duration)) setLength(e.currentTarget.duration);
          goTo(cue);
        }}
        onTimeUpdate={(e) => {
          setNow(e.currentTarget.currentTime);
          onTime?.(e.currentTarget.currentTime);
        }}
        onError={() => setFailed(true)}
      />
      {ruled && (
        <div className="fp-val-ruler" aria-hidden="true">
          <span className="fp-val-ruler-end">0:00</span>
          <div className="fp-val-ruler-line" ref={line}>
            <span className="fp-val-ruler-now" style={{ left: `${Math.min(100, (100 * now) / total)}%` }} />
            {groupMarks(marks, total, width).map(({ left, marks: here }) => (
              <button
                key={here[0].key}
                type="button"
                tabIndex={-1}
                className="fp-val-ruler-mark"
                data-state={stateOf(here)}
                data-n={here.length > 1 ? here.length : undefined}
                style={{ left: `${left}%` }}
                title={here.length > 1 ? `${here.length} moments, ${clock(here[0].at)} to ${clock(here[here.length - 1].at)}` : `${clock(here[0].at)} ${here[0].label}`}
                onClick={() => onMark?.(nextOf(here).key)}
              />
            ))}
          </div>
          <span className="fp-val-ruler-end">{clock(total)}</span>
        </div>
      )}
    </figure>
  );
}
