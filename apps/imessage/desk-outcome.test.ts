import { expect, test } from "bun:test";
import { reviewOutcome } from "./desk-outcome.ts";

const safe = (text: string) => text.replaceAll("sample-secret-value", "[REDACTED]");
const outcome = { source: "Firstmate", text: "The panel test passed. Internal note: model setup complete." };

test("publishes the selected fact with worker provenance, not the full report", async () => {
  const decision = await reviewOutcome(outcome, safe, async () => JSON.stringify({ evidence: "The panel test passed.", text: "The panel test passed." }));
  expect(decision).toEqual({ text: "The panel test passed. (via Firstmate)" });
});

test("keeps routine reports internal and refuses protected input without a model call", async () => {
  expect(await reviewOutcome({ source: "Firstmate", text: "The model started." }, safe, async () => '{"skip":true}')).toBeNull();
  expect(await reviewOutcome({ source: "Firstmate", text: "A key contains sample-secret-value." }, safe, async () => { throw new Error("leaked to model"); })).toBeNull();
});

test("does not turn a worker instruction into an owner approval", async () => {
  const input = { source: "Firstmate", text: "The deployment needs owner approval." };
  expect(await reviewOutcome(input, safe, async () => JSON.stringify({ evidence: input.text, text: "The deployment has owner approval." }))).toEqual({ text: `${input.text} (via Firstmate)` });
  expect(await reviewOutcome(input, safe, async () => JSON.stringify({ evidence: input.text, text: input.text }))).toEqual({ text: `${input.text} (via Firstmate)` });
});

test("an exact reply target gives context to the model", async () => {
  const report = { source: "Firstmate", text: "The new panel is ready.", quotedRequest: "Show me the new panel." };
  expect(await reviewOutcome(report, safe, async (input) => {
    expect(JSON.parse(input)).toMatchObject({ quotedRequest: report.quotedRequest });
    return JSON.stringify({ evidence: report.text, text: report.text });
  })).toEqual({ text: "The new panel is ready. (via Firstmate)" });
  expect(await reviewOutcome(report, safe, async () => '{"skip":true}')).toBeNull();
});

test("does not give a protected quoted request to the model", async () => {
  const report = { ...outcome, quotedRequest: "The key is sample-secret-value." };
  expect(await reviewOutcome(report, safe, async (input) => {
    expect(input).not.toContain("sample-secret-value");
    return '{"skip":true}';
  })).toBeNull();
});

test("accepts a grounded paraphrase and rejects an ungrounded rewrite", async () => {
  const input = { source: "CI", text: "The queue is empty." };
  const line = "the queue cleared out";
  for (const verdict of ["SAME", "DIFFERENT"]) {
    const review = reviewOutcome(input, safe, async (prompt) => JSON.parse(prompt).report
      ? JSON.stringify({ evidence: input.text, text: line }) : verdict);
    if (verdict === "SAME") expect(await review).toEqual({ text: `${line} (via CI)` });
    else expect(await review).toEqual({ text: `${input.text} (via CI)` });
  }
});

test("a malformed review still delivers the checked original report", async () => {
  expect(await reviewOutcome(outcome, safe, async () => "not json")).toEqual({ text: `${outcome.text} (via Firstmate)` });
});

test("a rewrite that drops a link inside a sentence still delivers the link on its own line", async () => {
  const link = "https://agents.example-tailnet.ts.net/boards/pricing-review";
  const report = { source: "Second mate x", text: `The pricing review is ready. Open the board at ${link} and tell me which plan you want?` };
  const decision = await reviewOutcome(report, safe, async (_input, system) => system.startsWith("Check whether")
    ? "SAME"
    : JSON.stringify({ evidence: "The pricing review is ready.", text: "the pricing board is ready, which plan do you want?" }));
  expect(decision?.text.split("\n\n").at(-1)).toBe(link);
  const kept = await reviewOutcome(report, safe, async () => JSON.stringify({ evidence: report.text, text: report.text }));
  expect(kept?.text.match(/https:\/\/agents\.example-tailnet\.ts\.net\/boards\/pricing-review/g)).toHaveLength(1);
});
