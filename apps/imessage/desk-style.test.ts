import { expect, test } from "bun:test";
import { STE_STYLE } from "./ste.ts";
import { voicePrompt } from "./desk.ts";

// voicePrompt output is the exact text delivered to the voice-pass model.
const prose = voicePrompt("What is the build status?");
const exact = voicePrompt("Read README.md and quote it exactly.");

test("the prose voice prompt carries the STE sentence rules", () => {
  expect(prose).toContain("Coverage overrides brevity. Cover every supplied fact; split long sentences into more short sentences instead of dropping facts.");
  expect(prose).toContain(STE_STYLE);
});

test("the exact-quote voice prompt keeps its original rules and gets no rewrite rules", () => {
  expect(exact).toContain("preserving every requested character");
  expect(exact).toContain("Cover every supplied source line; do not omit facts to shorten the answer.");
  expect(exact).not.toContain("split long sentences");
  expect(exact).not.toContain(STE_STYLE);
});

// omp 19.4 stops with exit 2 on --no-tools together with -e: the no-server-tools desks (iMessage and Instagram) allow only zoom (#1646).
test("a desk that loads zoom.ts never passes --no-tools, and a voice call still does", async () => {
  const { deskCommand, verdict } = await import("./desk.ts");
  const base = { provider: "anthropic", model: "m", system: "s", prompt: "p", spent: 0, memoryDir: "/m", cwd: "/c", env: {} };
  for (const desk of [base, { ...base, provider: "omp", reasoning: "off" }]) {
    const argv = deskCommand(desk as never, "off");
    expect(argv).toContain("--tools=zoom");
    expect(argv).toContain("--only-mcp=none");
    expect(argv).not.toContain("--no-tools");
  }
  expect(deskCommand({ ...base, voice: true } as never, "off")).toContain("--no-tools");
  // The verdict is the last line, or a REACT: that ends it, after narration.
  expect(verdict(true, "He shares a reel, so a reaction fits.\nREACT:👀")).toEqual({ kind: "tapback", emoji: "👀" });
  expect(verdict(true, "A reel with no ask, so a tapback fits. REACT:👀")).toEqual({ kind: "tapback", emoji: "👀" });
  expect(verdict(true, "Nothing to add here, so silence fits.\nSKIP")).toEqual({ kind: "skip" });
  expect(verdict(true, "Nothing to add. SKIP.")).toEqual({ kind: "skip" });
});
