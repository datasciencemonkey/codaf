import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SkillsView, type SkillsApi } from "./SkillsView";

const SHA = "a".repeat(64);

function page(overrides: Record<string, unknown> = {}) {
  return {
    signed_in: true,
    read_only_reason: null,
    settings: { catalog: "main", schema: "partyfact_owner" },
    default_catalog: null,
    vendored: { status: "published", detail: "57 published, 0 unchanged", at: null, running: false, progress: null },
    published: [
      {
        full_name: "main.partyfact_owner.databricks-apps",
        bundle_name: "databricks-apps",
        description: "Build apps",
        finalized: true,
      },
    ],
    published_error: null,
    additions: [],
    limits: { max_files: 200, max_file_bytes: 1048576, max_total_bytes: 8388608, max_upload_bytes: 8388608 },
    ...overrides,
  };
}

const PENDING = {
  addition_id: "sa_0123456789abcdef",
  source_kind: "git",
  source_ref: "https://github.com/acme/skills/tree/main/pf",
  skill_name: "pf-hello",
  description: "Says <b>hello</b>",
  bundle_sha256: SHA,
  files: [
    { path: "SKILL.md", size: 80 },
    { path: "ref/a.md", size: 2 },
  ],
  status: "pending",
  failure_reason: null,
  published_name: null,
  approved_at: null,
  created_at: "2026-12-19T10:00:00+00:00",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function fakeApi(routes: Record<string, unknown>) {
  const sent: Array<[string, string, unknown]> = [];
  const api: SkillsApi = {
    get: vi.fn(async (path: string) => json(routes[path] ?? {}, routes[path] ? 200 : 404)),
    send: vi.fn(async (method: string, path: string, body?: unknown) => {
      sent.push([method, path, body]);
      const reply = routes[`${method} ${path}`];
      if (reply instanceof Response) return reply;
      return json(reply ?? {});
    }),
  };
  return { api, sent };
}

describe("SkillsView", () => {
  it("is read-only and says why when signed out", async () => {
    const { api, sent } = fakeApi({
      "/api/skills": page({
        signed_in: false,
        read_only_reason: "Sign in with secure code to add skills",
        published: null,
        additions: [PENDING],
      }),
      [`/api/skills/additions/${PENDING.addition_id}`]: { ...PENDING, skill_md: "---\nname: pf-hello\n---\n" },
    });
    render(<SkillsView api={api} />);
    expect(await screen.findByText("Sign in with secure code to add skills")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Validate skill" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Publish bundled skills" }) as HTMLButtonElement).disabled).toBe(true);
    const card = await screen.findByTestId(`skill-addition-${PENDING.addition_id}`);
    expect((within(card).getByRole("button", { name: /Approve & publish/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(sent).toEqual([]);
  });

  it("asks for the catalog on first run, prefilled with the workspace default", async () => {
    const { api, sent } = fakeApi({
      "/api/skills": page({ settings: null, default_catalog: "serverless_catalog", published: null }),
      "PUT /api/skills/settings": { settings: { catalog: "serverless_catalog", schema: "partyfact_owner" } },
    });
    render(<SkillsView api={api} />);
    const input = (await screen.findByLabelText("Catalog")) as HTMLInputElement;
    expect(input.value).toBe("serverless_catalog");
    fireEvent.click(screen.getByRole("button", { name: "Save catalog" }));
    await waitFor(() => expect(sent).toContainEqual(["PUT", "/api/skills/settings", { catalog: "serverless_catalog" }]));
  });

  it("shows an added skill as untrusted plain text and approves exactly the reviewed bundle", async () => {
    const md = '---\nname: pf-hello\ndescription: x\n---\n<img src=x onerror="alert(1)"> **bold** [link](https://evil.example)';
    const { api, sent } = fakeApi({
      "/api/skills": page({ additions: [PENDING] }),
      [`/api/skills/additions/${PENDING.addition_id}`]: {
        ...PENDING,
        skill_md: md,
        text_files: [{ path: "ref/a.md", text: "<script>x()</script> see [docs](https://evil.example)" }],
      },
      [`POST /api/skills/additions/${PENDING.addition_id}/approve`]: { addition: { ...PENDING, status: "published" } },
    });
    const { container } = render(<SkillsView api={api} />);
    const card = await screen.findByTestId(`skill-addition-${PENDING.addition_id}`);
    expect(within(card).getByTestId("untrusted-agent-banner").textContent).toContain("Untrusted Skill");
    await waitFor(() => expect(within(card).getByTestId("skill-md-preview").textContent).toBe(md));
    expect(within(card).getByText("Says <b>hello</b>")).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
    expect(within(card).queryByRole("link")).toBeNull();
    expect(within(card).getAllByText("ref/a.md").length).toBeGreaterThan(0);
    // every text file is shown in full, as text, before the owner approves
    await waitFor(() =>
      expect(within(card).getByTestId("skill-file-ref/a.md").textContent).toBe(
        "<script>x()</script> see [docs](https://evil.example)",
      ),
    );
    expect(container.querySelector("script")).toBeNull();
    await act(async () => {
      fireEvent.click(within(card).getByRole("button", { name: /Approve & publish/ }));
    });
    expect(sent).toContainEqual([
      "POST",
      `/api/skills/additions/${PENDING.addition_id}/approve`,
      { expected_sha256: SHA },
    ]);
  });

  it("removes a published added skill", async () => {
    const published = { ...PENDING, status: "published", published_name: "main.partyfact_owner.pf-hello" };
    const { api, sent } = fakeApi({
      "/api/skills": page({ additions: [published] }),
      [`POST /api/skills/additions/${PENDING.addition_id}/remove`]: { addition: { ...published, status: "removed" } },
    });
    render(<SkillsView api={api} />);
    const card = await screen.findByTestId(`skill-addition-${PENDING.addition_id}`);
    await act(async () => {
      fireEvent.click(within(card).getByRole("button", { name: /Remove/ }));
    });
    expect(sent).toContainEqual(["POST", `/api/skills/additions/${PENDING.addition_id}/remove`, undefined]);
  });

  it("validates a git URL and shows the server's reason as text", async () => {
    const { api, sent } = fakeApi({
      "/api/skills": page(),
      "POST /api/skills/additions": json(
        { error: { code: "invalid_skill", message: "use a public https://github.com URL" } },
        422,
      ),
    });
    render(<SkillsView api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Git URL" }));
    fireEvent.change(screen.getByLabelText("GitHub URL"), { target: { value: "http://github.com/a/b" } });
    fireEvent.click(screen.getByRole("button", { name: "Validate skill" }));
    expect(await screen.findByText("use a public https://github.com URL")).toBeTruthy();
    expect(sent[0]).toEqual(["POST", "/api/skills/additions", { source: "git", url: "http://github.com/a/b" }]);
  });
});
