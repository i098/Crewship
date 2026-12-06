import { afterEach, expect, test } from "bun:test";
import { confirmedOffer, reviewOffer } from "./proposal.ts";

const originalFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = originalFetch; });

test("an offer remains valid without a time limit", () => {
  const prior = { guid: "g", at: Date.parse("2020-01-01"), proposal: { target: "mate1", task: "inspect the output" } };
  expect(confirmedOffer(prior)).toEqual({ guid: "g", target: "mate1", task: "inspect the output" });
  expect(confirmedOffer({ ...prior, proposal: undefined })).toBeUndefined();
});

test("only acceptance or explicit dismissal closes an offer", async () => {
  globalThis.fetch = (async () => new Response(JSON.stringify({ choices: [{ message: { content: "DISMISS" } }] }), { status: 200 })) as typeof fetch;
  const offer = { guid: "g", target: "mate1", task: "inspect the output" };
  expect(await reviewOffer(offer, "never mind", { apiKey: "test", endpoint: "http://localhost", model: "test" })).toBe("DISMISS");
  globalThis.fetch = (async () => { throw new Error("offline"); }) as typeof fetch;
  expect(await reviewOffer(offer, "never mind", { apiKey: "test", endpoint: "http://localhost", model: "test" })).toBe("OTHER");
});

test("an offer is reviewed at the default endpoint when none is set", async () => {
  const urls: string[] = [];
  globalThis.fetch = (async (url: string) => (urls.push(url), new Response(JSON.stringify({ choices: [{ message: { content: "DISMISS" } }] }), { status: 200 }))) as typeof fetch;
  const offer = { guid: "g", target: "mate1", task: "inspect the output" };
  expect(await reviewOffer(offer, "never mind", { apiKey: "test", model: "test" })).toBe("DISMISS");
  expect(urls).toEqual(["https://api.inceptionlabs.ai/v1/chat/completions"]);
});
