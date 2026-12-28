import { useCallback, useEffect, useRef, useState } from "react";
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
      {total > 0 && marks.length > 0 && (
        <div className="fp-val-ruler" aria-hidden="true">
          <span className="fp-val-ruler-end">0:00</span>
          <div className="fp-val-ruler-line">
            <span className="fp-val-ruler-now" style={{ left: `${Math.min(100, (100 * now) / total)}%` }} />
            {marks.map((m) => (
              <button
                key={m.key}
                type="button"
                tabIndex={-1}
                className="fp-val-ruler-mark"
                data-state={m.state}
                style={{ left: `${Math.min(100, (100 * m.at) / total)}%` }}
                title={`${clock(m.at)} ${m.label}`}
                onClick={() => onMark?.(m.key)}
              />
            ))}
          </div>
          <span className="fp-val-ruler-end">{clock(total)}</span>
        </div>
      )}
    </figure>
  );
}
