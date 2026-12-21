import type { ArchivedRunsView } from "../types";
import type { FakeRun, World } from "./scenarios.fake";
import { ARCHIVABLE, chainOf, runView } from "./views.fake";

/**
 * Archive, restore and delete (#266), as `backend/codaf/api/run_archive.py` answers them: the
 * attempt chain (every run of the ticket) moves as one unit, only finished runs are archived,
 * only an archived chain is deleted, and the 409s carry the backend's own words. A delete the
 * backend would refuse for a reason the fake cannot see (a Sandbox not yet deleted, the worker
 * still writing) is a `world.failures` entry, as in the `archive` scenario.
 */

type Body = Record<string, unknown>;
interface Answer {
  status: number;
  body?: unknown;
}
type ArchiveRoute = [
  method: string,
  pattern: RegExp,
  handle: (m: RegExpMatchArray, body: Body, query: URLSearchParams) => Answer,
];

/** The fake's Archive page size (the backend's is 50), small enough to page in a scenario. */
export const ARCHIVE_PAGE = 10;

const ok = (body: unknown): Answer => ({ status: 200, body });
const refuse = (detail: string): Answer => ({ status: 409, body: { detail } });
const notFound: Answer = { status: 404, body: { detail: "Run not found" } };

/** `GET /api/floor/archive`: archived runs, newest bay first; the cursor is the last bay shown. */
export function archivedRunsView(world: World, q: URLSearchParams): ArchivedRunsView {
  const all = world.runs
    .filter((r) => r.archived_at)
    .map((r) => runView(world, r))
    .sort((a, b) => b.seq - a.seq);
  const cursor = q.get("cursor");
  const after = cursor === null ? all : all.filter((r) => r.seq < Number(cursor));
  const page = after.slice(0, ARCHIVE_PAGE);
  return {
    runs: page,
    total: all.length,
    cursor: after.length > ARCHIVE_PAGE ? String(page[page.length - 1].seq) : null,
  } satisfies ArchivedRunsView;
}

export function archiveRoutes(world: World, now: () => string): ArchiveRoute[] {
  const find = (id: string) => world.runs.find((r) => r.run_id === decodeURIComponent(id));
  const ids = (chain: FakeRun[]) => chain.map((r) => r.run_id);
  const deletions = () => (world.deletions ??= []);
  return [
    ["GET", /^\/api\/floor\/archive$/, (_m, _b, q) => ok(archivedRunsView(world, q))],
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/archive$/,
      (m) => {
        const run = find(m[1]);
        if (!run) return notFound;
        const chain = chainOf(world, run);
        const going = chain.filter((r) => !ARCHIVABLE.has(r.state));
        if (going.includes(run)) return refuse("Cancel the run first.");
        if (going.length) return refuse(`Attempt ${going[0].attempt} of this run is still going. Cancel it first.`);
        const at = now();
        for (const r of chain) r.archived_at ??= at;
        return ok({ run_ids: ids(chain), archived_at: run.archived_at });
      },
    ],
    [
      "POST",
      /^\/api\/runs\/([^/]+)\/restore$/,
      (m) => {
        const run = find(m[1]);
        if (!run) return notFound;
        const chain = chainOf(world, run);
        for (const r of chain) r.archived_at = null;
        return ok({ run_ids: ids(chain), archived_at: null });
      },
    ],
    [
      "DELETE",
      /^\/api\/runs\/([^/]+)$/,
      (m) => {
        const runId = decodeURIComponent(m[1]);
        const run = find(runId);
        if (!run) {
          // A repeat answers from the audit record, as the backend's run_deletions
          const done = deletions().find((d) => d.run_ids.includes(runId));
          return done ? ok(done) : notFound;
        }
        const chain = chainOf(world, run);
        const shown = chain.filter((r) => !r.archived_at);
        if (shown.includes(run)) return refuse("Archive the run first.");
        if (shown.length) {
          const going = !ARCHIVABLE.has(shown[0].state);
          return refuse(
            `Attempt ${shown[0].attempt} of this run ${going ? "is still going. Cancel it first." : "isn't archived. Archive it first."}`
          );
        }
        const gone = new Set(ids(chain));
        world.runs = world.runs.filter((r) => !gone.has(r.run_id));
        world.attention = world.attention.filter((i) => !i.run_id || !gone.has(i.run_id));
        const reply = { run_ids: ids(chain), deleted_at: now() };
        deletions().push(reply);
        return ok(reply);
      },
    ],
  ];
}
