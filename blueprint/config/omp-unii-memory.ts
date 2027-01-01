// UniiChat memory for a second mate's primary session, kept outside the omp session file so compaction
// (snapcompact included) cannot lose it. Reuses code-factory's apps/imessage/memory.ts for the log and the
// summary tree. Each user and assistant turn is appended to <home>/state/unii/<session id>/; after a compaction the next turn
// gets the view (summaries over the whole chat) as a hidden message, and unii_zoom opens any line.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";

// Crewship installs apps/imessage/memory.ts next to this file; UNII_MEMORY_TS overrides the location.
const MEMORY_TS = process.env.UNII_MEMORY_TS || new URL("./fm-unii-memory/memory.ts", import.meta.url).pathname;
const { Memory, zoom } = await import(MEMORY_TS);

const home = process.env.FM_HOME || homedir();
const ROOT_DIR = process.env.UNII_DIR || `${home}/state/unii`;
const MODEL = process.env.UNII_MODEL || "anthropic/claude-haiku-5-5";
const VIEW_TAG = "unii-view";
const VIEW_CAP = 64_000; // the most injected after a compaction, header included
const VIEW_HEAD = `Conversation memory (survives compaction), one line per span as "id+n|summary", old spans coarse, recent fine. Open a line with unii_zoom(id, n).\n`;

// memory.ts merges only lines whose summaries are built. When the summarizer falls behind, the view grows without
// a limit and fills the context again right after a compaction, so the session compacts in a loop.
// Fold runs of unbuilt lines into one, then drop the middle: the oldest quarter and the newest lines stay.
function capView(view: string): string {
  const cap = VIEW_CAP - VIEW_HEAD.length;
  const lines: string[] = [];
  let run: { from: number; to: number; line: string; count: number } | undefined;
  const flush = () => {
    if (run) lines.push(run.count === 1 ? run.line : `(messages ${run.from} to ${run.to} are not summarized yet: unii_zoom(id, 1) opens one)`);
    run = undefined;
  };
  for (const line of view.split("\n")) {
    const m = /^(\d+)\+(\d+)\|\(not summarized yet/.exec(line);
    if (!m) { flush(); lines.push(line); continue; }
    const to = Number(m[1]) + Number(m[2]) - 1;
    if (run) { run.to = to; run.count++; } else run = { from: Number(m[1]), to, line, count: 1 };
  }
  flush();
  if (lines.reduce((s, x) => s + x.length + 1, 0) <= cap) return lines.join("\n");
  const head: string[] = [], tail: string[] = [];
  let used = 100, i = 0, j = lines.length - 1; // 100 leaves room for the marker line
  for (; i <= j && used + lines[i].length + 1 <= cap / 4; i++) { head.push(lines[i]); used += lines[i].length + 1; }
  for (; j >= i && used + lines[j].length + 1 <= cap; j--) { tail.unshift(lines[j]); used += lines[j].length + 1; }
  return [...head, `(${j - i + 1} lines left out to save room: unii_zoom opens any id)`, ...tail].join("\n");
}

// One summary conversation: a child omp with no extensions or tools, so it cannot recurse into this file.
function haikuChat(system: string) {
  const dir = mkdtempSync(`${tmpdir()}/unii-compact-`);
  writeFileSync(`${dir}/config.yml`, "memory:\n  backend: off\n", { mode: 0o600 });
  let turns = 0;
  return {
    say: (text: string) => new Promise<string>((ok, fail) => {
      const p = spawn("omp", ["-p", "--no-extensions", "--no-tools", "--no-skills", "--no-rules", "--config", `${dir}/config.yml`,
        "--session-dir", dir, ...(turns++ ? ["--continue"] : []), "--thinking=off", "--model", MODEL, "--system-prompt", system],
        { cwd: dir, stdio: ["pipe", "pipe", "ignore"], timeout: 60_000 });
      let out = "";
      p.stdout.on("data", (d) => (out += d));
      p.on("error", fail);
      p.on("close", (code) => {
        const line = out.replace(/^Working\.\.\.\s*/m, "").trim();
        code === 0 && line ? ok(line) : fail(new Error(`compaction call failed (exit ${code})`));
      });
      p.stdin.end(text);
    }),
    end: () => rmSync(dir, { recursive: true, force: true }),
  };
}

const textOf = (c: unknown): string =>
  typeof c === "string" ? c : Array.isArray(c) ? c.filter((b) => b?.type === "text").map((b) => b.text).join("\n") : "";

export default function (pi: any) {
  let mem: any;
  let dir = "";
  let pending = false; // a compaction happened and the view is not in the session yet

  // memory.ts is the one writer of a directory, so each session gets its own; /new and resume rebind it.
  const bind = (_e: any, ctx: any) => {
    // Print mode (`omp -p`) has no UI: the background compaction child would outlive the parent.
    if (ctx.agent?.kind === "sub" || ctx.hasUI !== true) return;
    const next = `${ROOT_DIR}/${ctx.sessionManager.getSessionId()}`;
    if (next !== dir) {
      dir = next;
      mem = new Memory(dir, haikuChat, (e: unknown) => console.error("[unii]", e));
      // memory.ts merges old lines to fit, so capView only acts on a backlog. The margin holds the header and
      // summaries that finish after the last append.
      mem.viewMax = VIEW_CAP - 2_000;
    }
    // A compaction with no view message after it still owes the view (relaunch, resume).
    pending = false;
    for (const en of ctx.sessionManager.getBranch()) {
      if (en.type === "compaction") pending = true;
      else if (en.type === "custom_message" && en.customType === VIEW_TAG) pending = false;
    }
  };
  pi.on("session_start", bind);
  pi.on("session_switch", bind);

  pi.on("message_end", (e: any, ctx: any) => {
    if (ctx.agent?.kind === "sub" || !mem) return;
    const m = e.message;
    const text = (m?.role === "user" || m?.role === "assistant") ? textOf(m.content).trim() : "";
    if (text) mem.append(m.role === "user" ? "owner" : "desk", text);
  });

  pi.on("session_compact", () => { pending = true; });

  pi.on("before_agent_start", (_e: any, ctx: any) => {
    if (!pending || ctx.agent?.kind === "sub" || !mem?.msgs.length) return;
    pending = false;
    return {
      message: {
        customType: VIEW_TAG,
        display: false,
        content: VIEW_HEAD + capView(mem.render()),
      },
    };
  });

  pi.registerTool({
    name: "unii_zoom",
    label: "Unii zoom",
    description: "Open a line id+n of the conversation memory into the two lines under it, or for n=1 the message whole.",
    parameters: pi.zod.object({ id: pi.zod.number().int(), n: pi.zod.number().int() }),
    async execute(_id: string, p: { id: number; n: number }) {
      const m = mem;
      if (!m) return { content: [{ type: "text", text: "conversation memory is not active in this session" }], details: {} };
      return { content: [{ type: "text", text: zoom(m.msgs, m.nodes, p.id, p.n) }], details: {} };
    },
  });
}
