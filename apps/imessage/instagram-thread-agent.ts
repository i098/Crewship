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

const save = (file: string, value: unknown) => {
  mkdirSync(dirname(file), { recursive: true, mode: 0o700 });
  writeFileSync(`${file}.tmp`, JSON.stringify(value), { mode: 0o600 });
  renameSync(`${file}.tmp`, file);
};

export class InstagramThreadAgent {
  private offsets = { messages: 0, sent: 0 };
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
    const offsetFile = join(o.state, "offsets.json");
    let freshOffsets = false;
    if (existsSync(offsetFile)) {
      try { this.offsets = JSON.parse(readFileSync(offsetFile, "utf8")); } catch { this.offsets = { messages: 0, sent: 0 }; freshOffsets = true; }
    } else {
      freshOffsets = true;
      this.offsets = { messages: existsSync(o.messages) ? statSync(o.messages).size : 0, sent: existsSync(o.sent) ? statSync(o.sent).size : 0 };
      save(offsetFile, this.offsets);
    }
    this.ignoreExistingMessages = freshOffsets;
    try { this.muted = readFileSync(join(o.state, "muted"), "utf8") === "1"; } catch {}
    this.memoReady = this.initMemo();
  }

  private async initMemo() {
    try { await this.capture([this.o.memo, "init"]); }
    catch (error) { this.log(`memo init failed: ${error instanceof Error ? error.message : String(error)}`); }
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
      if (messages.next !== this.offsets.messages || sent.next !== this.offsets.sent) {
        this.offsets = { messages: messages.next, sent: sent.next };
        save(join(this.o.state, "offsets.json"), this.offsets);
      }
    } catch (error) {
      this.log(`tick failed: ${error instanceof Error ? error.message : String(error)}`);
    }
  }

  private readMailbox() {
    const file = join(this.o.state, "inbox.jsonl");
    const offsetFile = join(this.o.state, "mailbox-offset.json");
    let offset = 0;
    if (existsSync(offsetFile)) {
      try { offset = JSON.parse(readFileSync(offsetFile, "utf8")).offset; } catch { offset = 0; }
    }
    const input = readNew(file, offset);
    for (const row of input.rows) {
      const command = (row as Row & { command?: string }).command;
      const text = row.text ?? "";
      if (command === "mute") { this.muted = true; writeFileSync(join(this.o.state, "muted"), "1", { mode: 0o600 }); this.note(`firstmate muted Instagram agent: ${text}`); }
      else if (command === "note") this.note(`firstmate note: ${text}`);
      else if (command === "ask" || command === "say") {
        this.muted = false; writeFileSync(join(this.o.state, "muted"), "0", { mode: 0o600 });
        this.note(`firstmate directive: ${text}`);
        if (command === "ask") { this.askPending.push({ at: Date.now(), thread: "firstmate", text: `Firstmate asks: ${text}` }); this.scheduleTurn(); }
        else if (this.pending.length) this.scheduleTurn();
      }
      appendFileSync(join(this.o.state, "outbox.jsonl"), `${JSON.stringify({ at: new Date().toISOString(), command, text, status: "received" })}\n`, { mode: 0o600 });
    }
    if (input.next !== offset) save(offsetFile, { offset: input.next });
  }

  private inbound(row: Row) {
    if (!row.thread || row.by === "agent") return;
    if (this.ignoreExistingMessages && row.at && row.at < this.startedAt) return;
    this.note(`DM thread=${row.thread}: ${row.url ?? row.text ?? row.type ?? "message"}`);
    if (this.muted) return;
    this.pending.push(row);
    this.lastThread = row.thread;
    this.reel ||= Boolean(row.url);
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => this.startTurn(), this.reel ? this.o.reelQuietMs : this.o.quietMs);
  }

  private scheduleTurn() {
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => this.startTurn(), this.o.quietMs);
  }

  private writeOutbox(row: object) {
    appendFileSync(join(this.o.state, "outbox.jsonl"), `${JSON.stringify({ at: new Date().toISOString(), ...row })}\n`, { mode: 0o600 });
  }

  private wakeFirstmate(text: string) {
    if (!this.notify.length) return;
    try {
      const proc = Bun.spawn([...this.notify, "--request-id", `ig-agent-${Date.now()}`, "--", text], { env: this.o.env, stdout: "ignore", stderr: "ignore" });
      void proc.exited;
    } catch (error) { this.log(`firstmate notification failed: ${error instanceof Error ? error.message : String(error)}`); }
  }

  private outbound(row: Row) {
    if (row.by === "agent") return;
    if (row.text || row.kind === "react") this.note(`firstmate ${row.kind ?? "text"}: ${row.text ?? ""}`);
  }

  private note(text: string) {
    const flat = text.replace(/\s+/g, " ").trim();
    const bounded = Buffer.from(flat).subarray(0, 280).toString().replace(/\uFFFD+$/, "");
    this.noteQueue = this.noteQueue.then(async () => {
      await this.memoReady;
      try {
        const proc = Bun.spawn([this.o.memo, "note", bounded], { env: { ...this.o.env, MEMORY_DIR: join(this.o.state, "memory") }, stdout: "ignore", stderr: "ignore" });
        const process = proc.exited;
        this.noteProcesses.add(process);
        const code = await process;
        if (code !== 0) this.log(`memo note failed exit=${code}`);
        this.noteProcesses.delete(process);
      } catch (error) { this.log(`memo note failed: ${error instanceof Error ? error.message : String(error)}`); }
    });
  }

  private async turn() {
    if (this.stopped || this.busy || (!this.pending.length && !this.askPending.length) || this.muted || existsSync(this.o.stopFile)) {
      if (existsSync(this.o.stopFile)) this.pending = [];
      return;
    }
    this.busy = true;
    const rows = this.askPending.length ? this.askPending.splice(0) : this.pending.splice(0);
    const thread = rows[0].thread;
    const isAsk = thread === "firstmate";
    const wasReel = this.reel;
    this.reel = false;
    try {
      if (existsSync(this.o.stopFile)) return;
      let wake = await this.capture([this.o.memo, "wake"]).catch(async (error) => { this.log(`memo wake failed: ${error instanceof Error ? error.message : String(error)}`); await this.recoverMemo(String(error)); return ""; });
      for (let attempt = 0; attempt < 3 && /Compress memories[^\n]*\n[\s\S]*\nRun:\s+\S+\s+nap\s+\d+-\d+/.test(wake); attempt++) {
        await this.recoverMemo(wake);
        wake = await this.capture([this.o.memo, "wake"]).catch(() => "");
      }
      wake = wake.split(/\nYou are awake\b/)[0];
      const directives = await this.capture([this.o.memo, "recall", "firstmate|directive|Instagram"]).catch((error) => { this.log(`memo recall failed: ${error instanceof Error ? error.message : String(error)}`); return ""; });
      const prompt = `${wake}\n${directives}\nNew Instagram thread rows:\n${rows.map((r) => JSON.stringify(r)).join("\n")}\nReturn JSON only: {"kind":"reply","answer":"short plain text"} or {"kind":"skip"}. Never mention memory or tools.`;
      const draft = await this.capture(this.o.modelCmd, prompt);
      const answer = this.answer(draft);
      if (!answer) {
        if (isAsk) {
          const message = "model returned no usable answer";
          this.writeOutbox({ command: "failure", thread, text: message });
          this.wakeFirstmate(`Instagram agent failed: ${message}`);
        }
        return;
      }
      if (this.muted || existsSync(this.o.stopFile)) return;
      if (thread === "firstmate") {
        this.writeOutbox({ command: "answer", text: answer });
        this.wakeFirstmate(`Instagram agent answer: ${answer}`);
        return;
      }
      if (this.muted || existsSync(this.o.stopFile)) return;
      this.note(`agent reply thread=${thread}: ${answer}`);
      const reply = Bun.spawn([...this.o.reply, "--thread", thread, "--", answer], { env: { ...this.o.env, INSTAGRAM_DM_ACTOR: "agent" }, stdout: "ignore", stderr: "pipe" });
      const [code, err] = await Promise.all([reply.exited, new Response(reply.stderr).text()]);
      if (code !== 0) this.log(`send failed exit=${code} ${err.trim().replace(/\s+/g, " ").slice(0, 300)}`);
      else appendFileSync(join(this.o.state, "outbox.jsonl"), `${JSON.stringify({ at: new Date().toISOString(), command: "reply", thread, text: answer })}\n`, { mode: 0o600 });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      this.log(`turn failed: ${message}`);
      if (this.retryCount < 3) {
        this.retryCount += 1;
        if (isAsk) this.askPending.unshift(...rows); else this.pending.unshift(...rows);
        if (wasReel) this.reel = true;
        if (this.timer) clearTimeout(this.timer);
        this.timer = setTimeout(() => this.startTurn(), this.o.quietMs * (2 ** this.retryCount));
      } else {
        this.writeOutbox({ command: "failure", thread, text: message.slice(0, 500) });
        this.wakeFirstmate(`Instagram agent failed: ${message.slice(0, 300)}`);
        this.retryCount = 0;
      }
    } finally {
      this.busy = false;
      if (!this.pending.length && !this.askPending.length) this.retryCount = 0;
      if (this.pending.length || this.askPending.length) {
        if (this.timer) clearTimeout(this.timer);
        this.timer = setTimeout(() => this.startTurn(), this.reel ? this.o.reelQuietMs : this.o.quietMs);
      }
    }
  }

  private async recoverMemo(message: string) {
    const pending = /Compress memories[^\n]*\n([\s\S]*?)\nRun:\s+\S+\s+nap\s+(\d+-\d+)/.exec(message);
    const range = pending?.[2] ?? /\bnap\s+(\d+-\d+)/.exec(message)?.[1];
    if (!range) return;
    try {
      const entries = pending?.[1] ?? "";
      const summary = await this.capture(this.o.modelCmd, `Summarize these OptMem entries in one line of at most 280 bytes. Keep lasting facts only. Return only the summary. Do not output commands.\n${entries}`);
      await this.capture([this.o.memo, "nap", range, summary.replace(/\s+/g, " ").trim().slice(0, 280)]);
    } catch (napError) { this.log(`memo nap failed: ${napError instanceof Error ? napError.message : String(napError)}`); }
  }

  private async capture(argv: string[], input?: string): Promise<string> {
    let proc: Bun.Subprocess;
    try { proc = Bun.spawn(argv, { env: { ...this.o.env, MEMORY_DIR: join(this.o.state, "memory") }, stdin: input === undefined ? "ignore" : new Blob([input]), stdout: "pipe", stderr: "ignore" }); }
    catch (error) { throw new Error(`spawn ${argv[0]} failed: ${error instanceof Error ? error.message : String(error)}`); }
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
    try {
      const value = JSON.parse(draft) as { kind?: string; answer?: unknown };
      return value.kind === "reply" && typeof value.answer === "string" ? value.answer.trim().slice(0, 500) || undefined : undefined;
    } catch (error) {
      this.log(`model returned non-JSON output: ${draft.slice(0, 300)}`);
      const match = /```(?:json)?\s*([\s\S]*?)\s*```/.exec(draft);
      if (!match) return undefined;
      try {
        const value = JSON.parse(match[1]) as { kind?: string; answer?: unknown };
        return value.kind === "reply" && typeof value.answer === "string" ? value.answer.trim().slice(0, 500) || undefined : undefined;
      } catch { return undefined; }
    }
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

export { readNew };
