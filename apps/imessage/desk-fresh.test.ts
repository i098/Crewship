import { afterEach, expect, test } from "bun:test";
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createActions, turnMessage, type ActionHost } from "./desk-actions.ts";
import { createSessionTurn, type TurnRequest } from "./desk-session-turn.ts";
import type { Secondmate } from "./desk.ts";

const mate1: Secondmate = { id: "mate1", home: "/fleet/mate1", scope: "engram" };

function desk(text: string) {
  const calls: unknown[][] = [];
  const stub = {
    requests: [{ requestId: "r1", text, mateEligible: true, firstmate: false }], current: () => true, muted: () => false, mates: () => [mate1],
    reply: (parts: string[]) => void calls.push(["reply", parts]),
    delegate: (target: unknown) => void calls.push(["delegate", typeof target === "string" ? target : (target as Secondmate).id]),
    status: async () => "engram: working: node A checked", replies: () => "mate1: working: node A checked",
    sent: () => false, log: () => {}, safe: (t: string) => t, claim: () => true, remember: () => {}, helperBusy: () => false,
  } as unknown as ActionHost;
  return { calls, ...createActions(stub) };
}

// The three claims of issue 1596: a cause, a state and progress, each taken from an old note.
test("a cause from an old note is refused until a fresh source was read", async () => {
  const h = desk("why is kube taking up so much space");
  await expect(h.run("reply", { text: "k3s crammed all the image layers into /var/lib/rancher and nothing prunes them" })).rejects.toThrow("old notes");
  await h.run("fleet_status", {});
  expect(await h.run("reply", { text: "Node A shows kube checked. Nothing else is known." })).toContain("turn is over");
});

test("a state from an old note is refused, and asking the owning mate is allowed", async () => {
  const h = desk("Is kube even being used");
  await expect(h.run("reply", { text: "the ornn h100 node got decommissioned this month" })).rejects.toThrow("delegate_task");
  expect(await h.run("delegate_task", { target: "mate1" })).toContain("turn is over");
  expect(h.calls).toEqual([["delegate", "mate1"]]);
});

test("progress from an old note is refused until the mate's status lines were read", async () => {
  const h = desk("Give me a brief on everything that happened since 6am");
  await expect(h.run("reply", { text: "the 26-container answer is still with the board worker" })).rejects.toThrow("old notes");
  await h.run("mate_replies", { mate: "mate1" });
  expect(await h.run("reply", { text: "Mate1 reports node A checked." })).toContain("turn is over");
});

test("an order, chit-chat and a non-technical question are not held back", async () => {
  for (const text of ["Then clean kube up instead of deleting my shit", "thanks, that helps", "can you send me the photo?"]) {
    expect(await desk(text).run("reply", { text: "Okay." })).toContain("turn is over");
  }
});

test("turnMessage marks the view as old notes with their date, and the turn says to read a fresh source", () => {
  const marked = turnMessage({ view: "m1+2|the answer is with the board worker", missed: [], burst: ["what is the status"], through: "2026-12-05" });
  expect(marked.startsWith("Old notes (source: desk memory summaries, written through 2026-12-05)")).toBe(true);
  expect(marked.indexOf("Old notes")).toBeLessThan(marked.indexOf("<chat>"));
  expect(marked.indexOf("Read fleet_status or mate_replies")).toBeLessThan(marked.indexOf("The owner's new texts"));
  expect(turnMessage({ view: "m1+2|hello", missed: [], burst: ["hi"] })).not.toContain("Old notes");
});

const FAKE = join(import.meta.dir, "../../tests/fake_desk_omp.ts");
const cleanup: (() => void)[] = [];
afterEach(() => { for (const done of cleanup.splice(0)) done(); });

test("a session turn on a status question seeds the summaries marked as old notes", async () => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-fresh-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  const log = join(dir, "fake.jsonl");
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(log)} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const msgs = [{ i: 0, kind: "desk", text: "the 26-container answer is still with the board worker", date: "2026-12-05T22:52:33.127Z" }, { i: 1, kind: "owner", text: "", date: "2026-12-06T08:00:00.000Z" }];
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs, render: () => "0+1|the 26-container answer is still with the board worker" } as never,
    memoryIndex: (r) => r.memoryId, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => {}, answer: () => {}, react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }),
    stopping: () => false, listed: () => true, send: async () => true, report: () => {}, notice: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
  });
  await turn([{ requestId: "r1", text: "Give me a brief on everything that happened since 6am STATUS", mateEligible: true, firstmate: false, memoryId: 1, route: "pending" }], new AbortController(), () => true);
  const prompts = readFileSync(log, "utf8").trim().split("\n").map((line) => JSON.parse(line)).filter((row) => row.prompt).map((row) => row.prompt as string);
  expect(prompts[0]).toContain("Old notes (source: desk memory summaries, written through 2026-12-05)");
  expect(prompts[0]).toContain("Read fleet_status or mate_replies now");
});
