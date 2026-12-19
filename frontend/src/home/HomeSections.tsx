import { useEffect, useRef, useState, type ReactNode } from "react";
import { EventDisplaySvg } from "./eventDisplay/EventDisplaySvg";
import { ILLUSTRATIVE_EVENT, type EventModel, type Track } from "./eventDisplay/model";
import { watchMiddleRow } from "./motion";
import { MotionSlot } from "./MotionSlot";
import { PAGE_HASH } from "./routes";
import { TRACKS } from "./tracks";

/**
 * Home's sections below the stage (design spec §6.3). All copy is final in the spec. The judge
 * wording follows the owner decision of 2026-12-19: it blocks at 0.9 or above and flags 0.8 to
 * 0.9 without blocking.
 */

/** O-4 (§11): the product as specified, with the parts the running build lacks labelled. */
function NotInThisBuild() {
  return <span className="pf-pending">Not in this build yet</span>;
}

function SectionHead({ id, title, lede }: { id: string; title: string; lede: ReactNode }) {
  return (
    <div className="pf-section-head">
      <h2 className="pf-h2" id={`${id}-title`}>
        {title}
      </h2>
      <div>{lede}</div>
    </div>
  );
}

const STEPS: [string, string][] = [
  [
    "Sign in with secure code",
    "One button, once a day. Workers then run as you, with the reach you have on your laptop. No PAT, no OAuth app, no service principal.",
  ],
  [
    "Tell the agent",
    "Say what you want validated or built. The agent drafts a plan using the skills for your track.",
  ],
  [
    "You approve",
    "Nothing launches until you approve it. The agent can draft a run. It cannot approve one.",
  ],
  [
    "Agents run in a guarded Sandbox",
    "Claude Code or Codex works in a fresh Databricks Sandbox that is ready in about a second and deleted when the run ends.",
  ],
  [
    "Results come back",
    "The agent reports in chat with the pull request, the evidence pack and a link to the trace.",
  ],
];

function RunSection() {
  return (
    <section className="pf-section" id="run" aria-labelledby="run-title">
      <SectionHead
        id="run"
        title="How a run goes"
        lede={
          <p className="pf-lede">Five steps. You are in two of them: you ask, and you approve.</p>
        }
      />
      <ol className="pf-record">
        {STEPS.map(([heading, text], i) => (
          <li key={heading}>
            <MotionSlot name="run-record">
              <span className="pf-num pf-record-n">{String(i + 1).padStart(2, "0")}</span>
            </MotionSlot>
            <h3 className="pf-h3">{heading}</h3>
            <p>{text}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}

const LAYERS: { heading: string; text: string; example?: string }[] = [
  {
    heading: "No way back into PartyFact",
    text: "A Sandbox token gets a 401 from the app. Results travel one way, through the run folder.",
  },
  {
    heading: "Locked hooks on destructive actions",
    text: "pf-guard denies drops, truncates, unscoped deletes and deletes under /Workspace and /Volumes. Anything that touches PartyFact's own app, secrets or database is never approvable. The agent cannot edit the hooks: its sudo is removed before it starts.",
    example: "DROP SCHEMA main.sales · denied · synthetic example",
  },
  {
    heading: "A judge on what the agent reads",
    text: "Untrusted tool output goes to ai_decide. At 0.9 or above the content is blocked and flagged to you. From 0.8 to 0.9 it is flagged but not blocked. In testing a planted README scored 0.99 and a harmless file scored 0.",
    example: "README.md · injection 0.99 · blocked · synthetic example",
  },
  {
    heading: "Every call traced",
    text: "Model and tool calls land in the Unity Gateway trace table. The platform writes those records, so the agent cannot edit them.",
  },
  {
    heading: "Unity Catalog grants and Gateway policies",
    text: "The real boundary. A worker can do what you can do, and nothing more.",
  },
];

/** The guardrails figure: the same illustrative event, without the pressed quadrant. */
const WEDGE_EVENT: EventModel = { ...ILLUSTRATIVE_EVENT, track: null };

function LayersSection() {
  const listRef = useRef<HTMLOListElement | null>(null);
  // The ring of the row crossing the middle of the viewport (§6.3), or none
  const [ring, setRing] = useState<number | null>(null);
  useEffect(() => {
    const rows = [...(listRef.current?.children ?? [])];
    return watchMiddleRow(rows, (i) => setRing(i === null ? null : i + 1));
  }, []);

  return (
    <section className="pf-section" id="layers" aria-labelledby="layers-title">
      <SectionHead
        id="layers"
        title="Five layers between an agent and your workspace"
        lede={
          <p className="pf-lede">
            A worker has your permissions, the same as a script on your laptop. These layers sit
            around it, from the inside out.
          </p>
        }
      />
      <div className="pf-layers">
        {/* The right half of the stage's detector; the stage's readout already states it */}
        <div className="pf-wedge" aria-hidden="true" data-ring={ring ?? undefined}>
          <EventDisplaySvg model={WEDGE_EVENT} />
        </div>
        <div>
          <ol ref={listRef} className="pf-layer-list">
            {LAYERS.map((layer, i) => (
              <li className="pf-layer" key={layer.heading}>
                <span className="pf-num pf-layer-n">{i + 1}</span>
                <div>
                  <h3 className="pf-h3">{layer.heading}</h3>
                  <p>{layer.text}</p>
                  {layer.example && (
                    <p className="pf-layer-ev">
                      <i aria-hidden="true" />
                      {layer.example}
                    </p>
                  )}
                </div>
              </li>
            ))}
          </ol>
          <div className="pf-limits">
            <h3 className="pf-h3">What these layers do not catch</h3>
            <ul>
              <li>Hooks are defense-in-depth, not a security boundary.</li>
              <li>
                A command hook misses the same action done through a script. The judge and your
                Unity Catalog grants cover that case.
              </li>
              <li>The worker's token is readable by any process the agent runs.</li>
            </ul>
          </div>
        </div>
      </div>
    </section>
  );
}

function BackSection() {
  return (
    <section className="pf-section" id="back" aria-labelledby="back-title">
      <SectionHead
        id="back"
        title="What comes back"
        lede={
          <p className="pf-lede">
            Every finished run lands on the outer ring as things you can open, review and file.
          </p>
        }
      />
      <div className="pf-cols pf-cols-3">
        <div className="pf-col">
          <span className="pf-label">Result 1</span>
          <h3 className="pf-h3">A pull request</h3>
          <p>
            Published by the app after the bundle check. Workers never hold your git credentials.
          </p>
        </div>
        <div className="pf-col" data-part="evidence-pack">
          <span className="pf-label">Result 2</span>
          <NotInThisBuild />
          <h3 className="pf-h3">An evidence pack</h3>
          <p>Named to match Partner Engineering's PIRR file conventions.</p>
          <ul>
            <li>validate_pwaf JSON</li>
            <li>Build report</li>
            <li>User-Agent proof</li>
          </ul>
        </div>
        <div className="pf-col" data-part="trace">
          <span className="pf-label">Result 3</span>
          <NotInThisBuild />
          <h3 className="pf-h3">A trace</h3>
          <p>The run page links to the run's traces by session ID.</p>
        </div>
      </div>
    </section>
  );
}

/** O-2: no one-line descriptions until Partner Engineering writes them; name and code only. */
const PROGRAMME: Partial<Record<Track, string>> = { connected_isv: "PIRR", delta_sharing: "PWAF" };

function TracksSection({ onPick }: { onPick: (track: Track) => void }) {
  return (
    <section className="pf-section" id="tracks" aria-labelledby="tracks-title" data-part="tracks">
      <SectionHead
        id="tracks"
        title="Four validation tracks, preloaded"
        lede={
          <>
            <p className="pf-lede">
              Each track is a skill bundle plus an evidence-pack template. You can add skills at any
              time without a redeploy.
            </p>
            <NotInThisBuild />
          </>
        }
      />
      <div className="pf-cols pf-cols-4">
        {TRACKS.map((track, i) => (
          <div className="pf-col" key={track.id}>
            <span className="pf-label">Sector {i + 1}</span>
            <h3 className="pf-h3">
              <a
                className="pf-track-link"
                href={PAGE_HASH.launch}
                onClick={(e) => {
                  e.preventDefault();
                  onPick(track.id);
                }}
              >
                {track.label}
              </a>
            </h3>
            {PROGRAMME[track.id] && <p>{PROGRAMME[track.id]}</p>}
          </div>
        ))}
      </div>
    </section>
  );
}

const PREREQUISITES: [string, ReactNode, string][] = [
  ["1", <b key="b">Device code authorization</b>, " turned on in Workspace settings, Previews."],
  ["2", <b key="b">Databricks Sandboxes</b>, " (Beta) enabled, on AWS or Azure."],
  ["3", <b key="b">Unity Gateway</b>, " and system.ai models reachable by you."],
  ["4", <b key="b">A serverless PRO SQL warehouse</b>, " you can use."],
  ["5", <b key="b">A Lakebase database</b>, " bound as an app resource."],
  ["+", <b key="b">Optional:</b>, " the Unity Gateway trace table, for full tracing."],
];

/**
 * Each is shown as text alone: never a state the backend did not report (§6.3). Since #163
 * `/api/setup/status` has Sandboxes, judge and tracing fields, but none of them confirms one of
 * these items as Ready or Not found: Sandboxes is whether the API answered the secure-code
 * identity (a failure is not "not enabled"), the judge warehouse is configuration that is not
 * checked, and tracing is "unknown". Launch's readout shows them as reported.
 */
function BeforeSection() {
  return (
    <section className="pf-section" id="before" aria-labelledby="before-title">
      <SectionHead
        id="before"
        title="Before you start"
        lede={<p className="pf-lede">A workspace admin sets these up once.</p>}
      />
      <ol className="pf-pre">
        {PREREQUISITES.map(([n, name, rest]) => (
          <li key={n}>
            <span className="pf-num">{n}</span>
            <span>
              {name}
              {rest}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

export interface HomeSectionsProps {
  /** A track column heading opens Launch with that track pressed. */
  onPickTrack: (track: Track) => void;
  /** The close section's request line (the same field and vertex as the stage). */
  close: ReactNode;
}

export function HomeSections({ onPickTrack, close }: HomeSectionsProps) {
  return (
    <>
      <RunSection />
      <LayersSection />
      <BackSection />
      <TracksSection onPick={onPickTrack} />
      <BeforeSection />
      <section className="pf-section pf-close" aria-labelledby="close-title">
        <h2 className="pf-h2 pf-close-title" id="close-title">
          What do you want validated?
        </h2>
        {close}
      </section>
      <footer className="pf-footer">
        <span>PartyFact · a Databricks Labs project</span>
        <span>The run drawn on this page is illustrative. Its data is synthetic.</span>
      </footer>
    </>
  );
}
