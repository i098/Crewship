// The independent Instagram thread agent. It is one long-running writer for the operator thread.
// Instagram transport stays in instagram_dm.py and fm-insta-reply. This process only follows their logs.
import { appendFileSync, existsSync, mkdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

export type Row = { at: number; thread: string; id?: string; sender?: string; type?: string; text?: string; url?: string; kind?: string; by?: string };
export type AgentOptions = {
  state: string; messages: string; sent: string; stopFile: string; memo: string; reply: string[]; model: string;
  modelCmd: string[]; quietMs: number; reelQuietMs: number; notify?: string[]; env?: Record<string, string | undefined>;
  now?: () => number; log?: (line: string) => void;
};

const readNew = (file: string, from: number): { rows: Row[]; next: number } => {
  if (!existsSync(file)) return { rows: [], next: from };
  const buf = readFileSync(file);
  if (buf.length < from) from = 0;
  const end = buf.lastIndexOf(10) + 1;
  if (end <= from) return { rows: [], next: from };
  const rows = buf.subarray(from, end).toString().split("\n").flatMap((line) => {
    try { return line ? [JSON.parse(line) as Row] : []; } catch { return []; }
  });
  return { rows, next: end };
};

const save = (file: string, value: unknown) => {
  mkdirSync(dirname(file), { recursive: true, mode: 0o700 });
  writeFileSync(`${file}.tmp`, JSON.stringify(value), { mode: 0o600 });
  renameSync(`${file}.tmp`, file);
};

export class InstagramThreadAgent {
  private offsets = { messages: 0, sent: 0 };
  private pending: Row[] = [];
  private timer?: ReturnType<typeof setTimeout>;
  private busy = false;
  private lastThread = "";
  private reel = false;
  private muted = false;
  private readonly now: () => number;

  constructor(private readonly o: AgentOptions) {
    this.now = o.now ?? (() => Date.now() / 1000);
    mkdirSync(o.state, { recursive: true, mode: 0o700 });
    const offsetFile = join(o.state, "offsets.json");
    if (existsSync(offsetFile)) {
      try { this.offsets = JSON.parse(readFileSync(offsetFile, "utf8")); } catch { this.offsets = { messages: 0, sent: 0 }; }
    } else {
      this.offsets = { messages: existsSync(o.messages) ? statSync(o.messages).size : 0, sent: existsSync(o.sent) ? statSync(o.sent).size : 0 };
      save(offsetFile, this.offsets);
    }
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
      if (command === "mute") { this.muted = true; this.note(`firstmate muted Instagram agent: ${text}`); }
      else if (command === "ask" || command === "say") { this.muted = false; this.note(`firstmate directive: ${text}`); }
      appendFileSync(join(this.o.state, "outbox.jsonl"), `${JSON.stringify({ at: new Date().toISOString(), command, text, status: "received" })}\n`, { mode: 0o600 });
    }
    if (input.next !== offset) save(offsetFile, { offset: input.next });
  }

  private inbound(row: Row) {
    if (!row.thread || row.by === "agent") return;
    if (this.muted) return;
    this.note(`DM thread=${row.thread}: ${row.url ?? row.text ?? row.type ?? "message"}`);
    const notify = this.o.notify;
    if (notify) {
      const proc = Bun.spawn([...notify, "Instagram thread agent received a new DM and is processing it."], { env: this.o.env, stdout: "ignore", stderr: "ignore" });
      void proc.exited;
    }
    this.pending.push(row);
    this.lastThread = row.thread;
    this.reel ||= Boolean(row.url);
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.turn(), this.reel ? this.o.reelQuietMs : this.o.quietMs);
  }

  private outbound(row: Row) {
    if (row.by === "agent") return;
    if (row.text || row.kind === "react") this.note(`firstmate ${row.kind ?? "text"}: ${row.text ?? ""}`);
  }

  private note(text: string) {
    const proc = Bun.spawn([...this.o.modelCmd.slice(0, 0), this.o.memo, "note", text.slice(0, 280)], { env: this.o.env, stdout: "ignore", stderr: "ignore" });
    void proc.exited;
  }

  private async turn() {
    if (this.busy || !this.pending.length || this.muted || existsSync(this.o.stopFile)) {
      if (existsSync(this.o.stopFile)) this.pending = [];
      return;
    }
    this.busy = true;
    const rows = this.pending.splice(0);
    const thread = this.lastThread;
    this.reel = false;
    try {
      if (existsSync(this.o.stopFile)) return;
      const wake = await this.capture([this.o.memo, "wake"]);
      const directives = await this.capture([this.o.memo, "recall", "firstmate|directive|Instagram"]);
      const prompt = `${wake}\n${directives}\nNew Instagram thread rows:\n${rows.map((r) => JSON.stringify(r)).join("\n")}\nReturn JSON only: {"kind":"reply","answer":"short plain text"} or {"kind":"skip"}. Never mention memory or tools.`;
      const draft = await this.capture(this.o.modelCmd, prompt);
      const answer = this.answer(draft);
      if (!answer || existsSync(this.o.stopFile)) return;
      this.note(`agent reply thread=${thread}: ${answer}`);
      const reply = Bun.spawn([...this.o.reply, "--thread", thread, "--", answer], { env: { ...this.o.env, INSTAGRAM_DM_ACTOR: "agent" }, stdout: "ignore", stderr: "pipe" });
      const [code, err] = await Promise.all([reply.exited, new Response(reply.stderr).text()]);
      if (code !== 0) this.log(`send failed exit=${code} ${err.trim().replace(/\s+/g, " ").slice(0, 300)}`);
      else appendFileSync(join(this.o.state, "outbox.jsonl"), `${JSON.stringify({ at: new Date().toISOString(), command: "reply", thread, text: answer })}\n`, { mode: 0o600 });
    } finally {
      this.busy = false;
      if (this.pending.length) {
        if (this.timer) clearTimeout(this.timer);
        this.timer = setTimeout(() => void this.turn(), this.reel ? this.o.reelQuietMs : this.o.quietMs);
      }
    }
  }

  private async capture(argv: string[], input?: string): Promise<string> {
    let proc: Bun.Subprocess;
    try { proc = Bun.spawn(argv, { env: this.o.env, stdin: input === undefined ? "ignore" : new Blob([input]), stdout: "pipe", stderr: "ignore" }); }
    catch (error) { throw new Error(`spawn ${argv[0]} failed: ${error instanceof Error ? error.message : String(error)}`); }
    const output = await Promise.race([
      new Response(proc.stdout).text(),
      new Promise<string>((_, reject) => setTimeout(() => { proc.kill(); reject(new Error(`timeout running ${argv[0]}`)); }, 45_000)),
    ]);
    if ((await proc.exited) !== 0) throw new Error(`${argv[0]} exited unsuccessfully`);
    return output.trim();
  }

  private answer(draft: string): string | undefined {
    try {
      const value = JSON.parse(draft) as { kind?: string; answer?: unknown };
      return value.kind === "reply" && typeof value.answer === "string" ? value.answer.trim().slice(0, 500) || undefined : undefined;
    } catch {
      const match = /^REPLY:\s*(.+)$/ms.exec(draft);
      return match?.[1]?.trim().slice(0, 500);
    }
  }

  private log(line: string) {
    appendFileSync(join(this.o.state, "agent.log"), `${new Date().toISOString()} ${line}\n`, { mode: 0o600 });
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
    model: e.INSTAGRAM_AGENT_MODEL || "claude-haiku-5-5",
    modelCmd: (e.INSTAGRAM_AGENT_MODEL_CMD || "omp --no-tools --no-session --model claude-haiku-5-5").split(/\s+/),
    quietMs: Number(e.INSTAGRAM_AGENT_QUIET_MS || 8000),
    reelQuietMs: Number(e.INSTAGRAM_AGENT_REEL_QUIET_MS || 60000),
    notify: (e.INSTAGRAM_AGENT_NOTIFY || "").split(/\s+/).filter(Boolean),
    env: e,
    log: (line) => console.error(`instagram-thread-agent: ${line}`),
  });
  agent.start();
}

export { readNew };
