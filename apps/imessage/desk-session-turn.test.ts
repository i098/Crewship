import { afterEach, expect, test } from "bun:test";
import { appendFileSync, chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createSessionTurn, noAction, type TurnRequest } from "./desk-session-turn.ts";
import { messageMate } from "./relay.ts";

const FAKE = join(import.meta.dir, "../../tests/fake_desk_omp.ts");
// The fake child reports 90000 tokens a turn and the parent logs them: keep that out of the host's live token log.
const stateDir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-turn-state-"));
process.env.STATE_DIRECTORY = stateDir;
process.on("exit", () => rmSync(stateDir, { recursive: true, force: true }));
const cleanup: (() => void)[] = [];
afterEach(() => { for (const done of cleanup.splice(0)) done(); });

async function sessionStart(provider: string, model: string, extraEnv: Record<string, string> = {}): Promise<{ argv: string[]; keys: string[] }> {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-turn-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  const log = join(dir, "fake.jsonl");
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(log)} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const request: TurnRequest = { requestId: "r1", text: "hi", firstmate: false, memoryId: 0, route: "pending" };
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}`, ...extraEnv }, provider, model, reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs: [], render: () => "" } as never,
    memoryIndex: () => 0, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => {}, answer: () => {}, react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }),
    stopping: () => false, listed: () => true, send: async () => true, report: () => {}, notice: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
  });
  await turn([request], new AbortController(), () => true);
  const start = readFileSync(log, "utf8").trim().split("\n").map((line) => JSON.parse(line)).find((row) => row.argv);
  return start;
}
const sessionArgv = async (provider: string, model: string) => (await sessionStart(provider, model)).argv;

test.each([["omp", "claude-haiku-5-5", "claude-haiku-5-5"], ["inception", "mercury-3", "inception/mercury-3"]])("the %s session starts omp with the model argument %s -> %s", async (provider, model, expected) => {
  const argv = await sessionArgv(provider, model);
  expect(argv[argv.indexOf("--model") + 1]).toBe(expected);
  expect(readFileSync(join(stateDir, "tokens.jsonl"), "utf8")).toContain('"kind":"desk-session"');
});

test("a session child gets the key of its own provider and no other", async () => {
  const all = { WAFER_API_KEY: "w", INCEPTION_API_KEY: "i", ANTHROPIC_API_KEY: "a", ANTHROPIC_OAUTH_TOKEN: "o" };
  const names = async (provider: string) => (await sessionStart(provider, "m", all)).keys.sort();
  expect(await names("wafer")).toEqual(["WAFER_API_KEY"]);
  expect(await names("inception")).toEqual(["INCEPTION_API_KEY"]);
  expect(await names("omp")).toEqual(["ANTHROPIC_API_KEY", "ANTHROPIC_OAUTH_TOKEN"]);
});

test("a 401 from the session logs one loud line each time and texts the owner once", async () => {
  const request: TurnRequest = { requestId: "r1", text: "hi", firstmate: false, memoryId: 0, route: "pending" };
  const logs: string[] = [];
  const reports: string[] = [];
  const host = { provider: "wafer", log: () => (m: unknown) => logs.push(String(m)), handoff: () => {}, report: (parts: string[]) => reports.push(parts[0]!) } as never;
  const parts = { pending: [request], current: () => true, actions: { acted: () => false } } as never;
  for (let i = 0; i < 2; i++) await noAction(host, parts, { status: "error", error: "HTTP 401 unauthorized" } as never, async () => ({ status: "error" }) as never);
  expect(logs.filter((l) => l.includes("LOUD") && l.includes("WAFER_API_KEY")).length).toBe(2);
  expect(reports.filter((r) => r.includes("401")).length).toBe(1);
});

test("the system prompt the child starts with tells the desk to ack an owner instruction and hand it to Firstmate", async () => {
  const argv = await sessionArgv("omp", "claude-haiku-5-5");
  const prompt = argv[argv.indexOf("--system-prompt") + 1];
  expect(prompt).toContain("never yours to judge, correct, or argue with");
  expect(prompt).toContain("Call handoff_main with a short ack as its text");
});

test("the system prompt sends a link read or web lookup to the helper, also after the desk's own read is refused", async () => {
  const argv = await sessionArgv("omp", "claude-haiku-5-5");
  const prompt = argv[argv.indexOf("--system-prompt") + 1];
  expect(prompt).toContain("You never read a link or look something up on the web yourself");
  expect(prompt).toContain("If your own read of a link or a web page is refused, do not hand it off: call delegate_task with helper:read-link or helper:lookup");
  expect(prompt).toContain("except a refused read of a link or web page, which goes to the helper");
});

test("a background task's answer reaches the next turn as a missed line, the session's own replies do not", async () => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-turn-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  const log = join(dir, "fake.jsonl");
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(log)} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const msgs: { i: number; kind: string; text: string; requestId?: string }[] = [];
  const add = (kind: string, text: string, requestId?: string) => msgs.push({ i: msgs.length, kind, text, requestId });
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs, render: () => "" } as never,
    memoryIndex: (r) => r.memoryId, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => {}, answer: () => {}, react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }), stopping: () => false, listed: () => true, send: async () => true, report: () => {}, notice: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
  });
  const ask = (text: string, id: string) => {
    add("owner", text, id);
    return turn([{ requestId: id, text, firstmate: false, memoryId: msgs.length - 1, route: "pending" }], new AbortController(), () => true);
  };
  await ask("hi", "r1");
  add("desk", "On it.", "outbox-text-0b7f3c1e-0000-4000-8000-000000000001");
  add("desk", "2 tests fail, in a and b", "outbox-text-task-9d2a");
  await ask("what about b?", "r2");
  const prompts = readFileSync(log, "utf8").trim().split("\n").map((line) => JSON.parse(line)).filter((row) => row.prompt).map((row) => row.prompt as string);
  expect(prompts.length).toBe(2);
  expect(prompts[1]).toContain("desk: 2 tests fail, in a and b");
  expect(prompts[1]).not.toContain("On it.");
});

test("delegate_task answers with a queued ack that names no send, then the task is sent once", async () => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-turn-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(join(dir, "fake.jsonl"))} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const events: unknown[][] = [];
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs: [], render: () => "" } as never,
    memoryIndex: () => 0, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => events.push(["handoff"]), answer: (_pending, parts, _target, delegated) => events.push(["answer", parts, delegated]),
    react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }), stopping: () => false, listed: () => true, held: () => false,
    send: async (target, _id, text) => { events.push(["send", target, text.split("\n")[0]]); return true; }, report: () => {}, notice: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
  });
  const request: TurnRequest = { requestId: "r1", text: "DELEGATE firstmate", firstmate: false, memoryId: 0, route: "pending" };
  await turn([request], new AbortController(), () => true);
  for (let i = 0; i < 300 && events.length < 2; i++) await Bun.sleep(10);
  expect(events).toEqual([["answer", ["i'll ask firstmate and update you here"], true], ["send", "firstmate", "DELEGATE firstmate"]]);
});

test("a delegated thread reply sends the quoted parent bubble, not only the authored text", async () => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-turn-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(join(dir, "fake.jsonl"))} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const events: unknown[][] = [];
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs: [], render: () => "" } as never,
    memoryIndex: () => 0, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => events.push(["handoff"]), answer: (_pending, parts, _target, delegated) => events.push(["answer", parts, delegated]),
    react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }), stopping: () => false, listed: () => true, held: () => false,
    send: async (target, _id, text) => { events.push(["send", target, text]); return true; }, report: () => {}, notice: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
  });
  const request: TurnRequest = { requestId: "r1", text: "DELEGATE firstmate\n(this message is a thread reply to the earlier message: \"five graded cards\")", authored: "DELEGATE firstmate", firstmate: false, memoryId: 0, route: "pending" };
  await turn([request], new AbortController(), () => true);
  for (let i = 0; i < 300 && events.length < 2; i++) await Bun.sleep(10);
  const sent = events.find((e) => e[0] === "send");
  expect(sent?.[2]).toContain("five graded cards");
});

test("a mate delegation acks synchronously with its own text, before the send finishes, and the rows are answered once", async () => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-turn-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  mkdirSync(join(dir, "data"), { recursive: true });
  writeFileSync(join(dir, "data", "secondmates.md"), "- mate1 - Mate one (home: /srv/mate1; scope: s; projects: none)\n");
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(join(dir, "fake.jsonl"))} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const events: unknown[][] = [];
  const gate = Promise.withResolvers<void>();
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs: [], render: () => "" } as never,
    memoryIndex: () => 0, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => events.push(["handoff"]), answer: (_pending, parts) => events.push(["answer", parts]),
    react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }), stopping: () => false, listed: () => true, held: () => false,
    send: async (target) => { await gate.promise; events.push(["send", typeof target === "string" ? target : target.id]); return true; }, report: () => {}, notice: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
  });
  await turn([{ requestId: "r1", text: "DELEGATE mate1", firstmate: false, memoryId: 0, route: "pending" }], new AbortController(), () => true);
  expect(events).toEqual([["answer", ["i'll ask mate1 and update you here"]]]);
  gate.resolve();
  for (let i = 0; i < 300 && events.length < 2; i++) await Bun.sleep(10);
  expect(events).toEqual([["answer", ["i'll ask mate1 and update you here"]], ["send", "mate1"]]);
});

test("message_mate hands the owner notice to the host with the mate and the sent text", async () => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-turn-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  mkdirSync(join(dir, "data"), { recursive: true });
  writeFileSync(join(dir, "data", "secondmates.md"), "- web-mate - Website (home: /srv/web; scope: s; projects: none)\n");
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(join(dir, "fake.jsonl"))} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const events: unknown[][] = [];
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: (origin, event) => events.push(["traced", origin.requestId, event]),
    message: async (mate, text) => { events.push(["message", mate.id, text]); return true; },
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs: [], render: () => "" } as never,
    memoryIndex: () => 0, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => events.push(["handoff"]), answer: (_pending, parts) => events.push(["answer", parts]),
    react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }), stopping: () => false, listed: () => true, held: () => false,
    send: async () => true, report: () => {}, notice: (_origin, mate, texts, fromDesk) => events.push(["notice", mate.id, texts, fromDesk]),
  });
  await turn([{ requestId: "r1", text: "MESSAGE web-mate", firstmate: false, memoryId: 0, route: "pending" }], new AbortController(), () => true);
  expect(events).toEqual([
    ["message", "web-mate", "Please check the footer."],
    ["traced", "r1", 'message_mate mate=web-mate text="Please check the footer."'],
    ["notice", "web-mate", ["Please check the footer."], true],
    ["answer", ["Asked."]],
  ]);
});

test("a non-order message writes the new label to the mate inbox and records the sent text in the desk log", async () => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-mate-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  mkdirSync(join(dir, "data"), { recursive: true });
  writeFileSync(join(dir, "data", "secondmates.md"), "- web-mate - Website (home: /srv/web; scope: s; projects: none)\n");
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(join(dir, "fake.jsonl"))} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const inbox = join(dir, "state", "web-mate.inbox");
  const log = join(dir, "desk.log");
  const events: unknown[][] = [];
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: (origin, event) => { appendFileSync(log, `${new Date().toISOString()} ${origin.requestId} ${event}\n`); events.push(["traced", event]); },
    message: (mate, text) => messageMate(dir, mate, text, async (_m, body) => { mkdirSync(inbox, { recursive: true }); writeFileSync(join(inbox, "1.msg"), `${body}\n`); return 0; }),
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs: [], render: () => "" } as never,
    memoryIndex: () => 0, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => events.push(["handoff"]), answer: (_pending, parts) => events.push(["answer", parts]),
    react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }), stopping: () => false, listed: () => true, held: () => false,
    send: async () => true, report: () => {}, notice: (_origin, mate, texts, fromDesk) => events.push(["notice", mate.id, texts, fromDesk]),
  });
  await turn([{ requestId: "r1", text: "MESSAGE web-mate", firstmate: false, memoryId: 0, route: "pending" }], new AbortController(), () => true);
  const [note] = readdirSync(inbox).map((name) => readFileSync(join(inbox, name), "utf8"));
  expect(note).toMatch(/^\[from desk, not from Firstmate\] Please check the footer\.\n\[desk request [0-9a-f-]+\]\n$/);
  expect(readFileSync(log, "utf8")).toMatch(/^\S+ r1 message_mate mate=web-mate text="Please check the footer\."\n$/);
  expect(events).toContainEqual(["notice", "web-mate", ["Please check the footer."], true]);
});

async function ownerInstruction(report: (events: unknown[][], parts: string[], guid: string) => void) {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-turn-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_LOG=${JSON.stringify(join(dir, "fake.jsonl"))} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const events: unknown[][] = [];
  const turn = createSessionTurn<TurnRequest>({ sent: () => false, record: () => {}, traced: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs: [], render: () => "" } as never,
    memoryIndex: () => 0, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => events.push(["handoff"]), answer: () => events.push(["answer"]),
    react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }), stopping: () => false, listed: () => true,
    send: async () => { events.push(["send"]); return true; }, report: (parts, guid) => report(events, parts, guid), notice: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
  });
  const request: TurnRequest = { requestId: "r1", text: "Never give time estimates, just do everything as soon as possible", firstmate: false, memoryId: 0, route: "pending" };
  await turn([request], new AbortController(), () => true);
  await Bun.sleep(100);
  return { events, dir };
}

test("an owner instruction is acked with handoff_main: one handoff, one ack text, no background task", async () => {
  const { events, dir } = await ownerInstruction((events, parts, guid) => events.push(["report", parts, guid.startsWith("ack-")]));
  expect(events).toEqual([["report", ["Got it, passing that to Firstmate."], true], ["handoff"]]);
  expect(existsSync(join(dir, "desk-tasks"))).toBe(false);
});

test("an owner instruction is still handed to Firstmate when the ack cannot be queued", async () => {
  const { events } = await ownerInstruction(() => { throw new Error("queue write failed"); });
  expect(events).toEqual([["handoff"]]);
});

test("a final text the claim guard refuses is reworded once; a second refusal acks and hands off", async () => {
  const request: TurnRequest = { requestId: "r1", text: "update?", firstmate: false, memoryId: 0, route: "pending" };
  const run = async (refuse: number) => {
    const events: unknown[] = [];
    let tries = 0;
    const host = { log: () => () => {}, handoff: () => events.push("handoff"), report: (parts: string[]) => events.push(["ack", parts[0]]) } as never;
    const actions = { acted: () => false, run: async (_: string, a: { text: string }) => {
      if (tries++ < refuse) throw new Error('refused: the text says "sent"');
      events.push(["reply", a.text]);
    } } as never;
    const notes: (string | undefined)[] = [];
    const remind = async (note?: string) => { notes.push(note); return { status: "completed", text: note ? "reworded" : "sent" } as never; };
    await noAction(host, { pending: [request], current: () => true, actions }, { status: "completed", text: "x" } as never, remind);
    return { events, notes };
  };
  const once = await run(1);
  expect(once.events).toEqual([["reply", "reworded"]]);
  expect(once.notes[1]).toContain("refused");
  const twice = await run(2);
  expect(twice.events[0]).toEqual(["ack", expect.stringContaining("Firstmate")]);
  expect(twice.events[1]).toBe("handoff");
});
