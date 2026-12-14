// Crewship Rex tab labels and private, short-lived reports for rex-crew.
// @ts-nocheck
import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { mkdir, rename, unlink, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import path from "node:path";
import { promisify } from "node:util";

const BLANK = "\u2800";
const taskId = process.env.FM_TASK_ID || "";
const rexBlock = process.env.TERM_PROGRAM === "rex" && process.env.REX_BLOCK;
const execute = promisify(execFile);
const run = async (cmd, args) => (await execute(cmd, args, {timeout: 4000, encoding: "utf8"})).stdout;

// A secondmate launches in its own home without FM_TASK_ID. Its workers
// inherit the same home and have their own task IDs.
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

// Only display known activity categories, never tool arguments or output.
// Rex renders these Nerd Font glyphs in native tab labels.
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

function clean(text) {
  return String(text || "").replace(/[\s\p{Cc}\p{Cf}]+/gu, " ")
    .replace(/(?:\b(?:PR|issue)s?\s*)?(?:[\w.-]+\/[\w.-]+)?#\d+\b/gi, "")
    .replace(/^[\s·,;:|/-]+|[\s·,;:|/-]+$/g, "").replace(/ +/g, " ");
}

function progress(v) {
  if (v.total) return `${v.done}/${v.total}`;
  return v.state === "working" && Number.isFinite(v.progress) ? `${v.progress}%` : "";
}

export function rexRow(topic, v, role = {}) {
  const name = clean(role.name || topic) || "Agent";
  const state = v.state || "idle";
  const [glyph, action] = actions[v.tool] || actions.work;
  if (v.peers?.total && !v.total) {
    const { working, total, blocked } = v.peers;
    const summary = `${working}/${total} active` + (blocked ? ` · ${blocked} waiting` : "");
    return { name, state, icon: "", detail: summary, progress: summary };
  }
  const message = { blocked: "Waiting for input", error: "Run failed", done: "Turn finished", idle: "Idle" }[state];
  const detail = message || clean(v.step) || action;
  return { name, state, icon: role.worker ? glyph : "", detail, progress: progress(v) };
}

export function rexTitle(row) {
  const prefix = row.icon ? BLANK + row.icon + " " : "";
  const mark = { done: " ✓", blocked: " !", error: " ×" }[row.state] || "";
  const suffix = (row.progress ? " · " + row.progress : "") + mark;
  const limit = Math.max(10, 36 - prefix.length - suffix.length);
  const name = Array.from(row.name);
  return prefix + (name.length > limit ? name.slice(0, limit - 1).join("") + "…" : row.name) + suffix;
}

// One read per supervisor refresh. Count other omp terminals in this session
// only, using their root records, without reading screens or task messages.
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

// A separate split can show the full two-line tree. Publish only the
// displayed fields to this account's runtime directory, one file per block.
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
  if (!taskId) {
    const peers = JSON.parse(await rex("do", "-s", rexBlock, "-b", rexBlock, "-e", rexActivity, "--json"));
    return { peers };
  }
  const { records } = JSON.parse(await rex("block", "call", "-b", rexBlock, "program_status"));
  const root = records.find((r) => !r.id && r.app === "omp");
  return root ? { state: root.state, progress: root.progress } : {};
}

// Never relabel a different block, a split tab, or a user's own name.
function canLabel(w, owned, id) {
  const blocks = w.layers.flatMap((layer) => layer.blocks);
  if (blocks.length !== 1 || blocks[0].block_id !== rexBlock) return false;
  if (owned) return w.window_id === owned.id && w.label === owned.label;
  return w.label === "Window " + w.window_id.slice(-8) || (id && w.label === "fm-" + id);
}

export default function (pi) {
  if (!rexBlock || process.env.OMPCODE === "1") return;
  let current, titleTimer, owned, role, pending;
  let custom = false;
  let plan = {};
  let tool = "work";
  let state = "idle";
  const started = Date.now();

  pi.on("tool_execution_start", (event, ctx) => {
    if (ctx?.hasUI === false) return;
    if (event.toolName !== "todo" || tool === "work") tool = rexTool(event.toolName, event.args);
  });
  pi.on("tool_execution_end", (event, ctx) => {
    if (ctx?.hasUI === false) return;
    const phases = event.result?.details?.phases;
    if (event.toolName === "todo" && !event.isError && !event.result?.isError && Array.isArray(phases))
      plan = rexPlan(phases);
  });

  // Rex may prefer the process name over OSC 2. Change only this block's
  // single-pane tab, never a person's custom label or a routing label.
  async function labelRex(restore = false) {
    if (restore && (custom || !owned)) return;
    let label = owned?.original;
    if (!restore) {
      const status = role.name && !role.id ? {} : await activity().catch(() => ({}));
      if (!current) return;
      const topic = current.sessionManager?.getSessionName?.() || taskId || path.basename(current.cwd);
      const row = rexRow(topic, { state, tool, ...plan, ...status }, role);
      await publish(row, role, started).catch(() => {});
      if (custom || !current) return;
      label = rexTitle(row);
      if (owned?.label === label) return;
    }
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

  function refreshRex() {
    if (current && !pending) {
      pending = labelRex().catch(() => {}).finally(() => { pending = undefined; });
    }
  }


  function track(ctx) {
    if (!ctx?.hasUI) return;
    current = ctx;
    role ??= rexRole(current.cwd);
    plan = rexResume(ctx.sessionManager?.getBranch?.() || []);
    state = "idle";
    tool = "work";
    refreshRex();
    if (!titleTimer) {
      titleTimer = setInterval(refreshRex, 5000);
      titleTimer.unref?.();
    }
  }

  pi.on("session_start", (_, ctx) => track(ctx));
  pi.on("session_switch", (_, ctx) => track(ctx));
  pi.on("agent_start", (_, ctx) => {
    if (!ctx?.hasUI) return;
    current = ctx;
    state = "working";
    refreshRex();
  });
  pi.on("agent_end", (_, ctx) => {
    if (ctx?.hasUI === false) return;
    state = "done";
    refreshRex();
  });
  pi.on("session_shutdown", async () => {
    clearInterval(titleTimer);
    current = undefined;
    await pending;
    await labelRex(true).catch(() => {});
    if (role?.group) await unlink(crewFile).catch(() => {});
  });
}
