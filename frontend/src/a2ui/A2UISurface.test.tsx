import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  ALLOWED_CATALOG_COMPONENTS,
  A2UISurface,
  isAllowedOpenUrl,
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

    const { container } = render(
      <A2UISurface envelope={env} workspaceHost="ws.cloud.databricks.com" onAction={onAction} />
    );

    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByTestId("a2ui-blocked")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onAction).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Follow up" }));
    expect(onAction).toHaveBeenCalledWith("run_genie_followup", {});

    expect(isAllowedOpenUrl("https://github.com/datasciencemonkey/codaf", "ws.cloud.databricks.com")).toBe(true);
    expect(isAllowedOpenUrl("https://ws.cloud.databricks.com/one", "ws.cloud.databricks.com")).toBe(true);
    expect(isAllowedOpenUrl("https://evil.example/phish", "ws.cloud.databricks.com")).toBe(false);
    expect(isAllowedOpenUrl("javascript:alert(1)", "ws.cloud.databricks.com")).toBe(false);
  });
});
