import { afterEach, expect, test } from "bun:test";
import { appendFileSync, chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { InstagramThreadAgent } from "./instagram-thread-agent.ts";

const dirs: string[] = [];
const agents: InstagramThreadAgent[] = [];
const make = () => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "instagram-agent-"));
  dirs.push(dir);
  const bin = join(dir, "bin");
  const state = join(dir, "state");
  mkdirSync(bin, { recursive: true });
  mkdirSync(state, { recursive: true });
  const messages = join(dir, "messages.jsonl");
  const sent = join(dir, "sent.jsonl");
  writeFileSync(messages, "");
  writeFileSync(sent, "");
  const memo = join(bin, "memo");
  const model = join(bin, "model");
  const reply = join(bin, "reply");
  for (const file of [memo, model, reply]) writeFileSync(file, "");
  writeFileSync(memo, `#!/bin/sh\nprintf '%s\\n' "$*" >> ${JSON.stringify(join(dir, "memo.log"))}\n`);
  writeFileSync(model, `#!/bin/sh\ncat >/dev/null\nprintf '%s\\n' '{"kind":"reply","answer":"I got the reel."}'\n`);
  writeFileSync(reply, `#!/bin/sh\nprintf '%s|%s\\n' "$INSTAGRAM_DM_ACTOR" "$*" >> ${JSON.stringify(join(dir, "reply.log"))}\n`);
  for (const file of [memo, model, reply]) chmodSync(file, 0o755);
  return { dir, state, messages, sent, memo, model, reply };
};

afterEach(async () => {
  for (const agent of agents.splice(0)) await agent.stop();
  for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

const waitFor = async (condition: () => boolean) => {
  const deadline = Date.now() + 1_000;
  while (!condition() && Date.now() < deadline) await Bun.sleep(5);
  expect(condition()).toBe(true);
};

async function assertAskAndDmOrder(order: string[]) {
  const h = make();
  const agent = new InstagramThreadAgent({ state: h.state, messages: h.messages, sent: h.sent, stopFile: join(h.state, "stop"), memo: h.memo, reply: [h.reply], model: "fake", modelCmd: [h.model], quietMs: 5, reelQuietMs: 5 });
  agents.push(agent);
  for (const kind of order) {
    if (kind === "ask") appendFileSync(join(h.state, "inbox.jsonl"), JSON.stringify({ command: "ask", text: "summarize the thread" }) + "\n");
    else appendFileSync(h.messages, JSON.stringify({ at: Date.now() / 1000, thread: "T", id: `m-${kind}`, text: "hello" }) + "\n");
    agent.tick();
  }
  await waitFor(() => existsSync(join(h.dir, "reply.log")) && existsSync(join(h.state, "outbox.jsonl")) && readFileSync(join(h.state, "outbox.jsonl"), "utf8").includes('"command":"reply"'));
  const replies = readFileSync(join(h.dir, "reply.log"), "utf8");
  expect(replies).toContain("agent|--thread T -- I got the reel.");
  const outbox = readFileSync(join(h.state, "outbox.jsonl"), "utf8");
  expect(outbox).toContain('"command":"answer"');
  expect(outbox).not.toContain('"command":"reply","thread":"firstmate"');
}

test("keeps first-mate asks separate when the ask arrives first", async () => {
  await assertAskAndDmOrder(["ask", "dm"]);
});

test("keeps first-mate asks separate when the DM arrives first", async () => {
  await assertAskAndDmOrder(["dm", "ask"]);
});
test("chains OptMem notes after startup initialization", async () => {
  const h = make();
  writeFileSync(h.memo, `#!/bin/sh
log=${JSON.stringify(join(h.dir, "memo.log"))}
if [ "$1" = init ]; then
  printf '%s\\n' init >> "$log"
  : > ${JSON.stringify(join(h.dir, "init-started"))}
  while [ ! -f ${JSON.stringify(join(h.dir, "release"))} ]; do sleep 0.01; done
  printf '%s\\n' init-done >> "$log"
else
  printf '%s\\n' "$1" >> "$log"
fi
`);
  chmodSync(h.memo, 0o755);
  const agent = new InstagramThreadAgent({ state: h.state, messages: h.messages, sent: h.sent, stopFile: join(h.state, "stop"), memo: h.memo, reply: [h.reply], model: "fake", modelCmd: [h.model], quietMs: 5, reelQuietMs: 5 });
  agents.push(agent);
  await waitFor(() => existsSync(join(h.dir, "init-started")));
  appendFileSync(h.messages, JSON.stringify({ at: Date.now() / 1000, thread: "T", id: "startup-race", text: "hello" }) + "\n");
  agent.tick();
  writeFileSync(join(h.dir, "release"), "ok");
  await waitFor(() => readFileSync(join(h.dir, "memo.log"), "utf8").includes("note"));
  await agent.stop();
  const memoCalls = readFileSync(join(h.dir, "memo.log"), "utf8").split("\n").filter(Boolean);
  expect(memoCalls).toEqual(expect.arrayContaining(["init", "init-done", "note"]));
  expect(memoCalls.indexOf("note")).toBeGreaterThan(memoCalls.indexOf("init-done"));
});


test("writes first-mate note commands to OptMem", async () => {
  const h = make();
  const agent = new InstagramThreadAgent({ state: h.state, messages: h.messages, sent: h.sent, stopFile: join(h.state, "stop"), memo: h.memo, reply: [h.reply], model: "fake", modelCmd: [h.model], quietMs: 5, reelQuietMs: 5 });
  agents.push(agent);
  appendFileSync(join(h.state, "inbox.jsonl"), JSON.stringify({ command: "note", text: "remember this" }) + "\n");
  agent.tick();
  await agent.stop();
  expect(readFileSync(join(h.dir, "memo.log"), "utf8")).toContain("firstmate note: remember this");
});


test("reads a fake DM log, records OptMem notes, and sends one bounded reply", async () => {
  const h = make();
  const agent = new InstagramThreadAgent({ state: h.state, messages: h.messages, sent: h.sent, stopFile: join(h.state, "stop"), memo: h.memo, reply: [h.reply], model: "fake", modelCmd: [h.model], quietMs: 5, reelQuietMs: 5 });
  agents.push(agent);
  appendFileSync(h.messages, JSON.stringify({ at: Date.now() / 1000, thread: "T", id: "m1", url: "https://instagram.com/reel/X/" }) + "\n");
  agent.tick();
  await waitFor(() => existsSync(join(h.dir, "reply.log")));
  const replies = readFileSync(join(h.dir, "reply.log"), "utf8");
  expect(replies).toContain("agent|--thread T -- I got the reel.");
  expect(readFileSync(join(h.dir, "memo.log"), "utf8")).toContain("DM thread=T");
});

test("processes a message written during a restart with saved offsets", async () => {
  const h = make();
  const first = new InstagramThreadAgent({ state: h.state, messages: h.messages, sent: h.sent, stopFile: join(h.state, "stop"), memo: h.memo, reply: [h.reply], model: "fake", modelCmd: [h.model], quietMs: 5, reelQuietMs: 5 });
  agents.push(first);
  await first.stop();
  appendFileSync(h.messages, JSON.stringify({ at: Date.now() / 1000 - 10, thread: "T", id: "m-restart", text: "hello after restart" }) + "\n");

  const second = new InstagramThreadAgent({ state: h.state, messages: h.messages, sent: h.sent, stopFile: join(h.state, "stop"), memo: h.memo, reply: [h.reply], model: "fake", modelCmd: [h.model], quietMs: 5, reelQuietMs: 5 });
  agents.push(second);
  second.tick();
  await waitFor(() => existsSync(join(h.dir, "reply.log")));
  expect(readFileSync(join(h.dir, "reply.log"), "utf8")).toBe("agent|--thread T -- I got the reel.\n");
});

test("recovers OptMem handover paths before the model turn", async () => {
  const h = make();
  writeFileSync(h.memo, `#!/bin/sh
printf '%s|%s\\n' "$1" "$*" >> ${JSON.stringify(join(h.dir, "memo.log"))}
if [ "$1" = wake ]; then
  printf '%s\\n' 'memory #9: old context' 'You are awake.' 'Compress memories #0-1' 'old fact only' 'Run: /nix/store/optmem/bin/memo nap 0-1'
fi
`);
  const modelInput = join(h.dir, "model-input.log");
  writeFileSync(h.model, `#!/bin/sh
input=$(cat); printf '%s\\n' "$input" >> ${JSON.stringify(modelInput)}
case "$input" in *Summarize*) printf '%s\\n' 'lasting fact';; *) printf '%s\\n' '{"kind":"reply","answer":"I got the reel."}';; esac
`);
  for (const file of [h.memo, h.model]) chmodSync(file, 0o755);
  const agent = new InstagramThreadAgent({ state: h.state, messages: h.messages, sent: h.sent, stopFile: join(h.state, "stop"), memo: h.memo, reply: [h.reply], model: "fake", modelCmd: [h.model], quietMs: 5, reelQuietMs: 5 });
  agents.push(agent);
  appendFileSync(h.messages, JSON.stringify({ at: Date.now() / 1000, thread: "T", id: "nap", text: "hello" }) + "\n");
  agent.tick();
  await waitFor(() => existsSync(join(h.dir, "reply.log")));
  expect(readFileSync(join(h.dir, "memo.log"), "utf8")).toContain("nap|nap 0-1 lasting fact");
  expect(readFileSync(modelInput, "utf8")).not.toContain("Run: /nix/store/optmem/bin/memo nap");
});
test("stop flag blocks a pending thread and mailbox directives are recorded", async () => {
  const h = make();
  writeFileSync(join(h.state, "stop"), "halted");
  writeFileSync(join(h.state, "inbox.jsonl"), JSON.stringify({ command: "say", text: "wait for me" }) + "\n");
  const agent = new InstagramThreadAgent({ state: h.state, messages: h.messages, sent: h.sent, stopFile: join(h.state, "stop"), memo: h.memo, reply: [h.reply], model: "fake", modelCmd: [h.model], quietMs: 5, reelQuietMs: 5 });
  agents.push(agent);
  appendFileSync(h.messages, JSON.stringify({ at: Date.now() / 1000, thread: "T", id: "m1", text: "hello" }) + "\n");
  agent.tick();
  expect(existsSync(join(h.dir, "reply.log")) ? readFileSync(join(h.dir, "reply.log"), "utf8") : "").toBe("");
  expect(readFileSync(join(h.state, "outbox.jsonl"), "utf8")).toContain("received");
});
