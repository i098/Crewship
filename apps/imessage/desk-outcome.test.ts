import { expect, test } from "bun:test";
import { reviewOutcome, settleOutcome } from "./desk-outcome.ts";

const safe = (text: string) => text.replaceAll("sample-secret-value", "[REDACTED]");
const outcome = { source: "Firstmate", text: "The panel test passed. Internal note: model setup complete." };

test("publishes the selected fact with worker provenance, not the full report", async () => {
  const decision = await reviewOutcome(outcome, safe, async () => JSON.stringify({ evidence: "The panel test passed.", text: "The panel test passed." }));
  expect(decision).toEqual({ text: "The panel test passed. (via Firstmate)" });
});

test("keeps routine reports internal and refuses protected input without a model call", async () => {
  expect(await reviewOutcome({ source: "Firstmate", text: "The model started." }, safe, async () => '{"skip":true,"reason":"a routine start"}')).toEqual({ held: "a routine start" });
  expect(await reviewOutcome({ source: "Firstmate", text: "The model started." }, safe, async () => '{"skip":true}')).toEqual({ held: "the desk judged the report routine" });
  expect(await reviewOutcome({ source: "Firstmate", text: "A key contains sample-secret-value." }, safe, async () => { throw new Error("leaked to model"); })).toEqual({ held: "the report holds protected content or is too long" });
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
  expect(await reviewOutcome(report, safe, async () => '{"skip":true}')).toHaveProperty("held");
});

test("does not give a protected quoted request to the model", async () => {
  const report = { ...outcome, quotedRequest: "The key is sample-secret-value." };
  expect(await reviewOutcome(report, safe, async (input) => {
    expect(input).not.toContain("sample-secret-value");
    return '{"skip":true}';
  })).toHaveProperty("held");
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

// The route answer and the one desk.log line of a report (#1668): `sent`, `held: <reason>` or `dropped: <reason>`.
const settle = async (ask: () => Promise<string>, send: () => Response) => {
  const lines: string[] = [];
  const res = await settleOutcome({ source: "Firstmate", text: "The model started." }, safe, ask, (line) => lines.push(line), send);
  return { status: res.status, body: await res.text(), lines };
};

test("a skipped report answers held with the reason and writes one log line", async () => {
  const r = await settle(async () => '{"skip":true,"reason":"a routine start"}', () => { throw new Error("must not send"); });
  expect(r).toEqual({ status: 200, body: "held: a routine start\n", lines: ["outcome-held: a routine start"] });
});

test("a sent report answers sent and writes no skip line", async () => {
  const r = await settle(async () => JSON.stringify({ evidence: "The model started.", text: "The model started." }), () => new Response("queued report\n"));
  expect(r).toEqual({ status: 200, body: "sent\n", lines: [] });
});

test("a duplicate, a refused send and a failed review answer held or dropped with a reason", async () => {
  const text = async () => JSON.stringify({ evidence: "The model started.", text: "The model started." });
  expect((await settle(text, () => new Response("skipped: the same report went out today; nothing queued\n")))).toEqual({ status: 200, body: "held: the same report went out today\n", lines: ["outcome-held: the same report went out today"] });
  expect((await settle(text, () => new Response("nothing queued: muted\n", { status: 503 })))).toEqual({ status: 503, body: "dropped: muted\n", lines: ["outcome-dropped: muted"] });
  const failed = await settle(async () => { throw new Error("The desk could not review the report."); }, () => new Response("queued\n"));
  expect(failed.status).toBe(503);
  expect(failed.lines).toEqual(["outcome-dropped: the desk could not review the report: The desk could not review the report."]);
});

test("a stopping bridge keeps the plain stopping answer so fm-imessage sends again", async () => {
  const r = await settle(async () => JSON.stringify({ evidence: "The model started.", text: "The model started." }), () => new Response("stopping\n", { status: 503 }));
  expect(r).toEqual({ status: 503, body: "stopping\n", lines: [] });
});
