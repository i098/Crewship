// A fake `omp --mode rpc` child for the desk session tests. Each prompt runs one script, chosen by a token
// in the owner's texts: TAPBACK, RELAY <mate>, HANDOFF, READING <kind> <sentence> (reading, then handoff_main), STATUS, CRASH, COMPACT (also compacts before a PLAIN answer), DELEGATE <target> (delegate_task), WRITEFILE <path> (write_file, then delegate_task firstmate), SLOW, PLAIN (answers in words, then uses reply when reminded), STUBBORN (answers in words even when reminded), ERRORWORDS (words, then the prompt ends in error), ERRORRETRY (words, then the reminder turn ends in error), NARRATE (words, then fleet_status, then an empty final message); else one plain reply.
// The text of issue 1645 (login on my behalf for undeemed) replays the failing model: order reading, a refused sign-in reply, then delegate_task.
// MESSAGE <mate> sends the mate a text with message_mate, then replies.
// $FAKE_DESK_LOG gets one JSON line per start ({argv}) and per prompt ({prompt}).
import { appendFileSync } from "node:fs";

type Frame = { type?: string; id?: string; message?: string; result?: { content?: { text?: string }[] } };

const record = (entry: object) => { if (process.env.FAKE_DESK_LOG) appendFileSync(process.env.FAKE_DESK_LOG, `${JSON.stringify(entry)}\n`); };
const send = (frame: object) => process.stdout.write(`${JSON.stringify(frame)}\n`);
const results = new Map<string, (frame: Frame) => void>();
let aborted: (() => void) | undefined;
let calls = 0;
let turn = Promise.resolve();

async function call(toolName: string, args: Record<string, unknown>): Promise<string> {
  const id = `t${++calls}`;
  const { promise, resolve } = Promise.withResolvers<Frame>();
  results.set(id, resolve);
  send({ type: "host_tool_call", id, toolName, arguments: args });
  const text = (await promise).result?.content?.[0]?.text ?? "";
  record({ toolName, toolResult: text });
  return text;
}

let stubborn = "";
let retryError = false;
let narrate = false;
let said = "";

function say(text: string) {
  said = text;
  send({ type: "message_end", message: { role: "assistant", content: [{ type: "text", text }] } });
}

const reminded = (message: string) => message.includes("without an action tool") || message.includes("Your reply was refused");
const compacted = { type: "auto_compaction_end", result: {}, aborted: false };

// First match wins; a script may return the prompt's end status.
const scripts: [hit: (texts: string, message: string) => boolean, run: (texts: string) => Promise<string | void>][] = [
  [(t) => t.includes("SLOW"), async () => {
    const { promise, resolve } = Promise.withResolvers<void>();
    aborted = resolve;
    await promise;
    return "aborted";
  }],
  [(t) => t.includes("TAPBACK"), () => call("tapback", { emoji: "❤️" })],
  [(_, m) => retryError && reminded(m), async () => "error"],
  [(t) => t.includes("ERRORWORDS") || t.includes("ERRORRETRY"), async (t) => {
    retryError = t.includes("ERRORRETRY");
    say("Earlier words.");
    if (t.includes("ERRORWORDS")) return "error";
  }],
  [(t, m) => t.includes("STUBBORN") || (!!stubborn && reminded(m)), async (t) => {
    if (t.includes("STUBBORN")) stubborn = t.includes("STATUSLINE") ? "working: cf-x on tests" : "Stubborn words."; // a reminder has no owner text
    say(stubborn);
  }],
  [(t, m) => t.includes("PLAIN") && !reminded(m), async (t) => {
    if (t.includes("COMPACT")) send(compacted);
    say("Plain words.");
  }],
  [(t) => /READING (\w+) (.+)/.test(t), async (t) => {
    const [, kind, sentence] = /READING (\w+) (.+)/.exec(t)!;
    const result = await call("reading", { kind, ...(kind === "choice" ? { option: sentence } : {}), sentence });
    await call("handoff_main", { reason: result });
  }],
  [(t) => t.includes("HANDOFF"), () => call("handoff_main", { reason: "fake handoff" })],
  [(t) => t.includes("Never give time estimates"), () => call("handoff_main", { text: "Got it, passing that to Firstmate." })],
  [(t, m) => /WRITESTUB (\S+)/.test(t) && !reminded(m), async (t) => {
    await call("write_file", { path: /WRITESTUB (\S+)/.exec(t)![1], content: "x" });
    stubborn = "working: cf-x on tests";
    say(stubborn);
  }],
  [(t) => /WRITEFILE (\S+)/.test(t), async (t) => {
    await call("write_file", { path: /WRITEFILE (\S+)/.exec(t)![1], content: "x" });
    return call("delegate_task", { target: "firstmate" });
  }],
  // The failing model of 2026-12-06: an order read, then a sign-in link and a question to the owner; it obeys the refusal and delegates (FAKE_DESK_MATE).
  [(t) => t.includes("login on my behalf for undeemed"), async (t) => {
    await call("reading", { kind: "order", sentence: /(can you login[^\n]*needed)/.exec(t)![1] });
    await call("reply", { text: "Open https://example.org/signin and copy the callback code. Want me to probe all five?" });
    await call("delegate_task", { target: process.env.FAKE_DESK_MATE ?? "firstmate" });
  }],
  // Row 31635: work done in the scratch home, texted as a success; the refusal sends the model to delegate_task.
  [(t) => t.includes("Install and use this please"), async () => {
    await call("reading", { kind: "order", sentence: "Install and use this please" });
    await call("reply", { text: "installed demo-skill, skill landed in ~/.agents/skills" });
    await call("delegate_task", { target: process.env.FAKE_DESK_MATE ?? "firstmate" });
  }],
  // Rows 31636 and 31637: a mate report passed on as the desk's own fact; the refusal names the source rule, then the model quotes its source.
  [(t) => t.includes("a worker starts the fix now"), async () => {
    await call("reading", { kind: "talk", sentence: "a worker starts the fix now" });
    await call("reply", { text: "#1648 is now an issue, and a worker starts the fix now" });
    await call("fleet_status", {});
    await call("reply", { text: "per the report of the worker, #1648 is now an issue; i can't see a worker run yet" });
  }],
  [(t) => /DELEGATE (\S+)/.test(t), (t) => call("delegate_task", { target: /DELEGATE (\S+)/.exec(t)![1] })],
  [(t) => /RELAY (\S+)/.test(t), (t) => call("relay_mate", { mate: /RELAY (\S+)/.exec(t)![1] })],
  [(t) => /MESSAGE (\S+)/.test(t), async (t) => {
    await call("message_mate", { mate: /MESSAGE (\S+)/.exec(t)![1], text: "Please check the footer." });
    await call("reply", { text: "Asked." });
  }],
  [(t, m) => t.includes("NARRATE") || (narrate && reminded(m)), async () => {
    narrate = true;
    say("Let me check the fleet.");
    await call("fleet_status", {});
    said = "";
  }],
  [(t) => t.includes("STATUS"), async () => { await call("reply", { text: await call("fleet_status", {}) }); }],
  [() => true, async (t) => {
    if (t.includes("COMPACT")) send(compacted);
    await call("reply", { text: "Fake desk reply." });
  }],
];

async function prompt(id: string, message: string) {
  record({ prompt: message });
  said = "";
  send({ type: "response", id, command: "prompt", success: true });
  // Only the owner's texts choose the script, not the chat view that comes before them.
  const texts = message.slice(Math.max(0, message.lastIndexOf("The owner's new texts")));
  if (texts.includes("CRASH")) process.exit(1);
  const [, run] = scripts.find(([hit]) => hit(texts, message))!;
  const status = (await run(texts)) || "completed";
  send({ type: "message_end", message: { role: "assistant", content: said ? [{ type: "text", text: said }] : [], usage: { input: 90000, output: 10 } } });
  send({ type: "prompt_result", id, status, sessionSettled: true });
}

record({ argv: process.argv.slice(2), instant: process.env.FM_DESK_INCEPTION_INSTANT, keys: Object.keys(process.env).filter((k) => /API_KEY|ANTHROPIC_/.test(k)) }); // names only, never values
send({ type: "ready", protocolVersion: 1 });
for await (const line of console) {
  let frame: Frame;
  try { frame = JSON.parse(line); } catch { continue; }
  if (frame.type === "set_host_tools") send({ type: "response", id: frame.id, command: "set_host_tools", success: true, data: { toolNames: [] } });
  else if (frame.type === "host_tool_result" && frame.id) { results.get(frame.id)?.(frame); results.delete(frame.id); }
  else if (frame.type === "abort") { aborted?.(); aborted = undefined; if (frame.id) send({ type: "response", id: frame.id, command: "abort", success: true }); }
  else if (frame.type === "prompt" && frame.id) { const { id, message } = frame; turn = turn.then(() => prompt(id, String(message ?? ""))); }
}
process.exit(0);
