import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { EventDisplay } from "./eventDisplay/EventDisplay";
import { ILLUSTRATIVE_EVENT, type Track } from "./eventDisplay/model";
import { goToLaunch } from "./handoff";
import { HomeReadout, applyIsolation, markKey, readoutRows, type IsolateKey } from "./HomeReadout";
import { HomeSections } from "./HomeSections";
import { launchFromHome, useCollision } from "./motion";
import { PageShell } from "./PageShell";
import { FIELD_NAME, RequestBeam } from "./RequestBeam";
import { TRACKS, trackInfo } from "./tracks";

/**
 * The Home page (design spec §6): one particle-detector event display. The owner's request is
 * the collision at the centre; the illustrative runs fly out through the five guardrail rings.
 * Below the stage, the sections say how a run goes, what the guardrails do and do not catch,
 * what comes back, the tracks and what to set up first.
 *
 * Submitting the request (the vertex button or Enter, on the stage or in the close) goes to
 * Launch with the text and the pressed track (`goToLaunch`, handoff.ts).
 */
export function Home() {
  const [text, setText] = useState("");
  const [track, setTrack] = useState<Track>("connected_isv");
  // The pointer wins while it is over a row or a run; leaving falls back to the focused row
  const [hovered, setHovered] = useState<IsolateKey | null>(null);
  const [focused, setFocused] = useState<IsolateKey | null>(null);
  const isolated = hovered ?? focused;
  const detectorRef = useRef<HTMLDivElement | null>(null);

  // Pressing a chip moves only the quadrant highlight; the illustrative runs stay as drawn
  const model = useMemo(() => ({ ...ILLUSTRATIVE_EVENT, track }), [track]);
  const rows = useMemo(() => readoutRows(model), [model]);
  const placeholder = trackInfo(track)?.placeholder ?? FIELD_NAME;
  // From the stage, Launch takes over the same detector, field, vertex and chips (§9)
  const launch = (fromStage: boolean) =>
    launchFromHome(() => goToLaunch({ text, track }), fromStage);

  useLayoutEffect(() => applyIsolation(detectorRef.current, isolated), [isolated, model]);
  // The collision: once per session, from the first paint (§9)
  useCollision(detectorRef);

  const beam = (fromStage: boolean) => (
    <RequestBeam
      text={text}
      onText={setText}
      placeholder={placeholder}
      onSubmit={() => launch(fromStage)}
    />
  );

  return (
    <PageShell page="home">
      <div className="pf-stage">
        <div className="pf-copy">
          <h1 className="pf-display">
            One request in.
            <br />
            Evidence out.
          </h1>
          <p className="pf-lede">
            PartyFact is the partner validation factory for Databricks. Tell one agent what you need
            validated. It runs coding agents in guarded Sandboxes inside your own workspace and
            comes back with a pull request, an evidence pack and a trace.
          </p>
        </div>

        <div className="pf-label pf-beam-cap">Your request</div>
        {beam(true)}
        <div className="pf-vertex-label" aria-hidden="true">
          Launch the agent
        </div>
        <div className="pf-under">
          <div className="pf-chips" role="group" aria-label="Validation track">
            {TRACKS.map((t) => (
              <button
                key={t.id}
                type="button"
                className="pf-chip"
                aria-pressed={t.id === track}
                onClick={() => setTrack(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        {/* A run under the pointer lights its readout row and isolates its marks */}
        <div
          ref={detectorRef}
          className="pf-stage-detector"
          onPointerOver={(e) => {
            const group = (e.target as Element).closest("[data-mark]");
            setHovered(group ? markKey(group) : null);
          }}
          onPointerLeave={() => setHovered(null)}
        >
          <EventDisplay model={model} />
        </div>

        <HomeReadout rows={rows} isolated={isolated} onHover={setHovered} onFocus={setFocused} />
      </div>

      <HomeSections onPickTrack={(picked) => goToLaunch({ text, track: picked })} close={beam(false)} />
    </PageShell>
  );
}
