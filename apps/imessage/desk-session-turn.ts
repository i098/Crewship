// One turn of the desk's long chat: the bridge's checks, the child's start, and the prompt it gets.
// The bridge passes its effects in (SessionHost); a turn that ends with no action gets one reminder, then its words go out as the reply or the text goes to Firstmate.
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { ACK_GUID_PREFIX, createActions, HOST_TOOLS, sessionPrompt, TASK_GUID_PREFIX, turnMessage, type ActionHost, type Reading } from "./desk-actions.ts";
import { oldNotes } from "./desk-fresh.ts";
import { createDelegator, WAIT_MS } from "./desk-delegate.ts";
import { createHelper, spawnHelper, type HelperKind } from "./desk-helper.ts";
import { DeskSession, sessionConfig, type PromptResult, type ToolRunner } from "./desk-session.ts";
import { sandboxed } from "./desk-sandbox.ts";
import { mateStatusLines, modelArg, secondmates, writeDeskSecrets, type Secondmate } from "./desk.ts";
import type { Memory } from "./memory.ts";
import { deskMayAct, mateMessageEvent, type RelayRequest } from "./relay.ts";
import type { Proposal } from "./proposal.ts";

export { ACK_GUID_PREFIX, TASK_GUID_PREFIX };

type SessionEnv = Record<string, string | undefined>;


// The ack, when given, is queued before the slow handoff so the owner is not left waiting; it is a plain desk text with no task behind it.
function handoffWithAck<R extends TurnRequest>(host: SessionHost<R>, pending: R[], reason: string, ack?: { parts: string[]; target: number }) {
  if (reason) host.log("desk handoff")(reason);
  if (ack) {
    try { host.report(ack.parts, `${ACK_GUID_PREFIX}${crypto.randomUUID()}`, pending[ack.target - 1]!); }
    catch (err) { host.log("desk ack")(`ack not queued: ${err instanceof Error ? err.message : err}`); }
  }
  host.handoff(pending);
}

export type TurnRequest = RelayRequest & { memoryId: number; route: string };

type TurnParts<R extends TurnRequest> = { pending: R[]; current: () => boolean; actions: { run: ToolRunner; acted(): boolean } };

export type SessionHost<R extends TurnRequest> = {
  env: SessionEnv;
  provider: string;
  model: string;
  reasoning: string;
  supervisorModel: string;
  vetted: boolean;
  stateDir: string;
  memoryDir: string;
  fmHome: string;
  memory: Pick<Memory, "msgs" | "render">;
  memoryIndex(request: R): number;
  safe: ((text: string) => string) | undefined; // the redacting text filter; none means the desk may not act
  muted(): boolean;
  track<T extends Bun.Subprocess>(proc: T): T;
  log(what: string): (error: unknown) => void;
  handoff(pending: R[]): void;
  answer(pending: R[], parts: string[], target: R, delegated?: true, proposal?: Proposal): void; // delegated: a background task already holds the text, so a lost ack must not hand it off again
  react(pending: R[], emoji: string): void;
  relay(items: R[], mate: Secondmate, current: () => boolean): Promise<void>;
  inbox(): Promise<{ status: string; statusOk: boolean }>;
  stopping(): boolean;
  listed(mate: Secondmate): boolean; // the mate is still in the routing table
  held(mate: Secondmate, id: string): boolean; // the mate's inbox holds the task marked with `id`
  send(target: Secondmate | "firstmate", id: string, text: string, requests: string[]): Promise<boolean>; // true when the target's inbox took a background task; requests: the owner texts it answers
  message(mate: Secondmate, text: string): Promise<boolean>; // the desk's own text to a mate; true when the mate's inbox took it
  traced(origin: R, event: string): void; // one desk-log line for the desk's own successful message_mate text
  sent(key: string | undefined, text: string): boolean; // sender log of texts to the owner (sender-log.ts)
  record(key: string | undefined, text: string): void;
  sendPoll(title: string, choices: string[], origin: R, proposal?: Proposal): Promise<string>;
  pollResults(origin: R): Promise<string>;
  report(parts: string[], guid: string, origin: R): void; // a text queued on the chat of the request: a background task's answer, or the ack of a handoff
  decided(origin: R, reading: Reading): void; // one desk-log line per reading of the owner's text
  notice(origin: R | undefined, mate: Secondmate, texts: readonly string[], fromDesk?: boolean): void; // the fixed "Sent to" line: direct chat only, never rewritten; fromDesk marks a message_mate line
  sendImage(bytes: Uint8Array, name: string, origin: R): Promise<void>; // queues an image on the chat of the request, owned by no request
} & Pick<ActionHost, "pane" | "press" | "scripts" | "script" | "remember" | "roots" | "claim" | "canSend">;

// The newest status lines of a mate: where a marked reply returns to the desk's home.
function readStatusTail(home: string, id: string) {
  try { return readFileSync(`${home}/state/${id}.status`, "utf8").trimEnd().split("\n").slice(-5).map((l) => l.slice(0, 300)).join("\n"); } catch { return ""; }
}

// omp wants provider/model-id for the compaction key.
const thresholdKeyOf = (provider: string, model: string) => `${provider === "inception" ? "inception" : "anthropic"}/${model}`;

const RETRY_MESSAGE = "You ended your turn without an action tool. Send your answer to the owner with the reply tool now (or use another action tool).";

// What the session already has: its own desk replies and this burst's texts. A background task's answer is news to it.
const seenInTurn = (m: { kind: string; requestId?: string }, ids: Set<string>) =>
  (m.kind === "desk" && !m.requestId?.startsWith(`outbox-text-${TASK_GUID_PREFIX}`)) || (!!m.requestId && ids.has(m.requestId));

// The key name a provider reads: omp and anthropic share the Anthropic trio, any other provider reads <PROVIDER>_API_KEY.
const keysOf = (provider: string) => provider === "omp" || provider === "anthropic" ? ["ANTHROPIC_API_KEY", "ANTHROPIC_OAUTH_TOKEN", "ANTHROPIC_BASE_URL"]
  : [`${provider.toUpperCase().replace(/[^A-Z0-9]/g, "_")}_API_KEY`];

function childEnv(env: SessionEnv, provider: string): SessionEnv {
  const keys = keysOf(provider);
  return Object.fromEntries(["HOME", "USER", "LANG", "TMPDIR", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "PI_CODING_AGENT_DIR", "OMP_PROFILE", "FM_HOME", "FAKE_DIR", "PATH", ...keys]
    .map((key) => [key, env[key]]));
}

function startSession<R extends TurnRequest>(host: SessionHost<R>): DeskSession {
  const { env } = host;
  const dir = `${host.stateDir}/desk-session`;
  const inception = host.provider === "inception";
  const model = modelArg(host.provider, host.model); // as the one-shot desk: omp resolves a bare id's provider
  const instant = inception && host.reasoning === "instant"; // an env hook sends instant; omp's --thinking has no such level
  const cwd = `${dir}/cwd`; // empty cwd: no project context files load
  rmSync(cwd, { recursive: true, force: true });
  mkdirSync(cwd, { recursive: true, mode: 0o700 });
  writeDeskSecrets(cwd, env);
  const config = `${cwd}/session-config.json`;
  writeFileSync(config, sessionConfig(thresholdKeyOf(host.provider, host.model), HOST_TOOLS), { mode: 0o600 });
  const run = sandboxed(env, ["omp", "--mode", "rpc", "--no-ui", "--no-extensions", "-e", `${import.meta.dir}/zoom.ts`,
    "--tools=read,grep,glob,bash,zoom", "--config", `${import.meta.dir}/desk-tools.yml`, "--config", config, "--approval-mode=write",
    "--no-skills", "--no-rules", "--no-context-files", "--no-title", `--thinking=${instant ? "off" : host.reasoning}`, "--model", model,
    "--session-dir", `${dir}/sessions`, "--continue", "--system-prompt", sessionPrompt(env.FM_IMESSAGE_OWNER_NAME || "the owner", host.model, host.supervisorModel)],
    { ...childEnv(env, host.provider), FM_DESK_MEMORY: host.memoryDir, FM_DESK_SESSION: "1", FM_DESK_INCEPTION_INSTANT: instant ? "1" : undefined, OMP_SKIP_SETUP: "1" }, { cwd });
  return new DeskSession({ argv: run.argv, cwd, sessionDir: `${dir}/sessions`, model, tools: HOST_TOOLS, track: host.track, log: host.log("desk session"), env: run.env });
}

// The desk's helper (desk-helper.ts): the desk model and environment, one run at a time, each step in the log.
function createDeskHelper<R extends TurnRequest>(host: SessionHost<R>) {
  const inception = host.provider === "inception";
  const instant = inception && host.reasoning === "instant";
  const log = host.log("desk helper");
  const helper = createHelper((task, kind) => spawnHelper({
    model: modelArg(host.provider, host.model), reasoning: instant ? "off" : host.reasoning, thresholdKey: thresholdKeyOf(host.provider, host.model),
    owner: host.env.FM_IMESSAGE_OWNER_NAME || "the owner", dir: `${host.stateDir}/desk-helper`, track: host.track,
    env: { ...childEnv(host.env, host.provider), FM_DESK_INCEPTION_INSTANT: instant ? "1" : undefined }, bridgeEnv: host.env, kind,
  }, task));
  return {
    busy: helper.busy,
    async run(text: string, kind: HelperKind) {
      log(`started (${kind})`);
      const answer = await helper.run(text, kind);
      log(answer === undefined ? "failed; handing the ask to Firstmate" : "answered");
      return answer;
    },
  };
}

export function sessionMayAct(pending: readonly RelayRequest[], { vetted, muted, safe }: Pick<SessionHost<TurnRequest>, "vetted" | "muted" | "safe">) {
  return vetted && !muted() && !!safe && deskMayAct(pending) && pending.every((r) => safe(r.text) === r.text);
}

export function createSessionTurn<R extends TurnRequest>(host: SessionHost<R>) {
  const seenPath = `${host.stateDir}/desk-session.seen`; // memory messages the session has been shown, as a count
  let child: DeskSession | undefined;
  const helper = createDeskHelper(host);
  const delegate = createDelegator<R>({
    helper: helper.run,
    answerDir: `${host.stateDir}/desk-tasks`, waitMs: WAIT_MS, pollMs: 500,
    stopping: host.stopping, muted: host.muted, log: host.log("desk task"), safe: (text) => host.safe!(text), // a turn runs only with the filter
    listed: host.listed, held: host.held, send: host.send, report: host.report,
  });
  const session = () => (child ??= startSession(host));

  const seen = (): number => {
    try { return Number(readFileSync(seenPath, "utf8")) || 0; } catch { return 0; }
  };

  function missedLines(ids: Set<string>, last: number, safe: (text: string) => string) {
    return host.memory.msgs.slice(Math.min(seen(), last + 1), last + 1)
      .filter((m) => !seenInTurn(m, ids))
      .map(({ kind, text }) => ({ kind, text: kind === "supervisor" ? text : safe(text) })); // Firstmate's own reports are never masked
  }

  // The prompt of one turn: the memory view for a new or compacted session, else what the session missed, then the burst.
  function message(pending: R[], original: string[], safe: (text: string) => string, seed: boolean) {
    const indexes = pending.map((r) => host.memoryIndex(r));
    const last = Math.max(...indexes);
    const missed = seed ? [] : missedLines(new Set(pending.map((r) => r.requestId)), last, safe);
    writeFileSync(seenPath, String(last + 1));
    const from = Math.min(...indexes);
    return turnMessage({ view: seed ? host.memory.render(from) : undefined, notes: seed ? oldNotes(host.memory.msgs, from) : undefined, missed, burst: original });
  }

  // The session reads, then ends in one bridge-checked action. No action hands the burst to Firstmate.
  return async function runSessionTurn(pending: R[], controller: AbortController, current: () => boolean) {
    if (!current()) return;
    if (!sessionMayAct(pending, host)) return host.handoff(pending);
    const safe = host.safe!;
    const mates = secondmates(host.fmHome);
    // His Yes on a live offer (typed or a thread reply, to an offer reply or to an offer poll) executes the offered task once, with no model turn; the other texts of the burst still get one.
    const selected = pending.find((r) => r.ownerDesk && r.confirmation);
    if (selected?.confirmation) {
      const { target, task, guid } = selected.confirmation;
      const mate = target === "firstmate" ? target : mates.find((m) => m.id === target && host.listed(m));
      let answer = "that offer is no longer available, nothing sent";
      if (mate && safe(task) === task
        && host.claim("msg", selected.requestId, "desk") && host.claim("act", `confirmed-offer\n${guid}`, "desk")) {
        answer = `i'll ask ${target} and update you here`;
        host.answer([selected], [answer], selected, true);
        delegate(mate, task, selected, [selected.requestId], (ok) => {
          if (!ok) host.report([`couldn't verify delivery to ${target}, i won't resend it`], `${TASK_GUID_PREFIX}${crypto.randomUUID()}`, selected);
        });
      } else if (current()) host.answer([selected], [answer], selected, true);
      pending = pending.filter((r) => r !== selected);
      if (!pending.length || !current()) return;
    }
    const original = pending.map((r) => r.text);
    const actions = createActions({
      requests: pending, current, muted: host.muted, mates: () => mates, safe, sent: host.sent, log: host.record,
      pane: host.pane, press: host.press, scripts: host.scripts, script: host.script, remember: host.remember,
      decided: (reading) => host.decided(pending.at(-1)!, reading),
      roots: host.roots, claim: host.claim, canSend: host.canSend, sendImage: (bytes, name, target) => host.sendImage(bytes, name, pending[target - 1]!),
      message: async (mate, text) => {
        const sent = await host.message(mate, text);
        if (sent) {
          host.traced(pending.at(-1)!, mateMessageEvent(mate, safe(text)));
          host.notice(pending.at(-1), mate, [text], true);
        }
        return sent;
      },
      replies: (mate) => safe(readStatusTail(host.fmHome, mate.id)),
      reply: (parts, target, proposal) => host.answer(pending, parts, pending[target - 1], undefined, proposal),
      sendPoll: (title, choices, target, proposal) => host.sendPoll(title, choices, pending[target - 1]!, proposal),
      pollResults: () => host.pollResults(pending.at(-1)!),
      react: (emoji) => host.react(pending, emoji),
      relay: async (mate) => {
        const items = pending.filter((r) => r.route === "pending");
        await host.relay(items, mate, current);
        return items.every((r) => r.route === "done");
      },
      handoff: (reason, ack) => handoffWithAck(host, pending, reason, ack),
      helperBusy: helper.busy,
      delegate: async (mate, target) => {
        // The bridge's own ack says one line that the work started, and a failed delivery is reported later.
        const ids = pending.map((r) => r.requestId);
        if (!ids.every((id) => host.claim("msg", id, "desk")) || !host.claim("act", `${ids.join(",")}\ndelegate_task`, "desk")) {
          host.answer(pending, ["i already tried that handoff, i won't send a second copy"], pending[target - 1], true);
          return;
        }
        const origin = pending[target - 1];
        const name = typeof mate === "string" ? mate : mate.id;
        host.answer(pending, [name.startsWith("helper:") ? "i'm checking" : `i'll ask ${name} and update you here`], origin, true);
        delegate(mate, original.join("\n"), origin, ids, (ok) => {
          if (!ok) host.report([`couldn't verify delivery to ${name}, i won't resend it`], `${TASK_GUID_PREFIX}${crypto.randomUUID()}`, origin);
        });
      },
      status: async () => {
        const inbox = await host.inbox();
        if (!inbox.statusOk) throw new Error("fleet status is unavailable; call handoff_main");
        const roster = mates.map(({ id, scope }) => `mate ${id}: ${scope}`).join("\n"); // the only place the session learns the mate ids
        return safe(`${inbox.status}\n${roster}\n${mateStatusLines(host.fmHome, mates)}`);
      },
    });
    const first = await session().ask((seed) => message(pending, original, safe, seed), controller.signal, actions.run);
    if (!current() || actions.acted()) return;
    const remind = (note = RETRY_MESSAGE) => session().ask((seed) => seed ? `${message(pending, original, safe, true)}\n\n${note}` : note, controller.signal, actions.run);
    await noAction(host, { pending, current, actions }, first, remind);
  };
}

// A 401 means the session child has no working key: say so loudly in the log, and text the owner once per process.
let unauthorizedTold = false;
function warnUnauthorized<R extends TurnRequest>(host: SessionHost<R>, pending: R[]) {
  const key = keysOf(host.provider).join(" or ");
  host.log("desk session")(`LOUD: the desk model answered 401; provider ${host.provider} needs ${key} in the bridge environment`);
  if (unauthorizedTold) return;
  unauthorizedTold = true;
  try { host.report([`The desk model rejected its key (401). Provider ${host.provider} needs ${key}.`], `${ACK_GUID_PREFIX}${crypto.randomUUID()}`, pending[0]!); }
  catch (err) { host.log("desk ack")(`401 notice not queued: ${err instanceof Error ? err.message : err}`); }
}

// omp RPC cannot force a tool call, so a model that answered in words gets one reminder, then the words of the last prompt go out as the reply.
export async function noAction<R extends TurnRequest>(host: SessionHost<R>, t: TurnParts<R>, first: PromptResult, remind: (note?: string) => Promise<PromptResult>) {
  const log = host.log("desk session");
  if (/\b401\b/.test(first.error ?? "")) warnUnauthorized(host, t.pending);
  log(new Error(`turn ended with no action (${[first.status, first.error].filter(Boolean).join(": ")}); asking once more`));
  const result = first.status === "completed" ? await remind() : first;
  if (!t.current() || t.actions.acted()) return;
  let text = result.status === "completed" ? result.text : undefined;
  for (let again = true; text; again = false) {
    try {
      await t.actions.run("reply", { text }); // the same checks as the reply tool
      return;
    } catch (error) {
      log(error);
      if (!again) break;
      // The claim guard refused the words: tell the session why, once, so it rewords instead of the owner getting nothing.
      const reason = error instanceof Error ? error.message : String(error);
      const next = await remind(`Your reply was refused: ${reason}. Send a corrected answer with the reply tool now.`);
      if (!t.current() || t.actions.acted()) return;
      text = next.status === "completed" ? next.text : undefined;
    }
  }
  handoffWithAck(host, t.pending, "", { parts: ["The desk could not answer this one, so I passed your text to Firstmate."], target: t.pending.length });
}
