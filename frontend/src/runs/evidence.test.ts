import { describe, expect, it } from "vitest";
import { judgeScore, parseEvidence, type EvidencePackData } from "./evidence";

// #181: the evidence pack the Floor's focused bay and Shipped row show; #157: the judge's score.

const EVIDENCE: EvidencePackData = {
  status: "built",
  reason: null,
  title: "Connected ISV evidence pack (PIRR)",
  programme: "PIRR",
  pr_url: "https://github.com/acme/connector/pull/7",
  pwaf: { overall: "WARN", summary: { PASS: 10, FAIL: 0, WARN: 2, SKIP: 0 } },
  user_agent: { found: true, hits_total: 3 },
  url_scan: { found: true, hits_total: 2 },
  build_report: "found",
  files: [
    { name: "04 — acme — Integration Overview — TPS-42.md", kind: "overview", size: 2048, url: "/api/runs/run_1/evidence/0" },
    { name: "04a — acme — PWAF Validation — TPS-42.json", kind: "validate_pwaf", size: 900, url: "/api/runs/run_1/evidence/1" },
  ],
  zip_url: "/api/runs/run_1/evidence.zip",
  stored_in: "/Workspace/Users/o/.partyfact/runs/run_1/evidence",
};

describe("parseEvidence", () => {
  it("keeps the pack and drops any link that is not this run's download", () => {
    const hostile = {
      ...EVIDENCE,
      pwaf: { overall: "<b>PASS</b>", summary: { PASS: "9" } },
      files: [
        ...EVIDENCE.files,
        { name: "evil", kind: "overview", size: 1, url: "https://evil.example/x" },
        { name: "js", kind: "overview", size: 1, url: "javascript:alert(1)" },
        { name: "other run", kind: "overview", size: 1, url: "/api/runs/run_2/evidence/0" },
      ],
      zip_url: "//evil.example/pack.zip",
    };
    const parsed = parseEvidence(hostile, "run_1");
    expect(parsed?.files.map((f) => f.name)).toEqual(EVIDENCE.files.map((f) => f.name));
    expect(parsed?.zip_url).toBeNull();
    expect(parsed?.pwaf).toEqual({ overall: null, summary: { PASS: 0, FAIL: 0, WARN: 0, SKIP: 0 } });
    expect(parseEvidence(EVIDENCE, "run_1")).toEqual(EVIDENCE);
    expect(parseEvidence("pack")).toBeNull();
  });

  it("offers nothing to download from a pack the app could not build", () => {
    const parsed = parseEvidence({ ...EVIDENCE, status: "failed", reason: "validate_pwaf crashed" }, "run_1");
    expect(parsed).toMatchObject({ status: "failed", reason: "validate_pwaf crashed", files: [], zip_url: null });
  });
});

describe("judgeScore", () => {
  it("truncates to two decimals, so a flag that did not block never reads as a blocking 0.90", () => {
    expect([judgeScore(0.8999), judgeScore(0.29), judgeScore(0.99), judgeScore(0.8)]).toEqual(["0.89", "0.29", "0.99", "0.80"]);
  });
});
