import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { SkillInput } from "../api/skills";
import { AddSkill } from "./AddSkill";

// Floorplan S5 (#223): "Add a skill" builds the check's input from an upload, a GitHub URL or a
// catalog name; signed out it can't be opened and says why.

const WRITABLE = { catalog: "main", schema: "partyfact_you", can_write: true, blocked_reason: null, default_catalog: null, list_failed_reason: null };
const MD = "---\nname: lint-rules\ndescription: Our lint rules\n---\n\nRun ruff.\n";

describe("AddSkill", () => {
  it("checks an upload, a GitHub URL or a catalog name, and closes once the check passed", async () => {
    const onCheck = vi.fn(async (_input: SkillInput) => true);
    render(<AddSkill location={WRITABLE} maxUploadBytes={null} busy={false} error={null} onCheck={onCheck} />);
    const open = () => fireEvent.click(screen.getByRole("button", { name: "Add a skill" }));
    const check = () => fireEvent.click(screen.getByRole("button", { name: "Check skill" }));

    open();
    const file = new File([MD], "SKILL.md", { type: "text/markdown" });
    fireEvent.change(screen.getByLabelText("A .zip that contains SKILL.md, or a SKILL.md file"), { target: { files: [file] } });
    check();
    await waitFor(() => expect(onCheck).toHaveBeenCalledTimes(1));
    expect(onCheck.mock.calls[0][0]).toEqual({ source: "upload", filename: "SKILL.md", content_base64: btoa(MD) });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Check skill" })).toBeNull());

    open();
    fireEvent.click(screen.getByRole("radio", { name: "GitHub URL" }));
    fireEvent.change(screen.getByRole("textbox", { name: "GitHub URL" }), { target: { value: " https://github.com/acme/skills/tree/main/lint " } });
    check();
    await waitFor(() => expect(onCheck).toHaveBeenLastCalledWith({ source: "git", url: "https://github.com/acme/skills/tree/main/lint" }));

    await waitFor(() => open());
    fireEvent.click(screen.getByRole("radio", { name: "Catalog name" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Catalog name" }), { target: { value: "main.shared.lint" } });
    check();
    await waitFor(() => expect(onCheck).toHaveBeenLastCalledWith({ source: "uc", name: "main.shared.lint" }));
  });

  it("refuses an upload over the install's cap before sending it, and says the cap", async () => {
    const onCheck = vi.fn(async (_input: SkillInput) => true);
    // The cap is the view's (`AgentView.max_upload_bytes`, #233), not a number the page keeps
    render(<AddSkill location={WRITABLE} maxUploadBytes={2048} busy={false} error={null} onCheck={onCheck} />);
    fireEvent.click(screen.getByRole("button", { name: "Add a skill" }));
    const big = new File(["x".repeat(2049)], "SKILL.md", { type: "text/markdown" });
    fireEvent.change(screen.getByLabelText("A .zip that contains SKILL.md, or a SKILL.md file"), { target: { files: [big] } });
    fireEvent.click(screen.getByRole("button", { name: "Check skill" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Uploads can be at most 2.0 KiB.");
    expect(onCheck).not.toHaveBeenCalled();
  });

  it("can't be opened signed out, and says why", () => {
    render(
      <AddSkill location={{ ...WRITABLE, can_write: false, blocked_reason: "Sign in with a code first." }} maxUploadBytes={null} busy={false} error={null} onCheck={vi.fn()} />
    );
    const button = screen.getByRole("button", { name: "Add a skill" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(document.getElementById(button.getAttribute("aria-describedby")!)?.textContent).toBe("Sign in with a code first.");
  });
});
