import { useCallback, useEffect, useRef, useState } from "react";
import { AlertIcon, CheckIcon, CloseIcon, RefreshIcon } from "../components/Icons";
import "./skills.styles.css";

/**
 * Skills view (#187, PartyFact spec §10). The owner's UC skills schema, the bundled skills
 * publish, and add-skill approvals. Every write needs the secure-code sign-in: the server
 * refuses it otherwise, and signed out the whole view is read-only and says why.
 *
 * Everything an added skill carries (its name, description, SKILL.md, file names and source)
 * is untrusted: it renders as React text nodes only, never Markdown, HTML or links.
 */

export interface SkillsApi {
  get(path: string): Promise<Response>;
  send(method: string, path: string, body?: unknown): Promise<Response>;
}

interface Addition {
  addition_id: string;
  source_kind: "upload" | "git" | "uc";
  source_ref: string;
  skill_name: string;
  description: string;
  bundle_sha256: string;
  files: Array<{ path: string; size: number }>;
  status: "pending" | "publishing" | "published" | "rejected" | "failed" | "removed" | "superseded";
  failure_reason: string | null;
  published_name: string | null;
  created_at: string | null;
}

interface PublishedSkill {
  full_name: string;
  bundle_name: string | null;
  description: string | null;
  finalized: boolean;
}

interface SkillsPage {
  signed_in: boolean;
  read_only_reason: string | null;
  settings: { catalog: string; schema: string } | null;
  default_catalog: string | null;
  vendored: {
    status: "published" | "failed" | null;
    detail: string | null;
    running: boolean;
    progress: { done: number; total: number } | null;
  };
  published: PublishedSkill[] | null;
  published_error: string | null;
  additions: Addition[];
  limits: { max_upload_bytes: number; max_files: number };
}

type Source = "upload" | "git" | "uc";

const SOURCE_LABELS: Record<Source, string> = { upload: "Upload", git: "Git URL", uc: "UC name" };
const STATUS_PILLS: Record<Addition["status"], [string, string]> = {
  pending: ["Waiting for approval", "codaf-pill is-warn"],
  publishing: ["Publishing", "codaf-pill is-info"],
  published: ["Published", "codaf-pill is-ok"],
  rejected: ["Rejected", "codaf-pill"],
  failed: ["Publish failed", "codaf-pill is-err"],
  removed: ["Removed", "codaf-pill"],
  superseded: ["Replaced by a newer version", "codaf-pill"],
};

function kib(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KiB`;
}

async function errorText(resp: Response, fallback: string): Promise<string> {
  try {
    const body = await resp.json();
    const msg = body?.error?.message ?? body?.detail;
    return typeof msg === "string" && msg ? msg : fallback;
  } catch {
    return fallback;
  }
}

function toBase64(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(bin);
}

function AdditionCard({
  item,
  api,
  canWrite,
  onDecided,
}: {
  item: Addition;
  api: SkillsApi;
  canWrite: boolean;
  onDecided: (message: string, ok: boolean) => void;
}) {
  const [skillMd, setSkillMd] = useState<string | null>(null);
  const [textFiles, setTextFiles] = useState<Array<{ path: string; text: string }>>([]);
  const [busy, setBusy] = useState(false);
  const pending = item.status === "pending";

  useEffect(() => {
    if (!pending) return;
    let live = true;
    void (async () => {
      const resp = await api.get(`/api/skills/additions/${encodeURIComponent(item.addition_id)}`);
      const body = await resp.json().catch(() => null);
      if (live && resp.ok && body && typeof body.skill_md === "string") {
        setSkillMd(body.skill_md);
        const files = Array.isArray(body.text_files) ? body.text_files : [];
        setTextFiles(
          files.filter(
            (f: unknown): f is { path: string; text: string } =>
              typeof f === "object" && f !== null &&
              typeof (f as { path?: unknown }).path === "string" &&
              typeof (f as { text?: unknown }).text === "string",
          ),
        );
      }
    })();
    return () => {
      live = false;
    };
  }, [api, item.addition_id, pending]);

  const decide = async (action: "approve" | "reject" | "remove") => {
    setBusy(true);
    try {
      const path = `/api/skills/additions/${encodeURIComponent(item.addition_id)}/${action}`;
      const resp = await api.send(
        "POST",
        path,
        action === "approve" ? { expected_sha256: item.bundle_sha256 } : undefined,
      );
      if (resp.ok) {
        await resp.json().catch(() => null);
        const done = { approve: "Published", reject: "Rejected", remove: "Removed" }[action];
        onDecided(`${done} ${item.skill_name}`, true);
      } else {
        onDecided(await errorText(resp, "That did not work; reload and try again"), false);
      }
    } finally {
      setBusy(false);
    }
  };

  const [label, pillClass] = STATUS_PILLS[item.status] ?? STATUS_PILLS.rejected;
  const body = (
    <>
      <div className="codaf-item-row">
        <div className="codaf-item-title-group">
          <strong className="codaf-mono">{item.skill_name}</strong>
          <span className={pillClass}>{label}</span>
          <span className="codaf-pill">{SOURCE_LABELS[item.source_kind] ?? item.source_kind}</span>
        </div>
        {item.status === "published" && (
          <button
            type="button"
            className="btn-danger-ghost"
            disabled={!canWrite || busy}
            onClick={() => void decide("remove")}
            title="Delete it from Unity Catalog; later worker runs will not get it"
          >
            <CloseIcon size={13} />
            <span>Remove</span>
          </button>
        )}
        {pending && (
          <div className="codaf-input-row">
            <button
              type="button"
              className="btn-primary"
              disabled={!canWrite || busy}
              onClick={() => void decide("approve")}
            >
              <CheckIcon size={14} />
              <span>Approve &amp; publish</span>
            </button>
            <button
              type="button"
              className="btn-danger-ghost"
              disabled={!canWrite || busy}
              onClick={() => void decide("reject")}
            >
              <CloseIcon size={13} />
              <span>Reject</span>
            </button>
          </div>
        )}
      </div>
      <p className="codaf-skill-desc">{item.description}</p>
      <dl className="codaf-skill-facts">
        <dt>Source</dt>
        <dd className="codaf-mono">{item.source_ref}</dd>
        <dt>Bundle</dt>
        <dd className="codaf-mono" title={item.bundle_sha256}>
          sha256 {item.bundle_sha256.slice(0, 12)} · {item.files.length} file
          {item.files.length === 1 ? "" : "s"}
        </dd>
        {item.published_name && (
          <>
            <dt>Published as</dt>
            <dd className="codaf-mono">{item.published_name}</dd>
          </>
        )}
        {item.failure_reason && (
          <>
            <dt>Reason</dt>
            <dd>{item.failure_reason}</dd>
          </>
        )}
      </dl>
      {pending && (
        <>
          <ul className="codaf-skill-files">
            {item.files.map((f) => (
              <li key={f.path}>
                <span className="codaf-mono">{f.path}</span>
                <span className="codaf-muted">{kib(f.size)}</span>
              </li>
            ))}
          </ul>
          <pre className="codaf-skill-md" data-testid="skill-md-preview" tabIndex={0}>
            {skillMd ?? "Loading SKILL.md…"}
          </pre>
          {textFiles.map((f) => (
            <details key={f.path} className="codaf-skill-file">
              <summary className="codaf-mono">{f.path}</summary>
              <pre className="codaf-skill-md" data-testid={`skill-file-${f.path}`} tabIndex={0}>
                {f.text}
              </pre>
            </details>
          ))}
        </>
      )}
    </>
  );

  return pending ? (
    <article className="codaf-untrusted" data-testid={`skill-addition-${item.addition_id}`}>
      <div role="note" className="codaf-untrusted-head" data-testid="untrusted-agent-banner">
        <AlertIcon size={15} />
        <span>
          <strong>Untrusted Skill</strong> — review every file before publishing; shown as
          plain text only (no formatting or links)
        </span>
      </div>
      {body}
    </article>
  ) : (
    <article className="codaf-item" data-testid={`skill-addition-${item.addition_id}`}>
      {body}
    </article>
  );
}

export function SkillsView({ api }: { api: SkillsApi }) {
  const [data, setData] = useState<SkillsPage | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ text: string; ok: boolean } | null>(null);
  const [catalog, setCatalog] = useState("");
  const [source, setSource] = useState<Source>("upload");
  const [url, setUrl] = useState("");
  const [ucName, setUcName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const resp = await api.get("/api/skills");
      const body = await resp.json().catch(() => null);
      if (!resp.ok || !body || typeof body.signed_in !== "boolean") {
        setLoadError("Couldn't load skills");
        return;
      }
      setData(body as SkillsPage);
      setLoadError(null);
      setCatalog((c) => c || body.settings?.catalog || body.default_catalog || "");
    } catch {
      setLoadError("Couldn't reach PartyFact");
    }
  }, [api]);

  useEffect(() => {
    void load();
  }, [load]);

  const running = data?.vendored.running === true;
  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => void load(), 1500);
    return () => window.clearInterval(id);
  }, [running, load]);

  const canWrite = data?.signed_in === true;
  const say = (text: string, ok: boolean) => setNotice({ text, ok });

  const saveCatalog = async () => {
    setBusy(true);
    try {
      const resp = await api.send("PUT", "/api/skills/settings", { catalog: catalog.trim() });
      if (resp.ok) {
        await resp.json().catch(() => null);
        say("Catalog saved", true);
      } else {
        say(await errorText(resp, "Couldn't save the catalog"), false);
      }
      await load();
    } finally {
      setBusy(false);
    }
  };

  const publishBundled = async () => {
    setBusy(true);
    try {
      const resp = await api.send("POST", "/api/skills/publish-vendored");
      if (resp.ok) {
        await resp.json().catch(() => null);
        say("Publishing the bundled skills…", true);
      } else {
        say(await errorText(resp, "Couldn't start publishing"), false);
      }
      await load();
    } finally {
      setBusy(false);
    }
  };

  const addSkill = async (e: React.FormEvent) => {
    e.preventDefault();
    let body: Record<string, string>;
    if (source === "upload") {
      if (!file) return say("Choose a .zip or SKILL.md file", false);
      if (data && file.size > data.limits.max_upload_bytes) {
        return say(`Uploads may be at most ${kib(data.limits.max_upload_bytes)}`, false);
      }
      body = { source, filename: file.name, content_base64: toBase64(await file.arrayBuffer()) };
    } else if (source === "git") {
      body = { source, url: url.trim() };
    } else {
      body = { source, name: ucName.trim() };
    }
    setBusy(true);
    try {
      const resp = await api.send("POST", "/api/skills/additions", body);
      if (resp.ok) {
        await resp.json().catch(() => null);
        say("Skill validated: review it below, then approve to publish", true);
        setUrl("");
        setUcName("");
        setFile(null);
        if (fileRef.current) fileRef.current.value = "";
      } else {
        say(await errorText(resp, "That skill did not pass validation"), false);
      }
      await load();
    } finally {
      setBusy(false);
    }
  };

  if (!data) {
    return (
      <section className="codaf-section" aria-label="Skills">
        <div className="codaf-section-head">
          <h2>Skills</h2>
        </div>
        <div className="codaf-empty">
          <p>{loadError ?? "Loading skills…"}</p>
        </div>
      </section>
    );
  }

  const pending = data.additions.filter((a) => a.status === "pending");
  const decided = data.additions.filter((a) => a.status !== "pending");
  const where = data.settings ? `${data.settings.catalog}.${data.settings.schema}` : null;
  const vendored = data.vendored;

  return (
    <section className="codaf-section codaf-skills" aria-label="Skills">
      <div className="codaf-section-head">
        <div className="codaf-item-copy">
          <h2>Skills</h2>
          <p className="codaf-muted">
            The main agent reads these through the Unity Gateway Skills MCP; workers get them on
            their next run.
          </p>
        </div>
        <button type="button" onClick={() => void load()} title="Refresh skills">
          <RefreshIcon size={14} />
          <span>Refresh</span>
        </button>
      </div>

      {data.read_only_reason && (
        <div className="codaf-skills-readonly" role="status">
          <AlertIcon size={15} />
          <span>{data.read_only_reason}</span>
        </div>
      )}
      {notice && (
        <p className={notice.ok ? "codaf-skills-notice" : "codaf-skills-notice is-err"} role="status">
          {notice.text}
        </p>
      )}

      <div className="codaf-item">
        <div className="codaf-item-row">
          <div className="codaf-item-copy">
            <strong>Where skills live</strong>
            <p className="codaf-muted">
              {where ? (
                <>
                  Unity Catalog schema <span className="codaf-mono">{where}</span>
                </>
              ) : (
                "Choose a catalog. PartyFact creates your own schema in it."
              )}
            </p>
          </div>
        </div>
        {!data.settings && (
          <form
            className="codaf-input-row"
            onSubmit={(e) => {
              e.preventDefault();
              void saveCatalog();
            }}
          >
            <label className="codaf-skills-field">
              <span>Catalog</span>
              <input
                value={catalog}
                onChange={(e) => setCatalog(e.target.value)}
                placeholder="Workspace default catalog"
                disabled={!canWrite}
                spellCheck={false}
              />
            </label>
            <button type="submit" className="btn-primary" disabled={!canWrite || busy || !catalog.trim()}>
              Save catalog
            </button>
          </form>
        )}
      </div>

      <div className="codaf-item">
        <div className="codaf-item-row">
          <div className="codaf-item-copy">
            <strong>Bundled skills</strong>
            <p className="codaf-muted">
              {vendored.running
                ? `Publishing ${vendored.progress?.done ?? 0} of ${vendored.progress?.total || "…"}`
                : vendored.status === "published"
                  ? `Published (${vendored.detail ?? "done"})`
                  : vendored.status === "failed"
                    ? `Last publish failed: ${vendored.detail ?? "unknown error"}`
                    : "The Databricks and Partner AI Dev-Kit skills PartyFact ships, not yet in your schema."}
            </p>
          </div>
          <button
            type="button"
            className={vendored.status === "published" ? "" : "btn-primary"}
            disabled={!canWrite || busy || vendored.running || !data.settings}
            onClick={() => void publishBundled()}
          >
            Publish bundled skills
          </button>
        </div>
      </div>

      <form className="codaf-item codaf-form-grid" onSubmit={(e) => void addSkill(e)}>
        <div className="codaf-item-row">
          <strong>Add a skill</strong>
          <div className="codaf-segmented" role="group" aria-label="Skill source">
            {(Object.keys(SOURCE_LABELS) as Source[]).map((s) => (
              <button
                key={s}
                type="button"
                aria-pressed={source === s}
                onClick={() => setSource(s)}
                disabled={!canWrite}
              >
                {SOURCE_LABELS[s]}
              </button>
            ))}
          </div>
        </div>
        <div className="codaf-input-row">
          {source === "upload" && (
            <label className="codaf-skills-field">
              <span>Skill file (.zip with SKILL.md, or SKILL.md)</span>
              <input
                ref={fileRef}
                type="file"
                accept=".zip,.md"
                disabled={!canWrite}
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
            </label>
          )}
          {source === "git" && (
            <label className="codaf-skills-field">
              <span>GitHub URL</span>
              <input
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://github.com/owner/repo/tree/main/skills/my-skill"
                disabled={!canWrite}
                spellCheck={false}
              />
            </label>
          )}
          {source === "uc" && (
            <label className="codaf-skills-field">
              <span>Unity Catalog skill</span>
              <input
                value={ucName}
                onChange={(e) => setUcName(e.target.value)}
                placeholder="catalog.schema.skill"
                disabled={!canWrite}
                spellCheck={false}
              />
            </label>
          )}
          <button type="submit" className="btn-primary" disabled={!canWrite || busy}>
            Validate skill
          </button>
        </div>
        <p className="codaf-muted">
          PartyFact checks the files (SKILL.md, at most 1 MiB, no executables, links or hidden
          characters) and never runs them. You approve before anything is published.
        </p>
      </form>

      {pending.length > 0 && (
        <div className="codaf-skills-list" aria-label="Skills waiting for approval">
          <h3>Waiting for approval ({pending.length})</h3>
          {pending.map((a) => (
            <AdditionCard
              key={a.addition_id}
              item={a}
              api={api}
              canWrite={canWrite}
              onDecided={(text, ok) => {
                say(text, ok);
                void load();
              }}
            />
          ))}
        </div>
      )}

      <div className="codaf-skills-list" aria-label="Published skills">
        <h3>In your schema{data.published ? ` (${data.published.length})` : ""}</h3>
        {data.published_error && <p className="codaf-skills-notice is-err">{data.published_error}</p>}
        {data.published === null ? (
          <div className="codaf-empty">
            <p>{canWrite ? "Choose a catalog to see your skills." : "Sign in to list the skills in Unity Catalog."}</p>
          </div>
        ) : data.published.length === 0 ? (
          <div className="codaf-empty">
            <p>No skills published yet.</p>
          </div>
        ) : (
          <ul className="codaf-skills-published">
            {data.published.map((s) => (
              <li key={s.full_name} title={s.description ?? undefined}>
                <span className="codaf-mono">{s.full_name.split(".").slice(2).join(".")}</span>
                <span className="codaf-muted">{s.description ?? (s.finalized ? "" : "Not finalized")}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      {decided.length > 0 && (
        <div className="codaf-skills-list" aria-label="Added skills history">
          <h3>Added skills</h3>
          {decided.map((a) => (
            <AdditionCard key={a.addition_id} item={a} api={api} canWrite={canWrite} onDecided={say} />
          ))}
        </div>
      )}
    </section>
  );
}
