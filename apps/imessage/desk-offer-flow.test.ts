// End to end for the offer flow of 2026-12-06: an offer, the owner's answer, the delivery. The desk turn runs through the real tool layer
// (createActions) and, where a fake model is needed, through the real session turn with the fake omp child.
import { afterEach, expect, test } from "bun:test";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createActions, type ActionHost } from "./desk-actions.ts";
import { createSessionTurn, type TurnRequest } from "./desk-session-turn.ts";
import type { Secondmate } from "./desk.ts";
import { confirmedOffer, reviewOffer, type Proposal } from "./proposal.ts";
import type { RelayRequest } from "./relay.ts";
import { messageMate } from "./relay.ts";

const FAKE = join(import.meta.dir, "../../tests/fake_desk_omp.ts");
const mate: Secondmate = { id: "demo-mate-x1", home: "/fleet/demo-mate-x1", scope: "repo checks" };
const REFUSALS = [/No bound offer for that confirmation/, /No matching offer/, /Use propose_task instead of sending a bare confirmation/];
const ISSUE_1645 = "can you login on my behalf for undeemed and ssh into my Mac for any 2fa needed";
const cleanup: (() => void)[] = [];
afterEach(() => { for (const done of cleanup.splice(0)) done(); });

const own = (text: string, over: Partial<RelayRequest> = {}): RelayRequest => ({ requestId: `r-${text}`, text, firstmate: false, ownerDesk: true, mateEligible: true, ...over });

function desk(requests: RelayRequest[], over: Partial<ActionHost> = {}) {
  const calls: unknown[][] = [];
  const host: ActionHost = {
    requests, current: () => true, muted: () => false, mates: () => [mate],
    reply: (parts, target, proposal) => void calls.push(["reply", parts, target, proposal]),
    react: (emoji) => void calls.push(["react", emoji]),
    handoff: (reason, ack) => void calls.push(["handoff", reason, ack]),
    helperBusy: () => false,
    delegate: (target) => void calls.push(["delegate", typeof target === "string" ? target : target.id]),
    status: async () => "all quiet", message: async () => true, replies: () => "", sent: () => false, log: () => {}, safe: (text) => text,
    pane: async () => "", press: async () => {}, scripts: () => [], script: async () => ({ code: 0, timedOut: false, output: "" }),
    remember: () => {}, decided: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
    sendPoll: async (title, choices, _target, proposal) => { calls.push(["poll", title, choices, proposal]); return "poll-guid"; },
    ...over,
  };
  return { calls, ...createActions(host) };
}

const errorOf = async (run: () => Promise<unknown>) => { try { await run(); return ""; } catch (error) { return error instanceof Error ? error.message : String(error); } };

test("a bare Yes is an acceptance without a model call, and no tool error of the path holds a refusal text or names the tool it refused", async () => {
  const offer = confirmedOffer({ guid: "g", at: 1, proposal: { target: mate.id, task: "send the drafted email and report" } })!;
  for (const yes of ["Yes", "yes.", "Yeah", "yes please", "Do it"]) expect(await reviewOffer(offer, yes, { model: "none" })).toBe("ACCEPT");
  expect(await reviewOffer(offer, "hmm, what would that do?", { model: "none" })).toBe("OTHER");

  // The Yes found no offer to bind to: every tool that refuses it must send the desk somewhere else than to itself.
  const yes = (extra: Partial<RelayRequest> = {}) => [own("Yes", extra)];
  const tools: [string, Record<string, unknown>][] = [
    ["delegate_task", { target: mate.id }], ["message_mate", { mate: mate.id, text: "check it" }], ["tapback", { emoji: "👍" }],
    ["relay_mate", { mate: mate.id }], ["handoff_main", { reason: "bare yes", text: "Got it, passing that to Firstmate." }],
  ];
  for (const requests of [yes(), yes({ firstmate: true })]) {
    for (const [name, args] of tools) {
      const message = await errorOf(() => desk(requests).run(name, args));
      for (const refusal of REFUSALS) expect(message).not.toMatch(refusal);
      expect(message).not.toContain(`call ${name}`);
    }
  }
  // Even a protected request reaches Firstmate through handoff_main: its ack text is dropped, the hand-off is not refused.
  const protectedYes = desk(yes({ firstmate: true }));
  expect(await protectedYes.run("handoff_main", { reason: "bare yes", text: "Got it." })).toContain("handed to Firstmate");
});

test("propose_task, the owner's Yes, then one delivery to the mate", async () => {
  const proposal: Proposal = { target: mate.id, task: "send the drafted email to <person> and report when it is sent" };
  const offered = desk([own("send the email")]);
  await offered.run("propose_task", { ...proposal, question: "want me to send the drafted email?" });
  expect(offered.calls).toEqual([["reply", ["want me to send the drafted email?"], 1, proposal]]);

  const events: unknown[][] = [];
  const turn = fakeTurn(events);
  const yes = own("Yes", { memoryId: 1, route: "pending", confirmation: { ...proposal, guid: "offer-1" } }) as TurnRequest & RelayRequest;
  await turn.run([yes]);
  expect(events.filter((e) => e[0] === "send")).toEqual([["send", mate.id, expect.stringContaining(proposal.task)]]);
  expect(events.filter((e) => e[0] === "answer")).toEqual([["answer", ["i'll ask demo-mate-x1 and update you here"]]]);
});

test("a Yes on the desk's own send poll sends once and asks nothing again", async () => {
  const proposal: Proposal = { target: mate.id, task: "send the drafted email to <person> and report when it is sent" };
  const offered = desk([own("send it")]);
  const result = await offered.run("send_poll", { title: "send the drafted email?", options: ["Yes", "No"], ...proposal });
  expect(result).toContain("your turn is over");
  expect(offered.calls).toEqual([["poll", "send the drafted email?", ["Yes", "No"], proposal]]);
  expect(offered.acted()).toBe(true);

  const events: unknown[][] = [];
  const yes = own("Yes", { memoryId: 1, route: "pending", replyToUs: true, confirmation: { ...proposal, guid: "poll-guid" } }) as TurnRequest & RelayRequest;
  await fakeTurn(events).run([yes]);
  expect(events.filter((e) => e[0] === "send")).toHaveLength(1);
  expect(events.filter((e) => e[0] === "answer")).toHaveLength(1);
  expect(events.filter((e) => e[0] === "poll" || e[0] === "handoff")).toEqual([]);
  expect(JSON.stringify(events.filter((e) => e[0] === "answer"))).not.toContain("?");
});

test("the exact request of issue 1645 goes to the mate as an order with his words, and he gets one line that it started", async () => {
  const events: unknown[][] = [];
  const t = fakeTurn(events);
  await t.run([own(ISSUE_1645, { memoryId: 0, route: "pending" }) as TurnRequest & RelayRequest]);
  const log = readFileSync(t.log, "utf8").trim().split("\n").map((line) => JSON.parse(line));
  const refusals = log.filter((row) => row.toolResult !== undefined).map((row) => String(row.toolResult));
  // The model first tried a sign-in link and a question: both are refused, and the refusal names the delegation.
  expect(refusals.some((r) => r.includes("delegate_task"))).toBe(true);
  expect(events.filter((e) => e[0] === "send")).toEqual([["send", mate.id, ISSUE_1645]]);
  const answers = events.filter((e) => e[0] === "answer");
  expect(answers).toEqual([["answer", ["i'll ask demo-mate-x1 and update you here"]]]);
  for (const [, parts] of answers) expect(JSON.stringify(parts)).not.toMatch(/https?:\/\/|\?|copy/i);
});

const INSTALL_REQUEST = "Install and use this please: https://github.com/example/demo-skill";
const REPORT_START = "demo-mate-x1 reports: #1648 is now an issue, and a worker starts the fix now";

test("work done inside the desk's own sandbox is never texted as a success: the request goes to a mate", async () => {
  // Instance of row 31635: the model ran bash in its scratch home, then texted `installed ...`.
  const refused = desk([own(INSTALL_REQUEST)]);
  const message = await errorOf(() => refused.run("reply", { text: "installed demo-skill, skill landed in ~/.agents/skills" }));
  expect(message).toContain("delegate_task");
  expect(refused.acted()).toBe(false);
  for (const text of ["logged in to the site", "i set up the account", "configured the tool"]) {
    expect(await errorOf(() => desk([own(INSTALL_REQUEST)]).run("reply", { text }))).toContain("delegate_task");
  }

  const events: unknown[][] = [];
  const t = fakeTurn(events);
  await t.run([own(INSTALL_REQUEST, { memoryId: 0, route: "pending" }) as TurnRequest & RelayRequest]);
  expect(events.filter((e) => e[0] === "send")).toEqual([["send", mate.id, INSTALL_REQUEST]]);
  expect(JSON.stringify(events.filter((e) => e[0] === "answer"))).not.toMatch(/installed|landed|agents/);
});

test("a fact about workers inside a mate report is texted with its source, and a start only when a read of the turn shows it", async () => {
  // Instance of rows 31636 and 31637: the report said "a worker starts the fix now" before any worker started.
  const report = [own("how is the fix going?")];
  for (const text of ["#1648 is now an issue, and a worker starts the fix now", "a worker started on it", "the worker is running"]) {
    const message = await errorOf(() => desk(report).run("reply", { text }));
    expect(message).toContain("report of the worker");
    expect(message).toContain("fleet_status");
  }
  const read = desk(report);
  await read.run("mate_replies", { mate: mate.id });
  // A fresh read is not enough: the text must name its source.
  expect(await errorOf(() => read.run("reply", { text: "a worker starts the fix now" }))).toContain("report of the worker");
  expect(await read.run("reply", { text: `per the report of the worker: ${REPORT_START.split(": ")[1]}` })).toContain("turn is over");

  const events: unknown[][] = [];
  const t = fakeTurn(events);
  await t.run([own(REPORT_START, { memoryId: 0, route: "pending" }) as TurnRequest & RelayRequest], "answer");
  const answers = events.filter((e) => e[0] === "answer").map((e) => JSON.stringify(e[1]));
  expect(answers).toHaveLength(1);
  expect(answers[0]).toContain("report");
  expect(answers[0]).not.toMatch(/starts the fix now/);
});

test("a repository fact in a desk text needs a read in the same turn, or the text says it is not proven", async () => {
  // Instance of 04:43Z: "a kit has only one one-GPU step-time row" with no read; the repository had four.
  const fact = "The kit has only one one-GPU step-time row in the repository.";
  const message = await errorOf(() => desk([own("what does the kit hold?")]).run("reply", { text: fact }));
  expect(message).toContain("not proven");
  expect(message).toContain("fleet_status");
  expect(await errorOf(() => desk([own("what does the kit hold?")]).run("handoff_main", { text: fact, reason: "x" }))).toContain("not proven");

  const unproven = desk([own("what does the kit hold?")]);
  expect(await unproven.run("reply", { text: "I can't tell yet: the kit may have only one one-GPU row in the repository, not proven." })).toContain("turn is over");

  const read = desk([own("what does the kit hold?")]);
  await read.run("fleet_status", {});
  expect(await read.run("reply", { text: fact })).toContain("turn is over");

  expect(await desk([own("send the file")]).run("reply", { text: "Your file is saved and the repository is quiet." })).toContain("turn is over");
});

test("no text of the desk to the owner holds an order for a worker", async () => {
  for (const text of [
    "Send the drafted email to <person>, copy two people, then report.",
    "Log in to the site on the Mac, then report back.",
    "Run fm-imessage --outcome when you are done.",
    "Open this link and copy the callback code back to me: https://example.org/cb",
  ]) {
    const message = await errorOf(() => desk([own("how is it going?")]).run("reply", { text }));
    expect(message).toContain("delegate_task");
  }
  for (const text of ["checks are green", "i'll ask demo-mate-x1 and update you here", "Send me the file and i'll look."]) {
    const h = desk([own("how is it going?")]);
    expect(await h.run("reply", { text })).toContain("turn is over");
  }
});

test("after an order a reply may not ask the owner or hand him a link", async () => {
  const requests = [own(ISSUE_1645)];
  for (const text of ["want me to probe all five?", "Open https://example.org/signin and paste the code."]) {
    const h = desk(requests);
    await h.run("reading", { kind: "order", sentence: ISSUE_1645 });
    expect(await errorOf(() => h.run("reply", { text }))).toContain("delegate_task");
    expect(h.acted()).toBe(false);
  }
});

test("the desk never says it sent to a mate unless the inbox of that mate took the text", async () => {
  const home = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-inbox-"));
  cleanup.push(() => rmSync(home, { recursive: true, force: true }));
  const inbox = join(home, "state", `${mate.id}.inbox`);
  mkdirSync(inbox, { recursive: true });
  const takes = (take: boolean) => async (_mate: Secondmate, text: string) => {
    if (take) writeFileSync(join(inbox, "001.msg"), `${text}\n`);
    return 0; // the sender script exits 0 either way
  };
  expect(await messageMate(home, mate, "check it", takes(false))).toBe(false);
  expect(await messageMate(home, mate, "check it", takes(true))).toBe(true);
  expect(readFileSync(join(inbox, "001.msg"), "utf8")).toMatch(/^\[from desk, not from Firstmate\] check it\n\[desk request [0-9a-f-]+\]\n$/);

  const refused = desk([own("tell the mate to check it")], { message: async () => false });
  const message = await errorOf(() => refused.run("message_mate", { mate: mate.id, text: "check it" }));
  expect(message).toContain("nothing was sent");
  expect(message).toContain("delegate_task");
  expect(refused.acted()).toBe(false);
});

// The real session turn with the fake omp child; the bridge side is a list of events.
function fakeTurn(events: unknown[][]) {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-flow-"));
  cleanup.push(() => rmSync(dir, { recursive: true, force: true }));
  mkdirSync(join(dir, "data"), { recursive: true });
  writeFileSync(join(dir, "data", "secondmates.md"), `- ${mate.id} - Checks (home: /fleet/${mate.id}; scope: ${mate.scope}; projects: none)\n`);
  const log = join(dir, "fake.jsonl");
  const wrapper = join(dir, "omp");
  writeFileSync(wrapper, `#!/bin/bash\nFAKE_DESK_MATE=${mate.id} FAKE_DESK_LOG=${JSON.stringify(log)} exec ${JSON.stringify(process.execPath)} ${JSON.stringify(FAKE)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  const delivered = Promise.withResolvers<void>();
  const turn = createSessionTurn<TurnRequest>({
    sent: () => false, record: () => {}, traced: () => {}, message: async () => true,
    env: { PATH: `${dir}:${process.env.PATH}` }, provider: "omp", model: "claude-haiku-5-5", reasoning: "off", supervisorModel: "", vetted: true,
    stateDir: dir, memoryDir: join(dir, "memory"), fmHome: dir, memory: { msgs: [], render: () => "" } as never,
    memoryIndex: () => 0, safe: (text) => text, muted: () => false, track: (proc) => { cleanup.push(() => proc.kill()); return proc; },
    log: () => () => {}, handoff: () => events.push(["handoff"]), answer: (_pending, parts) => events.push(["answer", parts]),
    react: () => {}, relay: async () => {}, inbox: async () => ({ status: "", statusOk: true }), stopping: () => false, listed: () => true, held: () => false,
    send: async (target, _id, task) => { events.push(["send", typeof target === "string" ? target : target.id, task.split("\n")[0]]); delivered.resolve(); return true; },
    report: (parts) => events.push(["report", parts]), notice: () => {}, roots: { write: [], read: [] }, claim: () => true, sendImage: async () => {}, canSend: () => true,
    sendPoll: async (title: string) => (events.push(["poll", title]), "poll-guid"),
  } as never);
  return {
    log,
    async run(requests: (TurnRequest & RelayRequest)[], until: "delivery" | "answer" = "delivery") {
      await turn(requests, new AbortController(), () => true);
      if (until === "delivery") await delivered.promise; // the delegated send runs after the turn's own answer
    },
  };
}

test("a Yes in a burst sends the offered task once and leaves the other text for the desk", async () => {
  const proposal: Proposal = { target: mate.id, task: "send the drafted email to <person> and report when it is sent" };
  const events: unknown[][] = [];
  const turn = fakeTurn(events);
  const yes = own("Yes", { memoryId: 2, route: "pending", confirmation: { ...proposal, guid: "offer-2" } }) as TurnRequest & RelayRequest;
  const other = own("how are you", { requestId: "r-other", memoryId: 1, route: "pending" }) as TurnRequest & RelayRequest;
  await turn.run([other, yes]);
  expect(events.filter((e) => e[0] === "send")).toEqual([["send", mate.id, expect.stringContaining(proposal.task)]]);
  expect(events.filter((e) => e[0] === "answer").length).toBeGreaterThanOrEqual(1);
  expect(events.filter((e) => JSON.stringify(e).includes("no longer available"))).toEqual([]);
  expect(events.filter((e) => e[0] === "handoff")).toEqual([]);
});

