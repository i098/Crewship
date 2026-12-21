import { afterEach, expect, test } from "bun:test";
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createActions, turnMessage, type ActionHost } from "./desk-actions.ts";
import { oldNotes } from "./desk-fresh.ts";
import { createSessionTurn, type TurnRequest } from "./desk-session-turn.ts";
import type { Secondmate } from "./desk.ts";

const mate1: Secondmate = { id: "mate1", home: "/fleet/mate1", scope: "engram" };

function desk(text: string, status = "engram: working: node A checked") {
  const calls: unknown[][] = [];
  const stub = {
    requests: [{ requestId: "r1", text, mateEligible: true, firstmate: false }], current: () => true, muted: () => false, mates: () => [mate1],
    reply: (parts: string[]) => void calls.push(["reply", parts]),
    handoff: (reason: string) => void calls.push(["handoff", reason]),
    delegate: (target: unknown) => void calls.push(["delegate", typeof target === "string" ? target : (target as Secondmate).id]),
    status: async () => status, replies: () => "mate1: working: node A checked", message: async (mate: Secondmate, text: string) => { calls.push(["message", mate.id, text]); return true; },
    sent: () => false, log: () => {}, decided: () => {}, safe: (t: string) => t, claim: () => true, remember: () => {}, helperBusy: () => false,
  } as unknown as ActionHost;
  return { calls, ...createActions(stub) };
}

// The three claims of issue 1596: a cause, a state and progress, each taken from an old note.
const read = (h: ReturnType<typeof desk>, kind: string, sentence: string, topic?: string) => h.run("reading", { kind, sentence, ...(topic ? { topic } : {}) });

test("a technical question is refused until a fresh source was read", async () => {
  const h = desk("why is kube taking up so much space");
  await read(h, "question", "why is kube taking up so much space", "technical");
  await expect(h.run("reply", { text: "k3s crammed all the image layers into /var/lib/rancher and nothing prunes them" })).rejects.toThrow("fleet_status or mate_replies");
  await h.run("fleet_status", {});
  expect(await h.run("reply", { text: "Node A shows kube checked. Nothing else is known." })).toContain("turn is over");
});

test("a status question is refused, asking the owning mate is allowed, and mate_replies lifts the gate", async () => {
  const h = desk("Is kube even being used");
  await read(h, "question", "Is kube even being used", "status");
  await expect(h.run("reply", { text: "the ornn h100 node got decommissioned this month" })).rejects.toThrow("delegate_task");
  expect(await h.run("delegate_task", { target: "mate1" })).toContain("turn is over");
  expect(h.calls).toEqual([["delegate", "mate1"]]);
  const p = desk("Give me a brief on everything that happened since 6am");
  await read(p, "question", "Give me a brief on everything that happened since 6am", "status");
  await expect(p.run("reply", { text: "the 26-container answer is still with the board worker" })).rejects.toThrow("fleet_status or mate_replies");
  await p.run("mate_replies", { mate: "mate1" });
  expect(await p.run("reply", { text: "Mate1 reports node A checked." })).toContain("turn is over");
});

test("a reading of kind talk, or a question on another topic, is not held back", async () => {
  const cases: [string, string?][] = [["talk"], ["question", "other"]];
  for (const [kind, topic] of cases) {
    const h = desk("Then clean kube up instead of deleting my shit");
    await read(h, kind, "Then clean kube up instead of deleting my shit", topic);
    expect(await h.run("reply", { text: "Okay." })).toContain("turn is over");
  }
});

// Issue 1630: the desk refused an order of work in its own voice, and Firstmate never got the order.
const ORDER = "spin up a new second mate for the project and create a github repo for it";

test("an order is never answered by the desk's own words: it goes to Firstmate", async () => {
  const h = desk(ORDER);
  await read(h, "order", ORDER);
  await expect(h.run("reply", { text: "I won't do that. Firstmate makes the repo." })).rejects.toThrow("handoff_main");
  expect(h.acted()).toBe(false);
  expect(await h.run("handoff_main", { reason: "owner order", text: "Firstmate has your text." })).toContain("handed to Firstmate");
  expect(h.calls).toEqual([["handoff", "owner order"]]);
});

test("an order cannot be sent to a mate with message_mate", async () => {
  const h = desk("tell mate1 to check node A");
  await read(h, "order", "tell mate1 to check node A");
  await expect(h.run("message_mate", { mate: "mate1", text: "check node A" })).rejects.toThrow("a mate takes orders only from Firstmate");
  await expect(h.run("message_mate", { mate: "mate1", text: "check node A" })).rejects.toThrow("ask Firstmate to send an order");
  expect(h.calls).toEqual([]);
  await expect(h.run("reply", { text: "Mate1 has your text." })).rejects.toThrow("handoff_main");
});

// Issue 1631: a deadline from an old memory note was texted as a fact, with no source in the turn.
const GUIDE = "guide says dec 13 cutoff";

test("a deadline needs a date from a source read in this turn", async () => {
  const h = desk("how are you");
  await read(h, "talk", "how are you");
  const message = await h.run("reply", { text: `Fine. ${GUIDE}` }).catch((e: Error) => e.message);
  expect(message).toContain("deadline");
  await h.run("fleet_status", {}); // reads no date: the old note still stands unproven
  await expect(h.run("reply", { text: `Fine. ${GUIDE}` })).rejects.toThrow("deadline");
  expect(h.acted()).toBe(false);
});

test("a deadline the fresh source holds, or one the desk says it does not know, is texted", async () => {
  const fresh = desk("how are you", "engram: working: charter cutoff Dec 10, 23:59 CET");
  await fresh.run("fleet_status", {});
  expect(await fresh.run("reply", { text: "The cutoff is dec 10." })).toContain("turn is over");
  const unknown = desk("when is the cutoff");
  expect(await unknown.run("reply", { text: "I do not know the cutoff: an old note says dec 13." })).toContain("turn is over");
});

test("every reading of the turn counts: a question and then a talk reading is still held back", async () => {
  const h = desk("how is the build going? thanks for the help");
  await read(h, "question", "how is the build going?", "status");
  await read(h, "talk", "thanks for the help");
  await expect(h.run("reply", { text: "Going fine." })).rejects.toThrow("fleet_status or mate_replies");
});

test("a failed fresh tool does not lift the gate", async () => {
  const h = desk("why is kube down");
  await read(h, "question", "why is kube down", "technical");
  await expect(h.run("mate_replies", { mate: "nobody" })).rejects.toThrow();
  await expect(h.run("reply", { text: "It crashed." })).rejects.toThrow("fleet_status or mate_replies");
});

test("turnMessage puts the old-notes line over the memory view, with the dates it covers", () => {
  const notes = oldNotes([{ date: "2026-12-03T10:00:00Z" }, { date: "2026-12-05T22:52:33.127Z" }], 2);
  expect(notes).toContain("dated 2026-12-03 to 2026-12-05");
  const marked = turnMessage({ view: "m1+2|the answer is with the board worker", notes, missed: [], burst: ["hello"] });
  expect(marked.startsWith("Old notes (source: desk memory summaries")).toBe(true);
  expect(marked.indexOf("Old notes")).toBeLessThan(marked.indexOf("<chat>"));
  expect(turnMessage({ missed: [], burst: ["hi"] })).not.toContain("Old notes");
});

const FAKE = join(import.meta.dir, "../../tests/fake_desk_omp.ts");
const cleanup: (() => void)[] = [];
afterEach(() => { for (const done of cleanup.splice(0)) done(); });

test("a session turn seeds the summaries marked as old notes, whatever the text", async () => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-fresh-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  const log = join(dir, "fake.jsonl");
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(log)} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const msgs = [{ i: 0, kind: "desk", text: "the 26-container answer is still with the board worker", date: "2026-12-05T22:52:33.127Z" }, { i: 1, kind: "owner", text: "", date: "2026-12-06T08:00:00.000Z" }];
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs, render: () => "0+1|the 26-container answer is still with the board worker" } as never,
    memoryIndex: (r) => r.memoryId, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => {}, answer: () => {}, react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }),
    stopping: () => false, listed: () => true, send: async () => true, report: () => {}, notice: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
  });
  await turn([{ requestId: "r1", text: "hello", mateEligible: true, firstmate: false, memoryId: 1, route: "pending" }], new AbortController(), () => true);
  const prompts = readFileSync(log, "utf8").trim().split("\n").map((line) => JSON.parse(line)).filter((row) => row.prompt).map((row) => row.prompt as string);
  expect(prompts[0]).toContain("Old notes (source: desk memory summaries, dated 2026-12-05)");
});
