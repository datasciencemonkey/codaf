import type { AgentView } from "../api/types";

/**
 * The Agent sheet, S0 (spec §2.7), from `AgentView`: what the agent has, and the one Work
 * switch. Skills grouped by source, turning built-ins on, add-a-skill and "What I've learned"
 * arrive in S5; until then the workstation's Skills view manages them.
 */
const STATUS_WORD = { in_use: "In use", off: "Off", failed: "Couldn't load" } as const;

export function AgentSheet({ view, onTogglePause }: { view: AgentView | null; onTogglePause(): void }) {
  if (!view) return <p className="fp-muted">Loading the agent…</p>;
  const { builtin, worker } = view;
  const builtinLine =
    builtin.state === "on"
      ? `Built-in skills are on (${builtin.count}).`
      : builtin.state === "turning_on"
        ? "Turning on built-in skills…"
        : "Built-in skills are off.";
  const workLine = worker.paused
    ? "New runs are paused. Runs already going keep going."
    : worker.online === false
      ? "Runs aren't being picked up right now."
      : "Runs are being picked up.";

  return (
    <div className="fp-sheet-sections">
      <section className="fp-sheet-section" aria-labelledby="floor-agent-skills">
        <h3 className="fp-sheet-head" id="floor-agent-skills">
          <span className="fp-label">Skills</span>
          <span className="fp-count">{view.skills.length}</span>
        </h3>
        <p className="fp-muted">Skills the agent can use. New skills apply from the next run.</p>
        <p className="fp-sheet-line">{builtinLine}</p>
        {builtin.state === "off" && builtin.blocked_reason && <p className="fp-muted">{builtin.blocked_reason}</p>}
        {view.skills.length > 0 && (
          <ul className="fp-skill-list">
            {view.skills.slice(0, 6).map((s) => (
              <li key={s.skill_id} className="fp-skill">
                <span className="fp-data">{s.name}</span>
                <span className="fp-muted">
                  {s.status === "in_use"
                    ? s.description
                    : `${STATUS_WORD[s.status]}${s.status_reason ? `: ${s.status_reason}` : ""}`}
                </span>
              </li>
            ))}
          </ul>
        )}
        <a className="fp-link" href="#skills">
          Manage skills in the workstation
        </a>
      </section>

      <section className="fp-sheet-section" aria-labelledby="floor-agent-work">
        <h3 className="fp-sheet-head" id="floor-agent-work">
          <span className="fp-label">Work</span>
        </h3>
        <div className="fp-switch-row">
          <span id="floor-agent-pause">Pause new runs</span>
          <button
            type="button"
            role="switch"
            aria-checked={worker.paused}
            aria-labelledby="floor-agent-pause"
            className="fp-switch"
            onClick={onTogglePause}
          >
            <span className="fp-switch-knob" aria-hidden="true" />
          </button>
        </div>
        <p className="fp-muted" role="status">
          {workLine}
        </p>
      </section>
    </div>
  );
}
