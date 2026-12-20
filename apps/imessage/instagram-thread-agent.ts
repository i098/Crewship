// The independent Instagram thread agent. It is one long-running writer for the operator thread.
// Instagram transport stays in instagram_dm.py and fm-insta-reply. This process only follows their logs.
import { appendFileSync, existsSync, mkdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { readNew, type Row } from "./instagram-desk.ts";

export type AgentOptions = {
  state: string; messages: string; sent: string; stopFile: string; memo: string; reply: string[];
  modelCmd: string[]; quietMs: number; reelQuietMs: number; notify?: string[]; env?: Record<string, string | undefined>;
  log?: (line: string) => void;
};

type Offsets = { messages: number; sent: number };
type TurnBatch = { rows: Row[]; thread: string; isAsk: boolean; wasReel: boolean };
type MailboxRow = Row & { command?: string };

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));
const flatten = (text: string, limit: number) => text.replace(/\s+/g, " ").trim().slice(0, limit);
const NAP_BLOCK = /Compress memories[^\n]*\n([\s\S]*?)\nRun:\s+\S+\s+nap\s+(\d+-\d+)/;
const NAP_RANGE = /\bnap\s+(\d+-\d+)/;

const save = (file: string, value: unknown) => {
  mkdirSync(dirname(file), { recursive: true, mode: 0o700 });
  writeFileSync(`${file}.tmp`, JSON.stringify(value), { mode: 0o600 });
  renameSync(`${file}.tmp`, file);
};

const fileSize = (path: string) => (existsSync(path) ? statSync(path).size : 0);

const readJsonFile = <T>(path: string, fallback: T): T => {
  if (!existsSync(path)) return fallback;
  try { return JSON.parse(readFileSync(path, "utf8")) as T; } catch { return fallback; }
};

const readMutedFlag = (state: string) => {
  try { return readFileSync(join(state, "muted"), "utf8") === "1"; } catch { return false; }
};

const parseReplyJson = (text: string): string | undefined => {
  const value = JSON.parse(text) as { kind?: string; answer?: unknown };
  if (value.kind !== "reply" || typeof value.answer !== "string") return undefined;
  return value.answer.trim().slice(0, 500) || undefined;
};

const extractFencedJson = (draft: string) => /```(?:json)?\s*([\s\S]*?)\s*```/.exec(draft)?.[1];

const extractNapTarget = (message: string): { entries: string; range?: string } => {
  const pending = NAP_BLOCK.exec(message);
  return { entries: pending?.[1] ?? "", range: pending?.[2] ?? NAP_RANGE.exec(message)?.[1] };
};

const inboundLabel = (row: Row) => row.url ?? row.text ?? row.type ?? "message";

const shouldNoteOutbound = (row: Row) => row.by !== "agent" && Boolean(row.text || row.kind === "react");

const loadInitialOffsets = (o: AgentOptions): { offsets: Offsets; fresh: boolean } => {
  const offsetFile = join(o.state, "offsets.json");
  if (existsSync(offsetFile)) {
    try { return { offsets: JSON.parse(readFileSync(offsetFile, "utf8")), fresh: false }; }
    catch { return { offsets: { messages: 0, sent: 0 }, fresh: true }; }
  }
  const offsets = { messages: fileSize(o.messages), sent: fileSize(o.sent) };
  save(offsetFile, offsets);
  return { offsets, fresh: true };
};

export class InstagramThreadAgent {
  private offsets: Offsets = { messages: 0, sent: 0 };
  private pending: Row[] = [];
  private askPending: Row[] = [];
  private timer?: ReturnType<typeof setTimeout>;
  private busy = false;
  private lastThread = "";
  private reel = false;
  private muted = false;
  private retryCount = 0;
  private stopped = false;
  private activeTurn?: Promise<void>;
  private readonly noteProcesses = new Set<Promise<number>>();
  private noteQueue = Promise.resolve();
  private memoReady: Promise<void>;
  private readonly startedAt = Date.now() / 1000;
  private readonly ignoreExistingMessages: boolean;
  private readonly notify: string[];

  constructor(private readonly o: AgentOptions) {
    this.notify = o.notify ?? [];
    mkdirSync(o.state, { recursive: true, mode: 0o700 });
    const initial = loadInitialOffsets(o);
    this.offsets = initial.offsets;
    this.ignoreExistingMessages = initial.fresh;
    this.muted = readMutedFlag(o.state);
    this.memoReady = this.initMemo();
  }

  private async initMemo() {
    try { await this.capture([this.o.memo, "init"]); }
    catch (error) { this.log(`memo init failed: ${errorText(error)}`); }
  }

  stop = async () => {
    this.stopped = true;
    if (this.timer) clearTimeout(this.timer);
    await this.activeTurn;
    await this.noteQueue;
    await Promise.all(this.noteProcesses);
  };

  private startTurn() {
    if (this.stopped) return;
    const turn = this.turn();
    this.activeTurn = turn;
    void turn.finally(() => {
      if (this.activeTurn === turn) this.activeTurn = undefined;
    }).catch(() => undefined);
  }

  tick() {
    try {
      this.readMailbox();
      const messages = readNew(this.o.messages, this.offsets.messages);
      const sent = readNew(this.o.sent, this.offsets.sent);
      for (const row of messages.rows) this.inbound(row);
      for (const row of sent.rows) this.outbound(row);
      this.saveOffsetsIfChanged(messages.next, sent.next);
    } catch (error) {
      this.log(`tick failed: ${errorText(error)}`);
    }
  }

  private saveOffsetsIfChanged(messages: number, sent: number) {
    if (messages === this.offsets.messages && sent === this.offsets.sent) return;
    this.offsets = { messages, sent };
    save(join(this.o.state, "offsets.json"), this.offsets);
  }

  private readMailbox() {
    const file = join(this.o.state, "inbox.jsonl");
    const offsetFile = join(this.o.state, "mailbox-offset.json");
    const offset = readJsonFile(offsetFile, { offset: 0 }).offset;
    const input = readNew(file, offset);
    for (const row of input.rows) this.handleMailboxRow(row as MailboxRow);
    if (input.next !== offset) save(offsetFile, { offset: input.next });
  }

  private handleMailboxRow(row: MailboxRow) {
    const command = row.command;
    const text = row.text ?? "";
    if (command === "mute") this.applyMute(text);
    else if (command === "note") this.note(`firstmate note: ${text}`);
    else if (command === "ask" || command === "say") this.applyDirective(command, text);
    this.writeOutbox({ command, text, status: "received" });
  }

  private applyMute(text: string) {
    this.muted = true;
    writeFileSync(join(this.o.state, "muted"), "1", { mode: 0o600 });
    this.note(`firstmate muted Instagram agent: ${text}`);
  }

  private applyDirective(command: "ask" | "say", text: string) {
    this.muted = false;
    writeFileSync(join(this.o.state, "muted"), "0", { mode: 0o600 });
    this.note(`firstmate directive: ${text}`);
    if (command === "ask") {
      this.askPending.push({ at: Date.now(), thread: "firstmate", text: `Firstmate asks: ${text}` });
      this.scheduleTurn(this.o.quietMs);
      return;
    }
    if (this.pending.length) this.scheduleTurn(this.o.quietMs);
  }

  private shouldSkipInbound(row: Row) {
    if (!row.thread || row.by === "agent") return true;
    return Boolean(this.ignoreExistingMessages && row.at && row.at < this.startedAt);
  }

  private inbound(row: Row) {
    if (this.shouldSkipInbound(row)) return;
    this.note(`DM thread=${row.thread}: ${inboundLabel(row)}`);
    if (this.muted) return;
    this.pending.push(row);
    this.lastThread = row.thread;
    this.reel ||= Boolean(row.url);
    this.scheduleTurn(this.reel ? this.o.reelQuietMs : this.o.quietMs);
  }

  private scheduleTurn(delayMs: number) {
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => this.startTurn(), delayMs);
  }

  private writeOutbox(row: object) {
    appendFileSync(join(this.o.state, "outbox.jsonl"), `${JSON.stringify({ at: new Date().toISOString(), ...row })}\n`, { mode: 0o600 });
  }

  private wakeFirstmate(text: string) {
    if (!this.notify.length) return;
    try {
      const proc = Bun.spawn([...this.notify, "--request-id", `ig-agent-${Date.now()}`, "--", text], { env: this.o.env, stdout: "ignore", stderr: "ignore" });
      void proc.exited;
    } catch (error) { this.log(`firstmate notification failed: ${errorText(error)}`); }
  }

  private outbound(row: Row) {
    if (shouldNoteOutbound(row)) this.note(`firstmate ${row.kind ?? "text"}: ${row.text ?? ""}`);
  }

  private note(text: string) {
    const flat = text.replace(/\s+/g, " ").trim();
    const bounded = Buffer.from(flat).subarray(0, 280).toString().replace(/\uFFFD+$/, "");
    this.noteQueue = this.noteQueue.then(() => this.runNote(bounded));
  }

  private async runNote(bounded: string) {
    await this.memoReady;
    try {
      const proc = Bun.spawn([this.o.memo, "note", bounded], { env: this.memoEnv(), stdout: "ignore", stderr: "ignore" });
      const process = proc.exited;
      this.noteProcesses.add(process);
      const code = await process;
      if (code !== 0) this.log(`memo note failed exit=${code}`);
      this.noteProcesses.delete(process);
    } catch (error) { this.log(`memo note failed: ${errorText(error)}`); }
  }

  private memoEnv() {
    return { ...this.o.env, MEMORY_DIR: join(this.o.state, "memory") };
  }

  private halted() {
    return this.muted || existsSync(this.o.stopFile);
  }

  private hasPending() {
    return this.pending.length > 0 || this.askPending.length > 0;
  }

  private canRunTurn() {
    if (existsSync(this.o.stopFile)) { this.pending = []; return false; }
    return !this.stopped && !this.busy && this.hasPending() && !this.muted;
  }

  private takeBatch(): TurnBatch {
    const rows = this.askPending.length ? this.askPending.splice(0) : this.pending.splice(0);
    const thread = rows[0].thread;
    const wasReel = this.reel;
    this.reel = false;
    return { rows, thread, isAsk: thread === "firstmate", wasReel };
  }

  private async loadContext(): Promise<string> {
    let wake = await this.capture([this.o.memo, "wake"]).catch(async (error) => {
      this.log(`memo wake failed: ${errorText(error)}`);
      await this.recoverMemo(String(error));
      return "";
    });
    for (let attempt = 0; attempt < 3 && NAP_BLOCK.test(wake); attempt++) {
      await this.recoverMemo(wake);
      wake = await this.capture([this.o.memo, "wake"]).catch(() => "");
    }
    const cleanWake = wake.split(/\nYou are awake\b/)[0];
    const directives = await this.capture([this.o.memo, "recall", "firstmate|directive|Instagram"]).catch((error) => {
      this.log(`memo recall failed: ${errorText(error)}`);
      return "";
    });
    return `${cleanWake}\n${directives}`;
  }

  private handleMissingAnswer(isAsk: boolean, thread: string) {
    if (!isAsk) return;
    const message = "model returned no usable answer";
    this.writeOutbox({ command: "failure", thread, text: message });
    this.wakeFirstmate(`Instagram agent failed: ${message}`);
  }

  private async deliverAnswer(thread: string, answer: string) {
    if (thread === "firstmate") {
      this.writeOutbox({ command: "answer", text: answer });
      this.wakeFirstmate(`Instagram agent answer: ${answer}`);
      return;
    }
    this.note(`agent reply thread=${thread}: ${answer}`);
    const reply = Bun.spawn([...this.o.reply, "--thread", thread, "--", answer], { env: { ...this.o.env, INSTAGRAM_DM_ACTOR: "agent" }, stdout: "ignore", stderr: "pipe" });
    const [code, err] = await Promise.all([reply.exited, new Response(reply.stderr).text()]);
    if (code !== 0) this.log(`send failed exit=${code} ${flatten(err, 300)}`);
    else this.writeOutbox({ command: "reply", thread, text: answer });
  }

  private handleTurnError(error: unknown, batch: TurnBatch) {
    const message = errorText(error);
    this.log(`turn failed: ${message}`);
    if (this.retryCount < 3) {
      this.retryBatch(batch);
      return;
    }
    this.writeOutbox({ command: "failure", thread: batch.thread, text: message.slice(0, 500) });
    this.wakeFirstmate(`Instagram agent failed: ${message.slice(0, 300)}`);
    this.retryCount = 0;
  }

  private retryBatch(batch: TurnBatch) {
    this.retryCount += 1;
    if (batch.isAsk) this.askPending.unshift(...batch.rows);
    else this.pending.unshift(...batch.rows);
    if (batch.wasReel) this.reel = true;
    this.scheduleTurn(this.o.quietMs * (2 ** this.retryCount));
  }

  private finishTurn() {
    this.busy = false;
    if (!this.hasPending()) { this.retryCount = 0; return; }
    this.scheduleTurn(this.reel ? this.o.reelQuietMs : this.o.quietMs);
  }

  private async turn() {
    if (!this.canRunTurn()) return;
    this.busy = true;
    const batch = this.takeBatch();
    try {
      if (existsSync(this.o.stopFile)) return;
      const context = await this.loadContext();
      const prompt = `${context}\nNew Instagram thread rows:\n${batch.rows.map((r) => JSON.stringify(r)).join("\n")}\nReturn JSON only: {"kind":"reply","answer":"short plain text"} or {"kind":"skip"}. Never mention memory or tools.`;
      const answer = this.answer(await this.capture(this.o.modelCmd, prompt));
      if (!answer) { this.handleMissingAnswer(batch.isAsk, batch.thread); return; }
      if (!this.halted()) await this.deliverAnswer(batch.thread, answer);
    } catch (error) {
      this.handleTurnError(error, batch);
    } finally {
      this.finishTurn();
    }
  }

  private async recoverMemo(message: string) {
    const target = extractNapTarget(message);
    if (!target.range) return;
    try {
      const summary = await this.capture(this.o.modelCmd, `Summarize these OptMem entries in one line of at most 280 bytes. Keep lasting facts only. Return only the summary. Do not output commands.\n${target.entries}`);
      await this.capture([this.o.memo, "nap", target.range, flatten(summary, 280)]);
    } catch (napError) { this.log(`memo nap failed: ${errorText(napError)}`); }
  }

  private spawnCaptured(argv: string[], input?: string): Bun.Subprocess {
    try {
      return Bun.spawn(argv, { env: this.memoEnv(), stdin: input === undefined ? "ignore" : new Blob([input]), stdout: "pipe", stderr: "ignore" });
    } catch (error) {
      throw new Error(`spawn ${argv[0]} failed: ${errorText(error)}`);
    }
  }

  private async capture(argv: string[], input?: string): Promise<string> {
    const proc = this.spawnCaptured(argv, input);
    let timeout: ReturnType<typeof setTimeout> | undefined;
    try {
      const output = await Promise.race([
        new Response(proc.stdout).text(),
        new Promise<string>((_, reject) => { timeout = setTimeout(() => { proc.kill(); reject(new Error(`timeout running ${argv[0]}`)); }, 45_000); }),
      ]);
      if ((await proc.exited) !== 0) throw new Error(`${argv[0]} exited unsuccessfully: ${output.trim()}`);
      return output.trim();
    } finally { if (timeout) clearTimeout(timeout); }
  }

  private answer(draft: string): string | undefined {
    try { return parseReplyJson(draft); }
    catch { this.log(`model returned non-JSON output: ${draft.slice(0, 300)}`); }
    const fenced = extractFencedJson(draft);
    if (!fenced) return undefined;
    try { return parseReplyJson(fenced); } catch { return undefined; }
  }

  private log(line: string) {
    try { appendFileSync(join(this.o.state, "agent.log"), `${new Date().toISOString()} ${line}\n`, { mode: 0o600 }); }
    catch { return; }
    this.o.log?.(line);
  }

  start() {
    this.tick();
    setInterval(() => this.tick(), 500);
  }
}

if (import.meta.main) {
  const e = process.env;
  const home = e.HOME ?? "";
  const state = e.INSTAGRAM_AGENT_STATE || `${home}/.local/state/instagram-agent`;
  const agent = new InstagramThreadAgent({
    state,
    messages: e.INSTAGRAM_DM_LOG || `${home}/state/instagram-dms.jsonl`,
    sent: e.INSTAGRAM_DM_SENT || `${e.INSTAGRAM_DM_DIR || `${home}/state/.instagram-dms`}/sent.jsonl`,
    stopFile: `${e.INSTAGRAM_DM_DIR || `${home}/state/.instagram-dms`}/stop`,
    memo: e.INSTAGRAM_AGENT_MEMO || `${home}/.optmem/memo`,
    reply: (e.FM_INSTA_REPLY_CMD || "fm-insta-reply").split(/\s+/),
    modelCmd: (e.INSTAGRAM_AGENT_MODEL_CMD || "omp -p --no-tools --no-extensions --no-skills --no-rules --no-session --model claude-haiku-5-5").split(/\s+/),
    quietMs: Number(e.INSTAGRAM_AGENT_QUIET_MS || 8000),
    reelQuietMs: Number(e.INSTAGRAM_AGENT_REEL_QUIET_MS || 60000),
    notify: (e.INSTAGRAM_AGENT_NOTIFY || "").split(/\s+/).filter(Boolean),
    env: e,
    log: (line) => console.error(`instagram-thread-agent: ${line}`),
  });
  agent.start();
}
