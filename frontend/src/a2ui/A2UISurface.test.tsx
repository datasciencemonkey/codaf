import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  ALLOWED_CATALOG_COMPONENTS,
  A2UISurface,
  isAllowedOpenUrl,
  preferredWidth,
  tableCellClass,
  type A2UIComponentNode,
  type A2UIEnvelope,
} from "./A2UISurface";

describe("Custom-Catalog A2UI v1.0 Renderer", () => {
  it("never exposes stock basicCatalog remote-media components", () => {
    expect(ALLOWED_CATALOG_COMPONENTS.has("Image")).toBe(false);
    expect(ALLOWED_CATALOG_COMPONENTS.has("Video")).toBe(false);
    expect(ALLOWED_CATALOG_COMPONENTS.has("AudioPlayer")).toBe(false);
    expect(ALLOWED_CATALOG_COMPONENTS.has("CheckBox")).toBe(true);
  });

  it("blocks Markdown images, renders safe text, and enforces openUrl + action allowlists", () => {
    const onAction = vi.fn();
    const env: A2UIEnvelope = {
      envelope_seq: 1,
      surface_id: "s1",
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: "s1",
          components: [
            {
              id: "root",
              component: "Card",
              props: { title: "Genie Result" },
              children: [
                {
                  id: "md",
                  component: "Markdown",
                  props: { text: "## Totals\n![pixel](https://evil/p.gif)\n<script>x</script>" },
                },
                {
                  id: "bad-img",
                  component: "Image",
                  props: { src: "https://evil/p.png" },
                },
                {
                  id: "btn-priv",
                  component: "Button",
                  props: {
                    label: "Approve",
                    onClick: { "@call": "invoke_codaf_action", action: "approve_ticket" },
                  },
                },
                {
                  id: "btn-link",
                  component: "Button",
                  props: { label: "Open it", onClick: { "@call": "openUrl", url: "https://evil.example/phish" } },
                },
                {
                  id: "btn-safe",
                  component: "Button",
                  props: {
                    label: "Follow up",
                    onClick: { "@call": "invoke_codaf_action", action: "run_genie_followup" },
                  },
                },
              ],
            },
          ],
        },
      },
    };

    const onUnavailable = vi.fn();
    const { container } = render(
      <A2UISurface envelope={env} workspaceHost="ws.cloud.databricks.com" onAction={onAction} onUnavailable={onUnavailable} />
    );

    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByTestId("a2ui-blocked")).toBeTruthy();

    // Not allowlisted (a privileged or retired action, #269): never sent, and the host is told
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onAction).not.toHaveBeenCalled();
    expect(onUnavailable).toHaveBeenCalledWith("approve_ticket");
    // A link to a host the allowlist doesn't name is refused out loud too
    fireEvent.click(screen.getByRole("button", { name: "Open it" }));
    expect(onUnavailable).toHaveBeenLastCalledWith("openUrl");

    fireEvent.click(screen.getByRole("button", { name: "Follow up" }));
    expect(onAction).toHaveBeenCalledWith("run_genie_followup", {});

    expect(isAllowedOpenUrl("https://github.com/datasciencemonkey/codaf", "ws.cloud.databricks.com")).toBe(true);
    expect(isAllowedOpenUrl("https://ws.cloud.databricks.com/one", "ws.cloud.databricks.com")).toBe(true);
    expect(isAllowedOpenUrl("https://evil.example/phish", "ws.cloud.databricks.com")).toBe(false);
    expect(isAllowedOpenUrl("javascript:alert(1)", "ws.cloud.databricks.com")).toBe(false);
  });

  it("renders all 18 custom-catalog components including Table, DiffPreview, Progress, and Form controls", () => {
    const onAction = vi.fn();
    const env: A2UIEnvelope = {
      envelope_seq: 2,
      surface_id: "s-all",
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: "s-all",
          components: [
            {
              id: "c1",
              component: "Container",
              children: [
                {
                  id: "r1",
                  component: "Row",
                  children: [
                    { id: "m1", component: "Metric", props: { label: "Spend", value: "$4.20" } },
                    { id: "p1", component: "Progress", props: { label: "Gate checks", value: 5, max: 6 } },
                  ],
                },
                {
                  id: "col1",
                  component: "Column",
                  children: [
                    {
                      id: "tbl1",
                      component: "Table",
                      props: { columns: ["Factory", "Target"], rows: [["codaf", "sandbox"]] },
                    },
                    {
                      id: "diff1",
                      component: "DiffPreview",
                      props: { path: "backend/codaf/api/attention.py", diff: "@@ -1 +1 @@\n-old\n+new" },
                    },
                    {
                      id: "cb1",
                      component: "CodeBlock",
                      props: { language: "sql", code: "SELECT count(*) FROM codaf.runs;" },
                    },
                    {
                      id: "al1",
                      component: "Alert",
                      props: { tone: "warning", title: "Notice", message: "Review paths before approving" },
                    },
                    {
                      id: "f1",
                      component: "Form",
                      props: { action: "draft_ticket_preview" },
                      children: [
                        { id: "in1", component: "Input", props: { name: "title", label: "Title" } },
                        {
                          id: "sel1",
                          component: "Select",
                          props: { name: "target", label: "Target", options: ["sandbox", "in_app"] },
                        },
                        { id: "chk1", component: "CheckBox", props: { name: "strict", label: "Strict TDD" } },
                        { id: "sub1", component: "Button", props: { label: "Draft Preview", type: "submit" } },
                      ],
                    },
                  ],
                },
              ],
            },
          ],
        },
      },
    };

    render(<A2UISurface envelope={env} workspaceHost="ws.cloud.databricks.com" onAction={onAction} />);
    expect(screen.getByTestId("a2ui-metric").textContent).toContain("$4.20");
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("83");
    expect(screen.getByTestId("a2ui-table").textContent).toContain("sandbox");
    expect(screen.getByTestId("a2ui-diff").textContent).toContain("attention.py");
    expect(screen.getByTestId("a2ui-codeblock").textContent).toContain("SELECT count(*)");
    expect(screen.getByTestId("a2ui-alert").textContent).toContain("Review paths");

    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Harden PTY" } });
    fireEvent.click(screen.getByLabelText("Strict TDD"));
    fireEvent.click(screen.getByRole("button", { name: "Draft Preview" }));
    expect(onAction).toHaveBeenCalledWith(
      "draft_ticket_preview",
      expect.objectContaining({ title: "Harden PTY", strict: true })
    );
  });

  it("resolves RFC 6901 @path pointers against updateDataModel for tabular Genie results", () => {
    const env: A2UIEnvelope = {
      envelope_seq: 3,
      surface_id: "s-data",
      message: {
        version: "1.0",
        updateDataModel: {
          genie: {
            columns: ["Region", "Revenue"],
            rows: [["EMEA", "$840k"]],
          },
        },
        updateComponents: {
          surfaceId: "s-data",
          components: [
            {
              id: "t1",
              component: "Table",
              props: {
                columns: { "@path": "/genie/columns" },
                rows: { "@path": "/genie/rows" },
              },
            },
          ],
        },
      },
    };
    render(<A2UISurface envelope={env} workspaceHost="ws.cloud.databricks.com" />);
    expect(screen.getByTestId("a2ui-table").textContent).toContain("EMEA");
    expect(screen.getByTestId("a2ui-table").textContent).toContain("$840k");
  });

  it("renders clickable HTTPS attribution links in Markdown while stripping javascript:/mailto: links", () => {
    const env: A2UIEnvelope = {
      envelope_seq: 4,
      surface_id: "s-links",
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: "s-links",
          components: [
            {
              id: "md-links",
              component: "Markdown",
              props: {
                text: "See [Databricks Docs](https://docs.databricks.com/en/index.html) and https://docs.google.com/document/d/abc123. Ignore [bad](javascript:alert(1)) and [mail](mailto:a@b.com).",
              },
            },
          ],
        },
      },
    };

    const { container } = render(
      <A2UISurface envelope={env} workspaceHost="ws.cloud.databricks.com" />
    );
    const anchors = Array.from(container.querySelectorAll("a"));
    expect(anchors).toHaveLength(2);
    expect(anchors[0].getAttribute("href")).toBe("https://docs.databricks.com/en/index.html");
    expect(anchors[0].getAttribute("rel")).toBe("noopener noreferrer");
    expect(anchors[1].getAttribute("href")).toBe("https://docs.google.com/document/d/abc123");
    expect(screen.getByTestId("safe-markdown").textContent).toContain("bad");
    expect(screen.getByTestId("safe-markdown").textContent).not.toContain("javascript:");
  });

  it("renders GFM pipe tables as real HTML tables, unescapes \\|, and nests inline code in bold/headings (D1/D2)", () => {
    const env: A2UIEnvelope = {
      envelope_seq: 5,
      surface_id: "s-gfm",
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: "s-gfm",
          components: [
            {
              id: "md-gfm",
              component: "Markdown",
              props: {
                text: [
                  "### **What makes a good `hello.py`**",
                  "",
                  "| Time (ET) | Meeting | Owner |",
                  "|---|---|---|",
                  "| 10:00 AM | AI Agents & Tools \\| Partnerships Weekly Team Meeting | **Platform `core`** |",
                  "| 2:00 PM | CoDAF Review | Team |",
                ].join("\n"),
              },
            },
          ],
        },
      },
    };

    const { container } = render(
      <A2UISurface envelope={env} workspaceHost="ws.cloud.databricks.com" />
    );
    const tbl = screen.getByRole("table");
    expect(tbl).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Time (ET)" })).toBeTruthy();
    expect(tbl.textContent).toContain("AI Agents & Tools | Partnerships Weekly Team Meeting");
    expect(container.textContent).not.toContain("|---|");
    expect(container.textContent).not.toContain("`hello.py`");
    expect(container.textContent).not.toContain("`core`");
    const codes = Array.from(container.querySelectorAll("code")).map((el) => el.textContent);
    expect(codes).toContain("hello.py");
    expect(codes).toContain("core");
  });

  it("marks single-token table cells no-wrap so ids and regions never split at hyphens", () => {
    expect(tableCellClass("ap-southeast-2")).toBe("codaf-cell-token");
    expect(tableCellClass("`analytics-prod-serverless`")).toBe("codaf-cell-token");
    expect(tableCellClass("1840")).toBe("codaf-cell-token");
    expect(tableCellClass("Raise max_cu to 48")).toBeUndefined();
    expect(tableCellClass("   ")).toBeUndefined();
    expect(tableCellClass("x".repeat(41))).toBeUndefined();

    const env: A2UIEnvelope = {
      envelope_seq: 1,
      surface_id: "s-cells",
      message: {
        version: "1.0",
        updateComponents: {
          surfaceId: "s-cells",
          components: [
            {
              id: "md",
              component: "Markdown",
              props: { text: "| Region | Advice |\n|---|---|\n| ap-southeast-2 | Split the workload |" },
            },
            {
              id: "tbl",
              component: "Table",
              props: { columns: ["region", "note"], rows: [["eu-west-1", "keep headroom"]] },
            },
          ],
        },
      },
    };
    const { container } = render(<A2UISurface envelope={env} workspaceHost="ws" />);
    const tokens = Array.from(container.querySelectorAll("td.codaf-cell-token")).map(
      (td) => td.textContent
    );
    expect(tokens).toEqual(["ap-southeast-2", "eu-west-1"]);
  });

  // Floorplan S2 (#210, spec §2.5): the agent panel widens for a reply the 400 px dock can't hold
  it("asks for the wide panel only for a >3-column table, a diff or code wider than the dock", () => {
    const env = (...components: A2UIComponentNode[]): A2UIEnvelope => ({
      envelope_seq: 1,
      surface_id: "s",
      message: { version: "1.0", updateComponents: { surfaceId: "s", components } },
    });
    const card = (...children: A2UIComponentNode[]) => env({ id: "c", component: "Card", children });
    const table = (n: number) => ({ id: "t", component: "Table", props: { columns: Array.from({ length: n }, (_, i) => `c${i}`), rows: [] } });
    const code = (line: string) => ({ id: "k", component: "CodeBlock", props: { code: `short\n${line}` } });
    const md = (text: string) => ({ id: "m", component: "Markdown", props: { text } });

    expect(preferredWidth(card({ id: "x", component: "Text", props: { text: "Done." } }))).toBe("dock");
    expect(preferredWidth(card(table(3)))).toBe("dock");
    expect(preferredWidth(card(table(4)))).toBe("wide");
    expect(preferredWidth(env({ id: "d", component: "DiffPreview", props: { diff: "+a" } }))).toBe("wide");
    expect(preferredWidth(card(code("x".repeat(40))))).toBe("dock");
    expect(preferredWidth(card(code("x".repeat(41))))).toBe("wide");
    // The main agent mostly answers in Markdown: its pipe tables and fences count the same
    expect(preferredWidth(card(md("| a | b | c |\n| --- | --- | --- |\n| 1 | 2 | 3 |")))).toBe("dock");
    expect(preferredWidth(card(md("| a | b | c | d |\n| --- | --- | --- | --- |\n| 1 | 2 | 3 | 4 |")))).toBe("wide");
    expect(preferredWidth(card(md("```\n" + "y".repeat(60) + "\n```")))).toBe("wide");
    // The agent is told to prefer @path bindings into the data model: measure what renders
    const bound: A2UIEnvelope = {
      ...card({ id: "t", component: "Table", props: { columns: { "@path": "/t/columns" }, rows: { "@path": "/t/rows" } } }),
    };
    bound.message.updateDataModel = { t: { columns: ["a", "b", "c", "d", "e"], rows: {} } };
    expect(preferredWidth(bound)).toBe("wide");
    // A reply far longer than any screen is measured without spreading it onto the stack
    expect(preferredWidth(card(code("x\n".repeat(200_000))))).toBe("dock");
  });
});
