// @ts-nocheck
import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { mkdir, rename, unlink, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { writeTerminalSequence } from "@oh-my-pi/pi-tui/driver/session";

const BLANK = "\u2800";
const taskId = process.env.FM_TASK_ID || "";
const rexBlock = process.env.TERM_PROGRAM === "rex" && process.env.REX_BLOCK;
const execute = promisify(execFile);
const run = async (cmd, args) => (await execute(cmd, args, {timeout: 4000, encoding: "utf8"})).stdout;
const OSC = "\x1b]7501;";
const ST = "\x1b\\";
const APP = "omp";
const TITLE_BYTES = 192;
const MSG_BYTES = 2048;
const STATES = new Set(["idle", "working", "done", "blocked", "error"]);
const KINDS = new Set(["permission", "question", "auth"]);

function rexRole(cwd: string) {
  const home = process.env.FM_HOME || cwd;
  const group = createHash("sha256").update(home).digest("hex");
  if (taskId) return { id: taskId, worker: true, group, cwd: path.basename(cwd) };
  let mate = "";
  try {
    mate = readFileSync(path.join(home, ".fm-secondmate-home"), "utf8").trim();
  } catch {}
  if (mate) return { id: mate, group, cwd: home, name: mate.replace(/-mate-[^-]+$/, "") };
  if (existsSync(path.join(home, "bin/fm-spawn.sh"))) return { group, cwd: home, name: "Firstmate" };
  return {};
}

const actions = {
  search: ["\uf002", "Searching code"], read: ["\uf02d", "Reading files"],
  edit: ["\uf121", "Editing code"], test: ["\uf0c3", "Running tests"],
  git: ["\uf126", "Checking changes"], build: ["\uf085", "Building"],
  task: ["\uf0e8", "Coordinating workers"], bash: ["\uf120", "Running a command"],
  todo: ["\uf0ae", "Planning"], review: ["\uf06e", "Reviewing changes"],
  ask: ["\uf059", "Waiting for input"], work: ["\uf120", "Working"],
};

export function rexTool(tool, args) {
  if (tool === "bash" || tool === "shell") {
    const command = String(args?.command || "");
    if (/\b(?:pytest|vitest|jest|test|unittest|playwright)\b/.test(command)) return "test";
    if (/\b(?:build|make|compile)\b/.test(command)) return "build";
    if (/\b(?:git|gh|gh-axi)\b/.test(command)) return "git";
    return "bash";
  }
  if (["grep", "find", "ls", "web_search"].includes(tool)) return "search";
  if (["write", "apply_patch", "patch"].includes(tool)) return "edit";
  return Object.hasOwn(actions, tool) ? tool : "work";
}

export function rexPlan(phases) {
  const tasks = phases.flatMap(p => p.tasks || []).filter(t => t.status !== "abandoned");
  if (!tasks.length) return {};
  return {
    done: tasks.filter(t => t.status === "completed").length,
    total: tasks.length,
    step: tasks.find(t => t.status === "in_progress")?.content,
  };
}

export function rexResume(entries) {
  for (let i = entries.length - 1; i >= 0; i--) {
    const e = entries[i];
    if (e.customType === "user_todo_edit" && Array.isArray(e.data?.phases)) return rexPlan(e.data.phases);
    const m = e.message;
    if (m?.role === "toolResult" && m.toolName === "todo" && !m.isError && Array.isArray(m.details?.phases))
      return rexPlan(m.details.phases);
  }
  return {};
}

export function rexQuestion(args) {
  let html = typeof args === "string" ? args : typeof args?.html === "string" ? args.html : "";
  if (!html && Array.isArray(args?.questions)) {
    const item = args.questions.find(q => typeof q?.question === "string" && q.question.trim());
    if (item) return clean(item.question);
  }
  const match = /<legend\b[^>]*>([\s\S]*?)<\/legend>/i.exec(html)
    || /<(?:h1|h2|h3)\b[^>]*>([\s\S]*?)<\/h[1-3]>/i.exec(html);
  if (!match) return "";
  return clean(decodeEntities(match[1].replace(/<[^>]*>/g, " ")));
}

const ENTITIES = { nbsp: " ", amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", "#39": "'", "#039": "'" };

function decodeEntities(text) {
  return text.replace(/&(#0*39|nbsp|amp|lt|gt|quot|apos);/gi, (whole, name) => ENTITIES[name.toLowerCase()] ?? whole);
}

function clean(text) {
  return String(text || "").replace(/[\s\p{Cc}\p{Cf}]+/gu, " ")
    .replace(/(?:\b(?:PR|issue)s?\s*)?(?:[\w.-]+\/[\w.-]+)?#\d+\b/gi, "")
    .replace(/^[\s·,;:|/-]+|[\s·,;:|/-]+$/g, "").replace(/ +/g, " ");
}

export function oscText(text) {
  return String(text ?? "").replace(/[\p{Cc}\p{Cf}\s]+/gu, " ").trim();
}

function clipUtf8(text, maxBytes) {
  const bytes = Buffer.from(text, "utf8");
  if (bytes.length <= maxBytes) return text;
  let end = maxBytes;
  while (end > 0 && (bytes[end] & 0xc0) === 0x80) end--;
  return bytes.subarray(0, end).toString("utf8");
}

function base64Text(text, maxBytes) {
  const line = clipUtf8(text, maxBytes).trim();
  return line ? Buffer.from(line, "utf8").toString("base64") : "";
}

function clampPercent(value) {
  return Math.max(0, Math.min(100, Math.trunc(value)));
}

function progress(v, state) {
  if (v.total) return `${v.done ?? 0}/${v.total}`;
  return state === "working" && Number.isFinite(v.progress) ? `${v.progress}%` : "";
}

function peerSummary(v) {
  if (!v.peers?.total || v.total) return "";
  return `${v.peers.working}/${v.peers.total} active` + (v.peers.blocked ? ` · ${v.peers.blocked} waiting` : "");
}

function rowDetail(state, v, summary, action) {
  const wait = { permission: "Waiting for permission", question: "Waiting for input", auth: "Waiting for sign-in" };
  if (state === "blocked") return clean(v.reason) || wait[KINDS.has(v.kind) ? v.kind : "question"];
  if (state === "error") return clean(v.reason) || "Run failed";
  if (summary) return summary;
  if (state === "done") return "Turn finished";
  return clean(v.step) || (state === "idle" ? "Idle" : action);
}

function blockedKind(row) {
  if (KINDS.has(row?.waitKind)) return row.waitKind;
  return KINDS.has(row?.kind) ? row.kind : "question";
}

function reportPercent(row) {
  if (Number.isFinite(row?.percent)) return clampPercent(row.percent);
  const raw = typeof row?.progress === "string" && row.progress.endsWith("%") ? parseFloat(row.progress) : Number.NaN;
  return Number.isFinite(raw) ? clampPercent(raw) : undefined;
}

function workingPercent(v) {
  if (Number.isFinite(v.total) && v.total > 0) {
    const done = Number.isFinite(v.done) ? v.done : 0;
    return clampPercent(Math.round((done / v.total) * 100));
  }
  if (Number.isFinite(v.peers?.total) && v.peers.total > 0) {
    const working = Number.isFinite(v.peers.working) ? v.peers.working : 0;
    return clampPercent(Math.round((working / v.peers.total) * 100));
  }
  const raw = typeof v.progress === "string" ? parseFloat(v.progress) : v.progress;
  return Number.isFinite(raw) ? clampPercent(Math.round(raw)) : undefined;
}

export function rexRow(topic, v, role = {}) {
  const state = STATES.has(v.state) ? v.state : "idle";
  const [glyph, action] = actions[v.tool] || actions.work;
  const summary = peerSummary(v);
  const row = {
    name: clean(role.name || topic) || "Agent",
    state,
    icon: role.worker ? glyph : "",
    detail: rowDetail(state, v, summary, action),
    progress: summary || progress(v, state),
  };
  if (state === "blocked") row.waitKind = KINDS.has(v.kind) ? v.kind : "question";
  if (state === "working") {
    const percent = workingPercent(v);
    if (percent !== undefined) row.percent = percent;
  }
  return row;
}

export function oscReport(row) {
  const state = STATES.has(row?.state) ? row.state : "idle";
  const pairs = [`state=${state}`];
  if (state === "blocked") pairs.push(`kind=${blockedKind(row)}`);
  if (state === "working") {
    const percent = reportPercent(row);
    if (percent !== undefined) pairs.push(`progress=${percent}`);
  }
  pairs.push(`app=${APP}`);
  const title = base64Text(oscText(row?.name), TITLE_BYTES);
  if (title) pairs.push(`title=${title}`);
  const msg = base64Text(oscText(row?.detail), MSG_BYTES);
  if (msg) pairs.push(`msg=${msg}`);
  return `${OSC}${pairs.join(":")}${ST}`;
}

export function rexTitle(row) {
  const prefix = row.icon ? BLANK + row.icon + " " : "";
  const mark = { done: " ✓", blocked: " !", error: " ×" }[row.state] || "";
  const suffix = (row.progress ? " · " + row.progress : "") + mark;
  const limit = Math.max(10, 36 - prefix.length - suffix.length);
  const name = Array.from(row.name);
  return prefix + (name.length > limit ? name.slice(0, limit - 1).join("") + "…" : row.name) + suffix;
}

const rexActivity = `
local counts = {total=0, working=0, blocked=0}
for _, w in ipairs(rex.session.view{}.windows) do
  for _, layer in ipairs(w.layers) do
    for _, b in ipairs(layer.blocks) do
      if b.block_id ~= rex.block_id and b.creator_name == "com.superlogical.terminal" then
        local status = rex.call("com.superlogical.terminal.program_status",
                                {session_id=rex.session_id, block_id=b.block_id})
        for _, r in ipairs(status and status.records or {}) do
          if not r.id and r.app == "omp" then
            counts.total = counts.total + 1
            if r.state == "working" or r.state == "blocked" then
              counts[r.state] = counts[r.state] + 1
            end
          end
        end
      end
    end
  end
end
return counts`;

const rex = (...args: string[]) => run(
  process.env.REX_BIN_DIR ? path.join(process.env.REX_BIN_DIR, "rex") : "rex",
  ["--autostart=false", ...args],
);

const crewDir = path.join(process.env.XDG_RUNTIME_DIR || path.join(homedir(), ".cache"), "crewship", "rex");
const crewFile = path.join(crewDir, createHash("sha256").update(rexBlock || "").digest("hex") + ".json");

async function publish(row, role, started) {
  if (!role.group) return;
  const tmp = crewFile + "." + process.pid;
  const kind = role.worker ? "worker" : role.id ? "secondmate" : "firstmate";
  await mkdir(crewDir, { recursive: true, mode: 0o700 });
  await writeFile(tmp, JSON.stringify({ ...row, kind, group: role.group, cwd: role.cwd, block: rexBlock, started, at: Date.now() }), { mode: 0o600 });
  await rename(tmp, crewFile);
}

async function activity() {
  if (taskId) return {};
  const peers = JSON.parse(await rex("do", "-b", rexBlock, "-e", rexActivity, "--json"));
  return { peers };
}

function canLabel(w, owned, id) {
  const blocks = w.layers.flatMap((layer) => layer.blocks);
  if (blocks.length !== 1 || blocks[0].block_id !== rexBlock) return false;
  if (owned) return w.window_id === owned.id && w.label === owned.label;
  return w.label === "Window " + w.window_id.slice(-8) || (id && w.label === "fm-" + id);
}

export default function (pi) {
  if (!rexBlock || process.env.OMPCODE === "1") return;
  let current, titleTimer, owned, role, pending, dirty;
  let custom = false;
  let plan = {};
  let tool = "work";
  let runState = "idle";
  let runError = "";
  let lastOsc = "";
  const blocks = new Map();
  const started = Date.now();

  function emitStatus(row) {
    const sequence = oscReport(row);
    if (sequence === lastOsc) return;
    lastOsc = sequence;
    if (!process.stdout.isTTY) return;
    writeTerminalSequence(sequence);
  }

  async function resendDroppedStatus() {
    const sent = lastOsc;
    if (/state=(working|blocked)/.test(sent)) {
      const { records } = JSON.parse(await rex("do", "-b", rexBlock, "com.superlogical.terminal.program_status", "--json"));
      if (!records.some(r => !r.id) && lastOsc === sent) lastOsc = "";
    }
  }

  function clearStatus() {
    if (!lastOsc) return;
    lastOsc = "";
    if (!process.stdout.isTTY) return;
    writeTerminalSequence(`${OSC}state=clear${ST}`);
  }

  pi.on("tool_execution_start", (event, ctx) => {
    if (ctx?.hasUI === false) return;
    if (event.toolName !== "todo" || tool === "work") tool = rexTool(event.toolName, event.args);
    if (event.toolName === "ask") {
      blocks.set("ask:" + (event.toolCallId || "current"), { kind: "question", reason: rexQuestion(event.args) });
    }
    refreshRex();
  });

  pi.on("tool_execution_end", (event, ctx) => {
    if (ctx?.hasUI === false) return;
    if (event.toolName === "ask") {
      blocks.delete("ask:" + (event.toolCallId || "current"));
      tool = "work";
    }
    const phases = event.result?.details?.phases;
    if (event.toolName === "todo" && !event.isError && !event.result?.isError && Array.isArray(phases))
      plan = rexPlan(phases);
    refreshRex();
  });

  pi.on("tool_approval_requested", (event, ctx) => {
    if (ctx?.hasUI === false) return;
    blocks.set("approval:" + event.approvalId, {
      kind: "permission",
      reason: event.prompt?.compact || event.reason || "Permission needed",
    });
    refreshRex();
  });

  pi.on("tool_approval_resolved", (event, ctx) => {
    if (ctx?.hasUI === false) return;
    blocks.delete("approval:" + event.approvalId);
    refreshRex();
  });

  pi.on("plan_review_requested", (event, ctx) => {
    if (ctx?.hasUI === false) return;
    blocks.set("plan:" + event.reviewId, {
      kind: "permission",
      reason: event.title ? `Review plan: ${event.title}` : "Review the plan",
    });
    refreshRex();
  });

  pi.on("plan_review_resolved", (event, ctx) => {
    if (ctx?.hasUI === false) return;
    blocks.delete("plan:" + event.reviewId);
    refreshRex();
  });

  function statusRow(status) {
    const topic = current.sessionManager?.getSessionName?.() || taskId || path.basename(current.cwd);
    const block = Array.from(blocks.values()).at(-1);
    const state = block ? "blocked" : runState;
    const extra = block ? { kind: block.kind, reason: block.reason } : {};
    if (state === "error") extra.reason = runError;
    return rexRow(topic, { state, tool, ...plan, ...status, ...extra }, role);
  }

  async function emitRow() {
    const status = role.name && !role.id ? {} : await activity().catch(() => ({}));
    if (!current) return;
    const row = statusRow(status);
    emitStatus(row);
    await publish(row, role, started).catch(() => {});
    return row;
  }

  async function renameWindow(label) {
    const w = JSON.parse(await rex("window", "inspect", "--json"));
    if (!canLabel(w, owned, role.id)) {
      custom = true;
      return;
    }
    const original = owned?.original ?? (w.label.startsWith("fm-") ? w.label : "");
    if (w.label === label) return;
    await rex("window", "rename", "-s", w.session_id, w.window_id, "--", label);
    owned = { id: w.window_id, label, original };
  }

  async function labelRex(restore = false) {
    if (restore && (custom || !owned)) return;
    let label = owned?.original;
    if (!restore) {
      const row = await emitRow();
      if (!row || custom || !current) return;
      label = rexTitle(row);
      if (owned?.label === label) return;
    }
    await renameWindow(label);
  }

  function refreshRex() {
    if (!current) return;
    if (pending) {
      dirty = true;
      return;
    }
    pending = labelRex().catch(() => {}).finally(() => {
      pending = undefined;
      if (dirty) {
        dirty = false;
        refreshRex();
      }
    });
  }

  function track(ctx) {
    if (!ctx?.hasUI) return;
    current = ctx;
    role ??= rexRole(current.cwd);
    plan = rexResume(ctx.sessionManager?.getBranch?.() || []);
    runState = "idle";
    runError = "";
    blocks.clear();
    tool = "work";
    lastOsc = "";
    refreshRex();
    if (!titleTimer) {
      titleTimer = setInterval(() => resendDroppedStatus().catch(() => {}).finally(refreshRex), 5000);
      titleTimer.unref?.();
    }
  }

  pi.on("session_start", (_, ctx) => track(ctx));
  pi.on("session_switch", (_, ctx) => track(ctx));
  pi.on("agent_start", (_, ctx) => {
    if (ctx?.hasUI === false) return;
    current = ctx;
    role ??= rexRole(current.cwd);
    runState = "working";
    runError = "";
    blocks.clear();
    tool = "work";
    refreshRex();
  });
  pi.on("agent_end", (event, ctx) => {
    if (ctx?.hasUI === false) return;
    if (event?.willContinue) {
      runState = "working";
      refreshRex();
      return;
    }
    const messages = Array.isArray(event?.messages) ? event.messages : [];
    let last;
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i]?.role === "assistant") {
        last = messages[i];
        break;
      }
    }
    blocks.clear();
    if (last?.stopReason === "error") {
      runState = "error";
      runError = clean(last.errorMessage || last.error?.message || "");
    } else if (last?.stopReason === "aborted") {
      runState = "idle";
      runError = "";
    } else {
      runState = "done";
      runError = "";
    }
    refreshRex();
  });
  pi.on("session_shutdown", async () => {
    clearInterval(titleTimer);
    current = undefined;
    await pending;
    await labelRex(true).catch(() => {});
    clearStatus();
    if (role?.group) await unlink(crewFile).catch(() => {});
  });
}
