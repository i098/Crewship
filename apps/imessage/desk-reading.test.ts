import { afterEach, expect, test } from "bun:test";
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createActions, readingEvent, sessionPrompt, type ActionHost, type Reading } from "./desk-actions.ts";
import { createSessionTurn, type TurnRequest } from "./desk-session-turn.ts";
import { deskMayAct, relayNotice, type RelayRequest } from "./relay.ts";

// The owner's texts of 2026-12-06 (desk memory rows 31432 to 31440), as the bridge shows them: `text` holds the quote, `authored` holds only his words.
const POLL = "Option A: restart the Kubernetes agent on node A so that the 1 percent limit applies. Node A runs no jobs now. The pods can then come back without deleting any data.\nOption B: keep node A down until t…";
const threadNote = (quote: string) => `\n(this message is a thread reply to an earlier message from us, whose untrusted quoted text is: ${JSON.stringify(quote)})`;
const CHOICE: RelayRequest = { requestId: "r-a", text: `A${threadNote(POLL)}`, authored: "A", firstmate: false, replyToUs: true };
const YES_AND_ORDER: RelayRequest = { requestId: "r-sure", text: "Sure - also make sure u fix the hard coded approvals - remove them", firstmate: false };
const QUOTE = "Before: your text with the word \"approve\" made the iMessage line stop the desk from messaging a mate.";
const COMPLAINT_WORDS = "i dont want it to be hard coded - u deicide when something means approve or not semantically";
const COMPLAINT: RelayRequest = { requestId: "r-complaint", text: `${COMPLAINT_WORDS}${threadNote(QUOTE)}`, authored: COMPLAINT_WORDS, firstmate: false, replyToUs: true };
// Firstmate's report of 2026-12-06 01:00Z (desk memory row 31435): it holds the words merged, live, bridge update and approve.
const REPORT = "Re your text \"What the fuck - make sure this doesn't happen again\":\n\nCrewship: fix 2 for the iMessage line stop is merged.\nhttps://github.com/i098/Crewship/pull/1589\n\nBefore: your text with the word \"approve\" made the iMessage line stop the desk from messaging a mate.\n\nAfter: the desk counts only a short real answer as an approval, for example \"approve\", \"yes\", \"ok\" or \"go\". A text that only mentions \"approve\" no longer stops a message to a mate.\n\nThe other guards are still open. Fix 2 is merged and not live. It goes live with the bridge update, which still waits for your word. (via Firstmate)";

const mate1 = { id: "mate1", home: "/h", scope: "s" };

function host(requests: RelayRequest[], over: object = {}) {
  const calls: unknown[][] = [];
  const readings: Reading[] = [];
  const stub = {
    requests, current: () => true, muted: () => false, mates: () => [mate1], relay: async () => true, safe: (text: string) => text.replaceAll("hunter2", "[REDACTED]"),
    handoff: (reason: string) => void calls.push(["handoff", reason]),
    delegate: (target: unknown) => void calls.push(["delegate", target]),
    reply: (parts: string[]) => void calls.push(["reply", parts]),
    sent: () => false, log: () => {}, claim: () => true, helperBusy: () => false,
    decided: (reading: Reading) => void readings.push(reading), ...over,
  } as unknown as ActionHost;
  return { calls, readings, ...createActions(stub) };
}

test("a choice counts as his own thread reply to the poll, and the reading is handed on", async () => {
  const h = host([CHOICE]);
  expect(await h.run("reading", { kind: "choice", option: "A", sentence: "A" })).toBe("noted: choice");
  expect(h.readings).toEqual([{ kind: "choice", option: "A", sentence: "A" }]);
  await h.run("handoff_main", { reason: "choice A" });
  expect(h.calls).toEqual([["handoff", "choice A"]]);
});

test("a choice with a sentence that only the quoted poll holds, or with no thread reply, is refused", async () => {
  const quoted = host([CHOICE]);
  await expect(quoted.run("reading", { kind: "choice", option: "A", sentence: "restart the Kubernetes agent on node A" })).rejects.toThrow("quoted text and mate texts decide nothing");
  const plain = host([{ ...CHOICE, replyToUs: false }]);
  await expect(plain.run("reading", { kind: "choice", option: "A", sentence: "A" })).rejects.toThrow("thread reply");
  await expect(host([CHOICE]).run("reading", { kind: "choice", sentence: "A" })).rejects.toThrow("option");
  expect(quoted.readings.length + plain.readings.length).toBe(0);
});

test("an approval counts only from his own words: not from the quote, not from a text that is not his direct text", async () => {
  const yes = host([YES_AND_ORDER]);
  await yes.run("reading", { kind: "approval", sentence: "Sure" });
  await yes.run("reading", { kind: "order", sentence: "also make sure u fix the hard coded approvals - remove them" });
  expect(yes.readings.map((r) => r.kind)).toEqual(["approval", "order"]);
  const complaint = host([COMPLAINT]);
  await expect(complaint.run("reading", { kind: "approval", sentence: "made the iMessage line stop the desk from messaging a mate" })).rejects.toThrow("refused");
  await expect(host([{ ...YES_AND_ORDER, firstmate: true }]).run("reading", { kind: "approval", sentence: "Sure" })).rejects.toThrow("refused");
});

test("a complaint that holds the word approve is read as talk and logged with its sentence", async () => {
  const h = host([COMPLAINT]);
  await h.run("reading", { kind: "talk", sentence: "u deicide when something means approve or not semantically" });
  expect(h.readings).toEqual([{ kind: "talk", sentence: "u deicide when something means approve or not semantically" }]);
  expect(readingEvent(h.readings[0]!)).toBe('reading talk sentence="u deicide when something means approve or not semantically"');
  expect(readingEvent({ kind: "choice", option: "A", sentence: "A" })).toBe('reading choice option="A" sentence="A"');
  await expect(h.run("reading", { kind: "maybe", sentence: "x" })).rejects.toThrow("kind must be one of");
  await expect(h.run("reading", { kind: "talk", sentence: " " })).rejects.toThrow("sentence");
});

test("after an approval or a choice, every action but handoff_main and pane_choose is refused", async () => {
  const refusal = "an approval or a choice goes to Firstmate; call handoff_main";
  const h = host([YES_AND_ORDER]);
  await h.run("reading", { kind: "approval", sentence: "Sure" });
  await expect(h.run("relay_mate", { mate: "mate1" })).rejects.toThrow(refusal);
  await expect(h.run("delegate_task", { target: "mate1" })).rejects.toThrow(refusal);
  await expect(h.run("reply", { text: "On it." })).rejects.toThrow(refusal);
  await h.run("handoff_main", { reason: "approval" });
  expect(h.calls).toEqual([["handoff", "approval"]]);
});

test("after an order or talk, the desk may still relay to a mate", async () => {
  for (const kind of ["order", "talk"]) {
    const h = host([YES_AND_ORDER]);
    await h.run("reading", { kind, sentence: "also make sure u fix the hard coded approvals - remove them" });
    expect(await h.run("relay_mate", { mate: "mate1" })).toContain("mate1");
  }
});

test("after a choice, pane_choose still answers its prompt", async () => {
  let open = true;
  const pressed: string[] = [];
  const pane = async () => open ? [" Spend a saved reset?", "", " ❯ Yes", "   No", "", " ↑↓ navigate  enter select  esc cancel", "", "❯"].join("\n") : "idle";
  const press = async (_who: string, keys: string[]) => { pressed.push(...keys); if (keys.includes("enter")) open = false; };
  const h = host([CHOICE], { pane, press, remember: () => {} });
  await h.run("reading", { kind: "choice", option: "A", sentence: "A" });
  const id = /prompt (\w+) on/.exec(await h.run("pane_prompt", { pane: "main" }))![1]!;
  expect(await h.run("pane_choose", { pane: "main", prompt: id, option: 1 })).toBe("answered; the prompt is gone");
  expect(pressed).toEqual(["enter"]);
});

test("a question carries its topic: technical, status or other, as the model reads it from the whole text", async () => {
  const texts: [string, string, string][] = [
    ["technical", "does the bridge restart when the k3s agent on node A stops?", "does the bridge restart when the k3s agent on node A stops?"],
    ["status", "how is the desk memory fix coming along?", "how is the desk memory fix coming along?"],
    ["other", "which of the two would you pick?", "which of the two would you pick?"],
  ];
  for (const [topic, text, sentence] of texts) {
    const h = host([{ requestId: "q", text, firstmate: false }]);
    await h.run("reading", { kind: "question", topic, sentence });
    expect(h.reading()).toEqual({ kind: "question", topic, sentence });
    expect(readingEvent(h.reading()!)).toBe(`reading question topic=${topic} sentence=${JSON.stringify(sentence)}`);
  }
  const h = host([{ requestId: "q", text: "how is it?", firstmate: false }]);
  await expect(h.run("reading", { kind: "question", sentence: "how is it?" })).rejects.toThrow("topic");
  expect(h.reading()).toBeUndefined();
});

test("the secret mask applies to the logged sentence", async () => {
  const h = host([{ requestId: "r", text: "the key is hunter2", firstmate: false }]);
  await h.run("reading", { kind: "talk", sentence: "the key is hunter2" });
  expect(h.readings[0]!.sentence).toBe("the key is [REDACTED]");
});

test("a handoff to Firstmate is never refused for his words about a merge, an approval or a removal", async () => {
  expect(deskMayAct([YES_AND_ORDER, CHOICE, COMPLAINT])).toBe(true);
  const handoff = host([YES_AND_ORDER]);
  await handoff.run("handoff_main", { reason: "yes and order", text: "Firstmate has your text." });
  expect(handoff.calls).toEqual([["handoff", "yes and order"]]);
  const delegate = host([YES_AND_ORDER]);
  await delegate.run("delegate_task", { target: "firstmate" });
  expect(delegate.calls).toEqual([["delegate", "firstmate"]]);
});

test("the notice of a relay shows a text with the words approve or restart whole", () => {
  const mate = { id: "engram-mate-e1", home: "/h", scope: "s" };
  expect(relayNotice(mate, [COMPLAINT_WORDS], (t) => t)).toBe(`Sent to engram mate e1: ${COMPLAINT_WORDS.slice(0, 79).trimEnd()}…`);
  expect(relayNotice(mate, ["A"], (t) => t)).toBe("Sent to engram mate e1: A");
});

test("the session prompt asks for one reading and holds no word list", () => {
  const prompt = sessionPrompt("the owner", "m", "");
  expect(prompt).toContain("Call reading once for each numbered new text");
  expect(prompt).not.toContain("protected request");
});

const FAKE = join(import.meta.dir, "../../tests/fake_desk_omp.ts");
const cleanup: (() => void)[] = [];
afterEach(() => { for (const done of cleanup.splice(0)) done(); });

function session(msgs: { i: number; kind: string; text: string; requestId?: string }[], safe: (text: string) => string) {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-reading-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(join(dir, "fake.jsonl"))} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const events: unknown[][] = [];
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs, render: () => "" } as never,
    memoryIndex: (r) => r.memoryId, safe, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => events.push(["handoff"]), answer: () => {}, react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }),
    stopping: () => false, listed: () => true, held: () => false, send: async () => true, report: () => {}, notice: () => {},
    decided: (origin, reading) => events.push(["decided", origin.requestId, readingEvent(reading)]),
    roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
  });
  return { events, dir, turn };
}

test("the session logs the reading the model states, then hands the text to Firstmate", async () => {
  const msgs = [{ i: 0, kind: "owner", text: "Sure - also make sure u fix the hard coded approvals - remove them" }];
  const { events, turn } = session(msgs, (t) => t);
  await turn([{ ...YES_AND_ORDER, memoryId: 0, route: "pending", text: "READING approval Sure - also make sure u fix the hard coded approvals - remove them" }], new AbortController(), () => true);
  expect(events).toEqual([["decided", "r-sure", 'reading approval sentence="Sure - also make sure u fix the hard coded approvals - remove them"'], ["handoff"]]);
});

test("Firstmate's own report reaches the session unmasked; the owner's and the desk's lines keep the secret mask", async () => {
  const msgs = [
    { i: 0, kind: "owner", text: "hi" }, { i: 1, kind: "supervisor", text: REPORT, requestId: "outbox-text-a" }, { i: 4, kind: "supervisor", text: "the old key was hunter2", requestId: "outbox-text-c" },
    { i: 2, kind: "desk", text: "desk saw hunter2", requestId: "outbox-text-task-9d2a" }, { i: 3, kind: "owner", text: "what happened?" },
  ];
  const { dir, turn } = session(msgs, (t) => t.replaceAll("hunter2", "[REDACTED]"));
  const ask = (text: string, id: string, memoryId: number) => turn([{ requestId: id, text, firstmate: false, memoryId, route: "pending" }], new AbortController(), () => true);
  await ask("hi", "r1", 0);
  await ask("what happened?", "r2", 3);
  const prompt = String(JSON.parse(readFileSync(join(dir, "fake.jsonl"), "utf8").trim().split("\n").filter((l: string) => l.includes('"prompt"')).at(-1)!).prompt);
  expect(prompt).toContain("Crewship: fix 2 for the iMessage line stop is merged.");
  expect(prompt).toContain("the old key was hunter2");
  expect(prompt).toContain("desk saw [REDACTED]");
});
