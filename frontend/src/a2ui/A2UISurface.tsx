import catalog from "../../../shared/a2ui-catalog.json";

export interface A2UIComponentNode {
  id: string;
  component: string;
  props?: Record<string, unknown>;
  children?: A2UIComponentNode[];
}

export interface A2UIEnvelope {
  envelope_seq: number;
  surface_id: string;
  message: {
    version: "1.0";
    updateComponents?: {
      surfaceId: string;
      components: A2UIComponentNode[];
    };
  };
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

/** Custom safe Markdown text renderer: zero raw HTML, zero remote <img> tags. */
function SafeMarkdown({ text }: { text: string }) {
  const sanitized = text.replace(/!\[[^\]]*\]\([^)]*\)/g, "[image blocked]");
  const lines = sanitized.split("\n");
  return (
    <div data-testid="safe-markdown">
      {lines.map((line, i) =>
        line.startsWith("## ") ? (
          <h3 key={i}>{line.slice(3)}</h3>
        ) : (
          <p key={i}>{line}</p>
        )
      )}
    </div>
  );
}

interface Props {
  envelope: A2UIEnvelope;
  workspaceHost: string;
  onAction?: (action: string, payload: Record<string, unknown>) => void;
}

export function A2UISurface({ envelope, workspaceHost, onAction }: Props) {
  const components = envelope.message.updateComponents?.components ?? [];

  const renderNode = (node: A2UIComponentNode, depth: number) => {
    if (depth > catalog.maxDepth || !ALLOWED_CATALOG_COMPONENTS.has(node.component)) {
      return (
        <div key={node.id} data-testid="a2ui-blocked">
          Unsupported or disallowed component: {node.component}
        </div>
      );
    }

    const props = node.props ?? {};
    const children = (node.children ?? []).map((c) => renderNode(c, depth + 1));

    switch (node.component) {
      case "Card":
        return (
          <section key={node.id} className="codaf-card">
            {typeof props.title === "string" && <h2>{props.title}</h2>}
            {children}
          </section>
        );
      case "Badge":
        return (
          <span key={node.id} className="codaf-badge">
            {String(props.label ?? "")}
          </span>
        );
      case "Markdown":
        return <SafeMarkdown key={node.id} text={String(props.text ?? "")} />;
      case "Text":
        return <p key={node.id}>{String(props.text ?? "")}</p>;
      case "Metric":
        return (
          <div key={node.id} className="codaf-metric">
            <span>{String(props.label ?? "")}</span>
            <strong>{String(props.value ?? "")}</strong>
          </div>
        );
      case "Alert":
        return (
          <div key={node.id} role="alert">
            {String(props.message ?? "")}
          </div>
        );
      case "CodeBlock":
        return (
          <pre key={node.id}>
            <code>{String(props.code ?? "")}</code>
          </pre>
        );
      case "Button": {
        const onClickSpec = props.onClick as Record<string, unknown> | undefined;
        const handleClick = () => {
          if (!onClickSpec) return;
          if (onClickSpec["@call"] === "openUrl") {
            const url = String(onClickSpec.url ?? "");
            if (isAllowedOpenUrl(url, workspaceHost)) {
              window.open(url, "_blank", "noopener,noreferrer");
            }
          } else if (onClickSpec["@call"] === "invoke_codaf_action") {
            const act = String(onClickSpec.action ?? "");
            if (ALLOWED_CATALOG_ACTIONS.has(act)) {
              onAction?.(act, (onClickSpec.payload as Record<string, unknown>) ?? {});
            }
          }
        };
        return (
          <button key={node.id} type="button" onClick={handleClick}>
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
    <div data-testid="a2ui-surface" data-seq={envelope.envelope_seq}>
      {components.map((c) => renderNode(c, 1))}
    </div>
  );
}
