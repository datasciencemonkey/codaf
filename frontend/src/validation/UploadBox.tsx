import { useEffect, useRef, useState, type DragEvent } from "react";
import { Go, Outcome } from "./parts";
import { usePage } from "./page";
import { SetupVolumes } from "./SetupVolumes";
import { clipTime, EXPORT, UPLOADS, uploadProblem, type UploadKind } from "./uploads";
import { useUnsaved } from "./unsaved";
import { useDoing } from "./useValidation";
import { megabytes, nameText } from "./words";

/**
 * One upload (#379): the limits first, checked before a byte leaves; then how far it is, with a way
 * to stop it; then the server's own words if it was refused. Before an install's first upload the
 * two volumes have to exist, so that comes first, once.
 */
export function UploadBox({ kind, primary }: { kind: UploadKind; primary: boolean }) {
  const { view, write, settings, settingsError, readSettings } = usePage();
  const { busy, error, run, clear } = useDoing();
  // An upload under way is not saved either, and this box has its progress and what comes of it
  const { touch, clear: done } = useUnsaved();
  const [problem, setProblem] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [part, setPart] = useState(0);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const stop = useRef<AbortController | null>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const { types, max, choose, endings } = UPLOADS[kind];
  // The button that opened the picker is gone while it uploads
  useEffect(() => {
    if (busy && document.activeElement === document.body) cancel.current?.focus();
  }, [busy]);

  if (!settings) {
    // Without it nobody knows where a file would go, so there is no button to press yet
    if (!settingsError) return <p className="fp-val-note" role="status">Looking up where your files go…</p>;
    return (
      <div className="fp-val-upload">
        <p className="fp-val-error" role="alert">{settingsError.message}</p>
        <p className="fp-val-note">Until we know where your files go, nothing can be uploaded.</p>
        <button type="button" className="fp-val-quiet fp-val-start" onClick={readSettings}>Try again</button>
      </div>
    );
  }
  if (!settings.ready) return <SetupVolumes primary={primary} />;
  const time = clipTime(view);
  // The server would refuse any clip now, so there is nothing to choose. An upload under way ends first
  if (kind === "demo" && time?.full && !busy) return <p className="fp-val-note">{time.text}</p>;

  const take = (file: File | undefined) => {
    if (!file || busy) return;
    clear();
    const wrong = uploadProblem(kind, file);
    setProblem(wrong);
    if (wrong) return;
    setName(nameText(file.name));
    setPart(0);
    const controller = new AbortController();
    stop.current = controller;
    touch();
    void run(() => write((api, id) => api.upload(id, kind, file, { onProgress: setPart, signal: controller.signal }))).then(done);
  };
  const drag = (on: boolean) => (e: DragEvent) => {
    e.preventDefault();
    setOver(on);
  };
  const percent = Math.round(part * 100);

  return (
    <div className="fp-val-upload">
      <div
        className="fp-val-drop"
        data-over={over || undefined}
        onDragOver={drag(true)}
        onDragLeave={drag(false)}
        onDrop={(e) => {
          drag(false)(e);
          take(e.dataTransfer.files[0]);
        }}
      >
        {busy ? (
          <>
            <p className="fp-val-drop-name">{part < 1 ? `Uploading ${name}` : `Saving ${name}`}</p>
            <div className="fp-val-meter" role="progressbar" aria-label={`Uploading ${name}`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
              <span className="fp-val-meter-fill" style={{ transform: `scaleX(${part})` }} />
            </div>
            <div className="fp-val-row">
              <span className="fp-data">{percent}%</span>
              <button ref={cancel} type="button" className="fp-text-btn" onClick={() => stop.current?.abort()}>
                Stop the upload
              </button>
            </div>
          </>
        ) : (
          <>
            <Go type="button" primary={primary} onClick={() => input.current?.click()}>
              {choose}
            </Go>
            <p className="fp-val-note">
              <span className="fp-val-drop-hint">Or drop it here: </span>
              {types}, up to {megabytes(max)}{kind === "demo" && " each"}.
            </p>
            {kind === "demo" && time && <p className="fp-val-note">{time.text} Short clips work best, one for each topic.</p>}
            {kind === "demo" && <p className="fp-val-note">{EXPORT}</p>}
            {kind === "other" && time && <p className="fp-val-note">A clip added here counts too. {time.text}</p>}
          </>
        )}
        <input
          ref={input}
          type="file"
          hidden // the button above opens it
          aria-label={choose}
          accept={endings.map((e) => `.${e}`).join(",")}
          onChange={(e) => {
            take(e.currentTarget.files?.[0]);
            e.currentTarget.value = ""; // the same file can be chosen again
          }}
        />
      </div>
      {problem && (
        <p className="fp-val-error" role="alert">
          {problem}
        </p>
      )}
      <Outcome error={error} />
    </div>
  );
}
