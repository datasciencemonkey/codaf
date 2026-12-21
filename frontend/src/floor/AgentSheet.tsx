import type { SkillsApi } from "../api/skills";
import type { RunsState } from "../state/useRuns";
import { useSkills } from "../state/useSkills";

/**
 * The Agent sheet, S0 (spec §2.7): what the agent has, and the one Work switch. The full skill
 * list by source, add-a-skill and "What I've learned" arrive in S5; until then the workstation's
 * Skills view manages them.
 */
export function AgentSheet({
  skillsApi,
  worker,
  onTogglePause,
}: {
  skillsApi: SkillsApi;
  worker: RunsState["worker"];
  onTogglePause(): void;
}) {
  const { page, loadError } = useSkills(skillsApi);
  const published = page?.published ?? [];
  const builtIn = page?.vendored.status === "published";
  const { paused, online } = worker;
  const workLine = paused
    ? "New runs are paused. Runs already going keep going."
    : online === false
      ? "Runs aren't being picked up right now."
      : "Runs are being picked up.";

  return (
    <div className="fp-sheet-sections">
      <section className="fp-sheet-section" aria-labelledby="floor-agent-skills">
        <h3 className="fp-sheet-head" id="floor-agent-skills">
          <span className="fp-label">Skills</span>
          <span className="fp-count">{page ? published.length : ""}</span>
        </h3>
        <p className="fp-muted">Skills the agent can use. New skills apply from the next run.</p>
        {loadError ? (
          <p className="fp-muted">{loadError}</p>
        ) : !page ? (
          <p className="fp-muted">Loading skills…</p>
        ) : (
          <>
            <p className="fp-sheet-line">{builtIn ? "Built-in skills are on." : "Built-in skills are off."}</p>
            {published.length > 0 && (
              <ul className="fp-skill-list">
                {published.slice(0, 6).map((s) => (
                  <li key={s.full_name} className="fp-skill">
                    <span className="fp-data">{s.bundle_name ?? s.full_name.split(".").pop()}</span>
                    <span className="fp-muted">{s.description ?? ""}</span>
                  </li>
                ))}
              </ul>
            )}
          </>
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
          <span>Pause new runs</span>
          <button
            type="button"
            role="switch"
            aria-checked={paused}
            className="fp-switch"
            onClick={onTogglePause}
          >
            <span className="fp-switch-knob" aria-hidden="true" />
            <span className="fp-visually-hidden">Pause new runs</span>
          </button>
        </div>
        <p className="fp-muted" role="status">
          {workLine}
        </p>
      </section>
    </div>
  );
}
