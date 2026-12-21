import { useState, type ReactNode } from "react";
import catalog from "../../../shared/a2ui-catalog.json";
import { AlertIcon, CheckIcon, CopyIcon } from "../components/Icons";

export interface A2UIComponentNode {
  id: string;
  component: string;
  props?: Record<string, unknown>;
  children?: A2UIComponentNode[];
}

export interface A2UIEnvelope {
  envelope_seq: number;
  surface_id: string;
  conversation_id?: string | null;
  message: {
    version: "1.0";
    updateDataModel?: Record<string, unknown>;
    updateComponents?: {
      surfaceId: string;
      components: A2UIComponentNode[];
    };
  };
}

/** Resolve RFC 6901 JSON Pointer (`{"@path": "/table/rows"}`) against updateDataModel. */
function resolvePointer(model: Record<string, unknown>, pointer: string): unknown {
  if (!pointer.startsWith("/")) return undefined;
  const segments = pointer
    .slice(1)
    .split("/")
    .map((s) => s.replace(/~1/g, "/").replace(/~0/g, "~"));
  let cur: unknown = model;
  for (const seg of segments) {
    if (cur !== null && typeof cur === "object" && seg in (cur as Record<string, unknown>)) {
      cur = (cur as Record<string, unknown>)[seg];
    } else {
      return undefined;
    }
  }
  return cur;
}

function resolveProp(val: unknown, model: Record<string, unknown>): unknown {
  if (val !== null && typeof val === "object" && "@path" in (val as Record<string, unknown>)) {
    const ptr = String((val as Record<string, unknown>)["@path"] ?? "");
    return resolvePointer(model, ptr);
  }
  return val;
}

export const ALLOWED_CATALOG_COMPONENTS = new Set<string>(catalog.components);
export const ALLOWED_CATALOG_ACTIONS = new Set<string>(catalog.allowedActions);

/** Host-allowlisted openUrl (GitHub + configured workspaceHost only; rejects mailto/tel/js). */
export function isAllowedOpenUrl(rawUrl: string, workspaceHost: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "https:") return false;
    const host = parsed.hostname.toLowerCase();
    return host === "github.com" || host === workspaceHost.trim().toLowerCase();
  } catch {
    return false;
  }
}

/** Safe HTTPS link check for Markdown attribution links (rejects javascript:, data:, mailto:). */
export function isSafeHttpsLink(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "https:";
  } catch {
    return false;
  }
}

/** Split a GFM pipe-table row respecting escaped `\|` characters (D1). */
function splitGfmTableRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|") && !trimmed.endsWith("\\|")) trimmed = trimmed.slice(0, -1);
  const cells: string[] = [];
  let cur = "";
  for (let idx = 0; idx < trimmed.length; idx++) {
    const ch = trimmed[idx];
    if (ch === "\\" && idx + 1 < trimmed.length && trimmed[idx + 1] === "|") {
      cur += "|";
      idx++;
    } else if (ch === "|") {
      cells.push(cur.trim());
      cur = "";
    } else {
      cur += ch;
    }
  }
  cells.push(cur.trim());
  return cells;
}

/**
 * Single-token cells (ids, regions, numbers, durations) must not wrap: when a table is wider
 * than its card every column shrinks to its min-content width, and "ap-southeast-2" broke
 * into three lines at its hyphens. Prose cells still wrap; the wrapper scrolls sideways.
 */
export function tableCellClass(text: string): string | undefined {
  const trimmed = text.trim();
  return trimmed.length > 0 && trimmed.length <= 40 && !/\s/.test(trimmed)
    ? "codaf-cell-token"
    : undefined;
}

function isGfmSeparatorLine(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes("|") || !trimmed.includes("-")) return false;
  const cells = splitGfmTableRow(trimmed);
  return cells.length > 0 && cells.every((c) => /^:?-{3,}:?$/.test(c));
}

/** Render inline markdown tokens safely with recursive nesting inside bold/italic (D2). */
function renderInlineMarkdown(text: string, workspaceHost: string, depth = 0): ReactNode[] {
  const unescaped = text.replace(/\\\|/g, "|");
  const tokens: ReactNode[] = [];
  const pattern =
    /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[([^\]]+)\]\(([^)]+)\)|(https:\/\/[^\s<>()]+))/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let keyIdx = 0;

  while ((match = pattern.exec(unescaped)) !== null) {
    if (match.index > lastIndex) {
      tokens.push(unescaped.slice(lastIndex, match.index));
    }
    const full = match[0];
    if (full.startsWith("`") && full.endsWith("`")) {
      tokens.push(<code key={keyIdx++}>{full.slice(1, -1)}</code>);
    } else if (full.startsWith("**") && full.endsWith("**")) {
      const inner = full.slice(2, -2);
      tokens.push(
        <strong key={keyIdx++}>
          {depth < 3 ? renderInlineMarkdown(inner, workspaceHost, depth + 1) : inner}
        </strong>
      );
    } else if (full.startsWith("*") && full.endsWith("*")) {
      const inner = full.slice(1, -1);
      tokens.push(
        <em key={keyIdx++}>
          {depth < 3 ? renderInlineMarkdown(inner, workspaceHost, depth + 1) : inner}
        </em>
      );
    } else if (match[2] !== undefined && match[3] !== undefined) {
      const label = match[2];
      const href = match[3].trim();
      if (isSafeHttpsLink(href)) {
        tokens.push(
          <a
            key={keyIdx++}
            className="codaf-md-link"
            href={href}
            target="_blank"
            rel="noopener noreferrer"
          >
            {label} ↗
          </a>
        );
      } else {
        tokens.push(<span key={keyIdx++}>{label}</span>);
      }
    } else if (match[4] !== undefined) {
      const rawHref = match[4].replace(/[.,;:!?]+$/, "");
      const trailing = match[4].slice(rawHref.length);
      if (isSafeHttpsLink(rawHref)) {
        tokens.push(
          <a
            key={keyIdx++}
            className="codaf-md-link"
            href={rawHref}
            target="_blank"
            rel="noopener noreferrer"
          >
            {rawHref}
          </a>
        );
        if (trailing) tokens.push(trailing);
      } else {
        tokens.push(match[4]);
      }
    }
    lastIndex = match.index + full.length;
  }

  if (lastIndex < unescaped.length) {
    tokens.push(unescaped.slice(lastIndex));
  }
  return tokens;
}

/** Custom safe Markdown renderer: zero raw HTML, zero remote <img> tags, GFM tables + nesting. */
function SafeMarkdown({ text, workspaceHost }: { text: string; workspaceHost: string }) {
  const sanitized = text.replace(/!\[[^\]]*\]\([^)]*\)/g, "[image blocked]");
  const lines = sanitized.split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    if (line.trimStart().startsWith("```")) {
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trimStart().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      i++; // closing fence
      blocks.push(
        <pre key={`code-${i}`} className="codaf-a2ui-code">
          <code>{codeLines.join("\n")}</code>
        </pre>
      );
      continue;
    }

    // GFM pipe table (D1)
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      isGfmSeparatorLine(lines[i + 1])
    ) {
      const headers = splitGfmTableRow(line);
      i += 2;
      const bodyRows: string[][] = [];
      while (
        i < lines.length &&
        lines[i].trim() !== "" &&
        lines[i].includes("|") &&
        !lines[i].trimStart().startsWith("```")
      ) {
        bodyRows.push(splitGfmTableRow(lines[i]));
        i++;
      }
      blocks.push(
        <div key={`tbl-${i}`} className="codaf-table-wrap">
          <table className="codaf-table">
            <thead>
              <tr>
                {headers.map((h, hIdx) => (
                  <th key={hIdx}>{renderInlineMarkdown(h, workspaceHost)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {bodyRows.map((row, rIdx) => (
                <tr key={rIdx}>
                  {headers.map((_, cIdx) => (
                    <td key={cIdx} className={tableCellClass(row[cIdx] ?? "")}>
                      {renderInlineMarkdown(row[cIdx] ?? "", workspaceHost)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    // Bullet list
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ""));
        i++;
      }
      blocks.push(
        <ul key={`ul-${i}`} className="codaf-md-list">
          {items.map((item, idx) => (
            <li key={idx}>{renderInlineMarkdown(item, workspaceHost)}</li>
          ))}
        </ul>
      );
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ""));
        i++;
      }
      blocks.push(
        <ol key={`ol-${i}`} className="codaf-md-list">
          {items.map((item, idx) => (
            <li key={idx}>{renderInlineMarkdown(item, workspaceHost)}</li>
          ))}
        </ol>
      );
      continue;
    }

    if (line.startsWith("### ")) {
      blocks.push(<h4 key={`h4-${i}`}>{renderInlineMarkdown(line.slice(4), workspaceHost)}</h4>);
    } else if (line.startsWith("## ")) {
      blocks.push(<h3 key={`h3-${i}`}>{renderInlineMarkdown(line.slice(3), workspaceHost)}</h3>);
    } else if (line.startsWith("# ")) {
      blocks.push(<h3 key={`h2-${i}`}>{renderInlineMarkdown(line.slice(2), workspaceHost)}</h3>);
    } else if (line.trim() !== "") {
      blocks.push(<p key={`p-${i}`}>{renderInlineMarkdown(line, workspaceHost)}</p>);
    }
    i++;
  }

  return (
    <div className="codaf-markdown" data-testid="safe-markdown">
      {blocks}
    </div>
  );
}

/** How wide the agent panel should be to show a surface (Floorplan spec §2.5). */
export type PreferredWidth = "dock" | "wide";

/**
 * Mono characters a code line may hold before it overflows the 400 px dock: about 310 px of
 * code box (the dock less its padding, the reply's gutter and the box's own padding) at the
 * code blocks' 12.5 px DM Mono (0.6 em, 7.5 px a character).
 */
export const DOCK_CODE_COLUMNS = 40;

/** Whether any line of `text` is longer than `limit`: a loop, never a spread, so huge text is safe. */
function hasLineLongerThan(text: string, limit: number): boolean {
  let start = 0;
  while (start <= text.length) {
    const end = text.indexOf("\n", start);
    const stop = end === -1 ? text.length : end;
    if (stop - start > limit) return true;
    if (end === -1) return false;
    start = end + 1;
  }
  return false;
}

/** A Markdown text that holds a pipe table with more than three columns, or a wide fence. */
function markdownIsWide(text: string): boolean {
  const lines = text.split("\n");
  let fence: string[] | null = null;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (line.trimStart().startsWith("```")) {
      if (fence && fence.some((l) => l.length > DOCK_CODE_COLUMNS)) return true;
      fence = fence ? null : [];
      continue;
    }
    if (fence) fence.push(line);
    else if (line.includes("|") && i + 1 < lines.length && isGfmSeparatorLine(lines[i + 1])) {
      if (splitGfmTableRow(line).length > 3) return true;
    }
  }
  return fence !== null && fence.some((l) => l.length > DOCK_CODE_COLUMNS);
}

/**
 * The width a surface asks for: "wide" when it holds a table of more than three columns, a
 * diff, or code wider than the dock; otherwise "dock". The agent panel stretches on it.
 */
export function preferredWidth(envelope: A2UIEnvelope): PreferredWidth {
  const dataModel = envelope.message.updateDataModel ?? {};
  const wide = (node: A2UIComponentNode, depth: number): boolean => {
    if (depth > catalog.maxDepth) return false;
    // Measure what renders: `{"@path": …}` props resolve against the data model, as below
    const prop = (key: string) => resolveProp(node.props?.[key], dataModel);
    switch (node.component) {
      case "DiffPreview":
        return true;
      case "Table": {
        const columns = prop("columns");
        const rows = prop("rows");
        if (Array.isArray(columns) && columns.length > 3) return true;
        return Array.isArray(rows) && rows.some((r) => Array.isArray(r) && r.length > 3);
      }
      case "CodeBlock": {
        const code = prop("code");
        return typeof code === "string" && hasLineLongerThan(code, DOCK_CODE_COLUMNS);
      }
      case "Markdown": {
        const text = prop("text");
        return typeof text === "string" && markdownIsWide(text);
      }
      default:
        return (node.children ?? []).some((c) => wide(c, depth + 1));
    }
  };
  const components = envelope.message.updateComponents?.components ?? [];
  return components.some((c) => wide(c, 1)) ? "wide" : "dock";
}

function CopyableCodeBlock({ code, language }: { code: string; language?: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(code);
        setCopied(true);
        setTimeout(() => setCopied(false), 1800);
      }
    } catch {
      // Clipboard API unavailable in restricted contexts
    }
  };

  return (
    <div className="codaf-codeblock" data-testid="a2ui-codeblock">
      <div className="codaf-codeblock-bar">
        <span>{language || "code"}</span>
        <button type="button" className="btn-ghost btn-xs" onClick={() => void handleCopy()}>
          {copied ? <CheckIcon size={13} /> : <CopyIcon size={13} />}
          <span>{copied ? "Copied" : "Copy"}</span>
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

interface Props {
  envelope: A2UIEnvelope;
  workspaceHost: string;
  onAction?: (action: string, payload: Record<string, unknown>) => void;
  /**
   * A control asked for an action the catalog does not allow: a privileged one, or one retired
   * since the card was made (#269). It is never sent; the host says it isn't available.
   */
  onUnavailable?: (action: string) => void;
}

export function A2UISurface({ envelope, workspaceHost, onAction, onUnavailable }: Props) {
  const components = envelope.message.updateComponents?.components ?? [];
  const dataModel = envelope.message.updateDataModel ?? {};
  const [formValues, setFormValues] = useState<Record<string, string | boolean>>({});

  const setField = (name: string, val: string | boolean) => {
    setFormValues((prev) => ({ ...prev, [name]: val }));
  };

  const renderNode = (node: A2UIComponentNode, depth: number): ReactNode => {
    if (depth > catalog.maxDepth || !ALLOWED_CATALOG_COMPONENTS.has(node.component)) {
      return (
        <div key={node.id} className="codaf-a2ui-blocked" data-testid="a2ui-blocked">
          Unsupported or disallowed component: {node.component}
        </div>
      );
    }

    const rawProps = node.props ?? {};
    const props: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(rawProps)) {
      props[k] = resolveProp(v, dataModel);
    }
    const children = (node.children ?? []).map((c) => renderNode(c, depth + 1));

    switch (node.component) {
      case "Container":
        return (
          <div key={node.id} className="codaf-a2ui-container" data-component="Container">
            {children}
          </div>
        );
      case "Row":
        return (
          <div key={node.id} className="codaf-a2ui-row" data-component="Row">
            {children}
          </div>
        );
      case "Column":
        return (
          <div key={node.id} className="codaf-a2ui-column" data-component="Column">
            {children}
          </div>
        );
      case "Card":
        return (
          <section key={node.id} className="codaf-card" data-component="Card">
            {typeof props.title === "string" && (
              <div className="codaf-card-head">
                <h3>{props.title}</h3>
                {typeof props.subtitle === "string" && (
                  <span className="codaf-muted">{props.subtitle}</span>
                )}
              </div>
            )}
            <div className="codaf-card-body">{children}</div>
          </section>
        );
      case "Badge": {
        const tone = String(props.tone ?? "neutral");
        const toneClass =
          tone === "success"
            ? "is-ok"
            : tone === "warning"
              ? "is-warn"
              : tone === "error"
                ? "is-err"
                : tone === "accent"
                  ? "is-accent"
                  : "";
        return (
          <span key={node.id} className={`codaf-pill ${toneClass}`} data-component="Badge">
            {String(props.label ?? "")}
          </span>
        );
      }
      case "Markdown":
        return (
          <SafeMarkdown
            key={node.id}
            text={String(props.text ?? "")}
            workspaceHost={workspaceHost}
          />
        );
      case "Text":
        return (
          <p key={node.id} className="codaf-a2ui-text">
            {String(props.text ?? "")}
          </p>
        );
      case "Metric":
        return (
          <div key={node.id} className="codaf-metric" data-testid="a2ui-metric">
            <span className="codaf-metric-label">{String(props.label ?? "")}</span>
            <strong className="codaf-metric-value">{String(props.value ?? "")}</strong>
            {typeof props.delta === "string" && (
              <span className="codaf-metric-delta">{props.delta}</span>
            )}
          </div>
        );
      case "Table": {
        const columns = Array.isArray(props.columns) ? props.columns.map(String) : [];
        const rows = Array.isArray(props.rows) ? (props.rows as unknown[][]) : [];
        return (
          <div key={node.id} className="codaf-table-wrap" data-testid="a2ui-table">
            <table className="codaf-table">
              {columns.length > 0 && (
                <thead>
                  <tr>
                    {columns.map((col, idx) => (
                      <th key={idx}>{col}</th>
                    ))}
                  </tr>
                </thead>
              )}
              <tbody>
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan={Math.max(columns.length, 1)} className="codaf-muted">
                      No rows returned
                    </td>
                  </tr>
                ) : (
                  rows.map((row, rIdx) => (
                    <tr key={rIdx}>
                      {(Array.isArray(row) ? row : [row]).map((cell, cIdx) => {
                        const text = String(cell ?? "");
                        return (
                          <td key={cIdx} className={tableCellClass(text)}>
                            {text}
                          </td>
                        );
                      })}
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        );
      }
      case "CodeBlock":
        return (
          <CopyableCodeBlock
            key={node.id}
            code={String(props.code ?? "")}
            language={typeof props.language === "string" ? props.language : undefined}
          />
        );
      case "DiffPreview": {
        const diffText = String(props.diff ?? props.text ?? "");
        const filePath = typeof props.path === "string" ? props.path : null;
        return (
          <div key={node.id} className="codaf-diff" data-testid="a2ui-diff">
            {filePath && <div className="codaf-diff-head">{filePath}</div>}
            <pre className="codaf-diff-body">
              {diffText.split("\n").map((line, idx) => {
                const cls = line.startsWith("+")
                  ? "is-add"
                  : line.startsWith("-")
                    ? "is-del"
                    : line.startsWith("@@")
                      ? "is-hunk"
                      : "";
                return (
                  <div key={idx} className={`codaf-diff-line ${cls}`}>
                    {line}
                  </div>
                );
              })}
            </pre>
          </div>
        );
      }
      case "Progress": {
        const rawVal = Number(props.value ?? 0);
        const maxVal = Number(props.max ?? 100) || 100;
        const pct = Math.max(0, Math.min(100, Math.round((rawVal / maxVal) * 100)));
        return (
          <div key={node.id} className="codaf-progress" data-testid="a2ui-progress">
            <div className="codaf-progress-meta">
              <span>{String(props.label ?? "Progress")}</span>
              <span className="codaf-tabular">{pct}%</span>
            </div>
            <div
              className="codaf-progress-track"
              role="progressbar"
              aria-valuenow={pct}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div className="codaf-progress-fill" style={{ width: `${pct}%` }} />
            </div>
          </div>
        );
      }
      case "Alert": {
        const tone = String(props.tone ?? "info");
        return (
          <div
            key={node.id}
            role="alert"
            className={`codaf-alert is-${tone}`}
            data-testid="a2ui-alert"
          >
            <AlertIcon size={15} />
            <div>
              {typeof props.title === "string" && <strong>{props.title}: </strong>}
              <span>{String(props.message ?? "")}</span>
            </div>
          </div>
        );
      }
      case "Form": {
        const submitAction = typeof props.action === "string" ? props.action : null;
        return (
          <form
            key={node.id}
            className="codaf-a2ui-form"
            data-testid="a2ui-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (submitAction && ALLOWED_CATALOG_ACTIONS.has(submitAction)) {
                onAction?.(submitAction, { ...formValues });
              } else if (submitAction) {
                onUnavailable?.(submitAction);
              }
            }}
          >
            {children}
          </form>
        );
      }
      case "Input": {
        const fieldName = String(props.name ?? node.id);
        const label = String(props.label ?? fieldName);
        const val = String(formValues[fieldName] ?? props.defaultValue ?? "");
        return (
          <label key={node.id} className="codaf-field" data-testid="a2ui-input">
            <span className="codaf-field-label">{label}</span>
            <input
              name={fieldName}
              value={val}
              placeholder={typeof props.placeholder === "string" ? props.placeholder : undefined}
              onChange={(e) => setField(fieldName, e.target.value)}
            />
          </label>
        );
      }
      case "Select": {
        const fieldName = String(props.name ?? node.id);
        const label = String(props.label ?? fieldName);
        const options = Array.isArray(props.options) ? props.options.map(String) : [];
        const val = String(formValues[fieldName] ?? props.defaultValue ?? options[0] ?? "");
        return (
          <label key={node.id} className="codaf-field" data-testid="a2ui-select">
            <span className="codaf-field-label">{label}</span>
            <select
              name={fieldName}
              value={val}
              onChange={(e) => setField(fieldName, e.target.value)}
            >
              {options.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
          </label>
        );
      }
      case "CheckBox": {
        const fieldName = String(props.name ?? node.id);
        const label = String(props.label ?? fieldName);
        const checked = Boolean(formValues[fieldName] ?? props.defaultChecked ?? false);
        return (
          <label key={node.id} className="codaf-checkbox" data-testid="a2ui-checkbox">
            <input
              type="checkbox"
              name={fieldName}
              checked={checked}
              onChange={(e) => setField(fieldName, e.target.checked)}
            />
            <span>{label}</span>
          </label>
        );
      }
      case "Button": {
        const onClickSpec = props.onClick as Record<string, unknown> | undefined;
        const variant = String(props.variant ?? "secondary");
        const handleClick = () => {
          if (!onClickSpec) return;
          if (onClickSpec["@call"] === "openUrl") {
            const url = String(onClickSpec.url ?? "");
            if (isAllowedOpenUrl(url, workspaceHost)) {
              window.open(url, "_blank", "noopener,noreferrer");
            } else {
              onUnavailable?.("openUrl");
            }
          } else if (onClickSpec["@call"] !== "invoke_codaf_action") {
            onUnavailable?.(String(onClickSpec["@call"] ?? ""));
          } else {
            const act = String(onClickSpec.action ?? "");
            if (ALLOWED_CATALOG_ACTIONS.has(act)) {
              const basePayload = (onClickSpec.payload as Record<string, unknown>) ?? {};
              onAction?.(act, { ...formValues, ...basePayload });
            } else {
              onUnavailable?.(act);
            }
          }
        };
        return (
          <button
            key={node.id}
            type={props.type === "submit" ? "submit" : "button"}
            className={variant === "primary" ? "btn-primary" : ""}
            onClick={props.type === "submit" ? undefined : handleClick}
          >
            {String(props.label ?? "Action")}
          </button>
        );
      }
      default:
        return (
          <div key={node.id} data-component={node.component}>
            {children}
          </div>
        );
    }
  };

  return (
    <div className="codaf-a2ui-surface" data-testid="a2ui-surface" data-seq={envelope.envelope_seq}>
      {components.map((c) => renderNode(c, 1))}
    </div>
  );
}
