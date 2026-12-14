// Installed by Crewship from blueprint/config/herdr-sidebar.ts; `./ship.sh launch`
// overwrites it. Feeds Rex tab labels and the Herdr Agents sidebar described in
// docs/herdr.md:
//   - terminal title: the bare session topic, without omp's "π" and spinner;
//     a spawned worker (FM_TASK_ID set) gets "└ " in front, and the Agents
//     layout shows that title as the worker's only name line.
//   - pane token `who`: the short name of the pane's own workspace (shortName
//     below); none for a worker, whose title names it.
//   - pane tokens `pr`, `issue`, `add`, `del`, `files`: the open pull request
//     for the current branch, the issue it works on, and the size of the work
//     in the checkout against the default branch, as "⎇ <pr>", "○ <issue>",
//     "+<added>", "−<deleted>", "✎ <files>". A worker shows its size as soon
//     as its diff is non-empty, before any commit or pull request.
//     The first part present carries the indent.
// Herdr lookups run in the background on session start, turn end and every 30
// seconds, and never fail or slow a turn. The pull request lookup is cached
// on disk and rare (see lookupPr). git runs niced, two at a time.
// @ts-nocheck

import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { lstat, mkdir, open, rename, unlink, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import path from "node:path";
import { promisify } from "node:util";

const BLANK = "\u2800";
const SOURCE = "crewship:sidebar";
const REFRESH_MS = 30 * 1000;
const MAX_GIT = 2;
const PARTS = ["pr", "issue", "add", "del", "files"];
const taskId = process.env.FM_TASK_ID || "";
const paneId = process.env.HERDR_PANE_ID;
const workspaceId = process.env.HERDR_WORKSPACE_ID;
const herdr = process.env.HERDR_BIN_PATH || "herdr";
const inHerdr = process.env.HERDR_ENV === "1" && !!paneId;
const rexBlock = !inHerdr && process.env.TERM_PROGRAM === "rex" && process.env.REX_BLOCK;

const onPath = (name: string) => (process.env.PATH || "").split(path.delimiter).some((d) => d && existsSync(path.join(d, name)));
const HAS_IONICE = onPath("ionice");
// The PR lookup reads with the repository's GitHub App token (gh-read-token falls back to the user login)
// so the refresh of every pane stays off the user's rate limit.
const GH = onPath("gh-read-token") ? ["gh-read-token", "run", "gh"] : ["gh"];
let gitBusy = 0;
const gitQueue: (() => void)[] = [];

// git runs under nice and ionice, at most MAX_GIT at a time, so a sidebar never competes with real work.
const run = async (cmd: string, args: string[], cwd?: string): Promise<string> => {
  if (cmd === "git") {
    if (gitBusy >= MAX_GIT) await new Promise<void>((resolve) => gitQueue.push(resolve));
    else gitBusy++;
    try {
      return await run("nice", ["-n", "10", ...(HAS_IONICE ? ["ionice", "-c3"] : []), cmd, ...args], cwd);
    } finally {
      const next = gitQueue.shift();
      if (next) next();
      else gitBusy--;
    }
  }
  return (await promisify(execFile)(cmd, args, { cwd, timeout: 15_000, encoding: "utf8", maxBuffer: 64 << 20 })).stdout;
};

export function titleFor(topic: string): string {
  return (taskId ? "└ " : "") + topic;
}

// A secondmate launches in its own home without FM_TASK_ID. Its workers
// inherit the same home and have their own task IDs.
function rexRole(cwd: string) {
  const home = process.env.FM_HOME || cwd;
  const group = createHash("sha256").update(home).digest("hex");
  if (taskId) return { id: taskId, worker: true, group };
  let mate = "";
  try {
    mate = readFileSync(path.join(home, ".fm-secondmate-home"), "utf8").trim();
  } catch {}
  if (mate) return { id: mate, group, name: shortName("2ndmate-" + mate) };
  if (existsSync(path.join(home, "bin/fm-spawn.sh"))) return { group, name: "Firstmate" };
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
  await writeFile(tmp, JSON.stringify({ ...row, kind, group: role.group, block: rexBlock, started, at: Date.now() }), { mode: 0o600 });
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

// Same mapping as blueprint/maintenance/herdr-spaces.py short_name; "" means none.
export function shortName(label = ""): string {
  if (label.includes("-afk-daemon-")) return "☾ afk";
  if (label.startsWith("└")) return label.split(" · ")[0];
  if (label.startsWith("2ndmate-")) return label.slice(8).replace(/-mate-[^-]+$/, "");
  return label === "firstmate" ? label : "";
}

// How a pull request body names its issue: the opening "Refs #N", or a closing
// keyword in a body written before that rule.
const BODY_ISSUE = /\b(?:Refs|close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b\s*:?\s+#(\d+)\b/i;
// How a task record names its issue: an issues/<n> link or "issue #<n>".
const RECORD_ISSUE = /issues\/(\d+)|\bissue\s+#?(\d+)/i;

export function bodyIssue(body?: string | null): string {
  return (body || "").match(BODY_ISSUE)?.[1] || "";
}

export function recordIssue(texts: string[]): string {
  for (const text of texts) {
    const m = text.match(RECORD_ISSUE);
    if (m) return m[1] || m[2];
  }
  return "";
}

export function shortstat(out: string) {
  const n = (re: RegExp) => Number(out.match(re)?.[1] || 0);
  return { files: n(/(\d+) files? changed/), add: n(/(\d+) insertions?/), del: n(/(\d+) deletions?/) };
}

// Lines git counts in a new file: one for a symlink, none for a binary file (a
// NUL in its first 8000 bytes, so a binary file is never read past that).
async function newFileLines(file: string): Promise<number> {
  const st = await lstat(file);
  if (st.isSymbolicLink()) return 1;
  if (!st.isFile()) return 0;
  const fh = await open(file, "r");
  try {
    const buf = Buffer.alloc(8192);
    let lines = 0;
    let last = 10;
    for (let first = true; ; first = false) {
      const { bytesRead } = await fh.read(buf, 0, buf.length, null);
      if (!bytesRead) return lines + (last === 10 ? 0 : 1);
      const chunk = buf.subarray(0, bytesRead);
      if (first && chunk.subarray(0, 8000).includes(0)) return 0;
      for (let i = chunk.indexOf(10); i >= 0; i = chunk.indexOf(10, i + 1)) lines++;
      last = chunk[bytesRead - 1];
    }
  } finally {
    await fh.close();
  }
}

// Size of the work in the checkout: committed, staged and unstaged tracked
// changes since the merge base of `base` and HEAD, plus untracked files that
// are not ignored. `base` falls back to origin/main, then origin/master; with
// none of them there is no size ({}), and an empty diff is no size either.
async function diffStat(cwd: string, base: string) {
  const git = (...args: string[]) => run("git", ["-C", cwd, ...args]);
  let ref;
  for (const r of [base, "origin/main", "origin/master"]) {
    if (await git("rev-parse", "--verify", "--quiet", `${r}^{commit}`).then(() => true, () => false)) {
      ref = r;
      break;
    }
  }
  if (!ref) return {};
  const stat = shortstat(await git("-c", "diff.autorefreshindex=false", "diff", "--shortstat", "--merge-base", ref));
  // Counted the way git counts a new file: lines, one for a symlink, none for a binary file.
  // ponytail: reads every untracked text file each refresh; cap the size read if huge untracked files show up.
  for (const f of (await git("ls-files", "-z", "--others", "--exclude-standard", ":/")).split("\0")) {
    if (!f || f.endsWith("/")) continue; // "" ends the list; "dir/" is a nested repository
    stat.files++;
    stat.add += await newFileLines(path.resolve(cwd, f)).catch(() => 0);
  }
  return stat.files ? stat : {};
}

// Token values for the pull request line; "" clears a part.
export function prParts(v: { pr?; issue?; add?; del?; files? }, indent: number): Record<string, string> {
  const text = {
    pr: v.pr ? `⎇ ${v.pr}` : "",
    issue: v.issue ? `○ ${v.issue}` : "",
    add: v.add != null ? `+${v.add}` : "",
    del: v.del != null ? `−${v.del}` : "",
    files: v.files != null ? `✎ ${v.files}` : "",
  };
  let pad = BLANK.repeat(indent);
  return Object.fromEntries(
    PARTS.map((k) => {
      const value = text[k] ? pad + text[k] : "";
      if (value) pad = "";
      return [k, value];
    }),
  );
}

// "{owner}" (gh fills in the checkout's repository owner), then the owner of
// every GitHub remote: a fork's pull request has its head under the fork owner.
export function prOwners(remotes: string): string[] {
  return [...new Set(["{owner}", ...[...remotes.matchAll(/github\.com[:/]([^/\s]+)\//g)].map((m) => m[1])])];
}

// The open pull request for a branch changes rarely, so the lookup is cached
// on disk per repository and branch, shared by every omp process on the host.
// It runs again when local HEAD moved (a commit) or the entry outlived its TTL:
// 10 minutes for a found PR, 1 minute for none (a PR is created without moving
// HEAD), 5 minutes after a failed lookup. A stale lookup sends the stored ETag,
// and a 304 costs nothing.
const PR_TTL_MS = 10 * 60 * 1000;
const NO_PR_TTL_MS = 60 * 1000;
const FAILED_TTL_MS = 5 * 60 * 1000;
const cacheDir = () =>
  process.env.CREWSHIP_SIDEBAR_CACHE ||
  path.join(process.env.XDG_CACHE_HOME || path.join(homedir(), ".cache"), "crewship-sidebar");

async function ghPulls(cwd: string, owner: string, branch: string, etag?: string) {
  // REST, not GraphQL: gh fills {owner}/{repo} from the checkout's remote.
  const endpoint = `repos/{owner}/{repo}/pulls?state=open&head=${owner}:${encodeURIComponent(branch)}`;
  const args = ["api", "-i", "-X", "GET", ...(etag ? ["-H", `If-None-Match: ${etag}`] : []), endpoint];
  let out: string;
  try {
    out = await run(GH[0], [...GH.slice(1), ...args], cwd);
  } catch (e) {
    out = e?.stdout || ""; // gh exits non-zero on 304
    if (!/^HTTP\/\S+ 304/.test(out)) throw e;
  }
  const [head, ...rest] = out.split(/\r?\n\r?\n/);
  const tag = head.match(/^etag:\s*(.+?)\s*$/im)?.[1];
  if (/^HTTP\/\S+ 304/.test(head)) return { etag: tag || etag, notModified: true };
  return { etag: tag, pr: JSON.parse(rest.join("\n\n"))[0] || null };
}

type Owners = Record<string, { etag?: string; pr?: any }>;
const firstPr = (owners: Owners) => Object.values(owners).find((o) => o.pr)?.pr || undefined;

// The default branch and a branch with no commits beyond it have no pull request.
async function hasNoPr(cwd: string, branch: string) {
  const git = (...args: string[]) => run("git", ["-C", cwd, ...args]);
  for (const r of ["origin/HEAD", "origin/main", "origin/master"]) {
    const base = (await git("rev-parse", "--verify", "--quiet", `${r}^{commit}`).catch(() => "")).trim();
    if (!base) continue;
    const name = (await git("rev-parse", "--abbrev-ref", r).catch(() => r)).trim().replace(/^origin\//, "");
    return name === branch || (await git("rev-list", "--count", `${base}..HEAD`).catch(() => "")).trim() === "0";
  }
  return false;
}

async function fetchPulls(cwd: string, branch: string, remotes: string, owners: Owners) {
  const next: Owners = {};
  for (const owner of prOwners(remotes)) {
    const got = await ghPulls(cwd, owner, branch, owners[owner]?.etag);
    next[owner] = got.notModified ? { etag: got.etag, pr: owners[owner]?.pr } : { etag: got.etag, pr: got.pr };
    if (next[owner].pr) break;
  }
  return next;
}

export async function lookupPr(cwd: string) {
  const branch = (await run("git", ["-C", cwd, "branch", "--show-current"])).trim();
  if (!branch || (await hasNoPr(cwd, branch))) return undefined;
  const head = (await run("git", ["-C", cwd, "rev-parse", "HEAD"]).catch(() => "")).trim();
  const remotes = await run("git", ["-C", cwd, "remote", "-v"]);
  const file = path.join(cacheDir(), createHash("sha1").update(`${remotes}\n${branch}`).digest("hex") + ".json");
  let entry: { at?: number; head?: string; ttl?: number; owners?: Owners } = {};
  try {
    entry = JSON.parse(readFileSync(file, "utf8"));
  } catch {}
  const owners = entry.owners || {};
  if (entry.head === head && Date.now() - (entry.at || 0) < (entry.ttl ?? PR_TTL_MS)) return firstPr(owners);
  let kept = owners;
  let failed = false;
  try {
    kept = await fetchPulls(cwd, branch, remotes, owners);
  } catch {
    failed = true;
  }
  const found = firstPr(kept);
  try {
    await mkdir(cacheDir(), { recursive: true });
    const tmp = `${file}.${process.pid}`;
    const ttl = failed ? FAILED_TTL_MS : found ? PR_TTL_MS : NO_PR_TTL_MS;
    await writeFile(tmp, JSON.stringify({ at: Date.now(), head, ttl, owners: kept }));
    await rename(tmp, file);
  } catch {}
  return found;
}

// A worker's issue from its orchestrator home: the backlog entry, then the
// brief. Search upward from the Herdr launch directory
// for the home holding state/<task>.meta.
async function lookupTaskIssue(): Promise<string> {
  let dir = JSON.parse(await run(herdr, ["pane", "get", paneId])).result?.pane?.cwd;
  for (; dir && dir !== path.dirname(dir); dir = path.dirname(dir)) {
    if (!existsSync(path.join(dir, "state", `${taskId}.meta`))) continue;
    const read = (f: string) => (existsSync(f) ? readFileSync(f, "utf8") : "");
    const entry = read(path.join(dir, "data", "backlog.md"))
      .split("\n")
      .filter((line) => line.startsWith("- [") && line.includes(` ${taskId} - `));
    return recordIssue([...entry, read(path.join(dir, "data", taskId, "brief.md"))]);
  }
  return "";
}

export default function (pi) {
  if ((!inHerdr && !rexBlock) || process.env.OMPCODE === "1") return;

  let current; // latest interactive ctx
  let trailing;
  let titleTimer;
  let pr; // open pull request for the current branch, from the REST API
  let taskIssue = "";
  let stat = {};
  let lookedUpAt = 0;
  let refreshing = false;
  let timer;
  let owned;
  let role;
  let pending;
  let custom = false;
  let plan = {};
  let tool = "work";
  let state = "idle";
  const started = Date.now();

  if (rexBlock) {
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
  }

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

  // Runs from a raw timer too, where a throw would take the session down.
  function applyTitle() {
    if (rexBlock) return refreshRex();
    try {
      const name = current.sessionManager?.getSessionName?.() || path.basename(current.cwd || process.cwd());
      current.ui.setTitle(titleFor(name.trim()));
    } catch {}
  }

  // omp resets the title (and drops an extension override) on rename, /new,
  // /resume and cwd changes, often after its own async work, so keep
  // re-applying; the terminal sink skips unchanged titles.
  function track(ctx) {
    if (ctx?.hasUI !== true) return;
    current = ctx;
    if (rexBlock) role ??= rexRole(current.cwd);
    if (!rexBlock || titleTimer) applyTitle();
    if (!titleTimer) {
      titleTimer = setInterval(applyTitle, rexBlock ? 5000 : 1000);
      titleTimer.unref?.();
    }
  }

  async function report() {
    let who = "";
    if (!taskId) {
      const label = JSON.parse(await run(herdr, ["workspace", "get", workspaceId])).result?.workspace?.label;
      who = shortName(label) || label;
    }
    // Herdr already indents continuation rows two columns, so this lines the
    // PR line up under the name: after the "└ " for a worker.
    const parts = prParts(
      { pr: pr?.number, issue: taskIssue || bodyIssue(pr?.body), ...(pr || taskId ? stat : {}) },
      taskId ? 2 : 0,
    );
    const args = ["pane", "report-metadata", paneId, "--source", SOURCE];
    for (const [k, v] of Object.entries({ who, ...parts })) args.push(...(v ? ["--token", `${k}=${v}`] : ["--clear-token", k]));
    await run(herdr, args);
  }

  // Display-only: a failed lookup keeps the previous value. Re-reporting on
  // every call also restores tokens a Herdr restart dropped. A refresh asked
  // for while one runs or inside the throttle window is put off to the
  // window's end, not dropped.
  async function refresh(cwd?: string) {
    if (rexBlock) return refreshRex();
    const wait = lookedUpAt + REFRESH_MS - 1000 - Date.now();
    if (cwd && (refreshing || wait > 0) && !trailing) {
      trailing = setTimeout(() => {
        trailing = undefined;
        void refresh(current.cwd);
      }, Math.max(wait, 1000));
      trailing.unref?.();
    }
    if (refreshing || (cwd && wait > 0)) return;
    refreshing = true;
    try {
      if (cwd) {
        if (!lookedUpAt) await report().catch(() => {});
        lookedUpAt = Date.now();
        pr = await lookupPr(cwd).catch(() => pr);
        if (taskId) taskIssue = await lookupTaskIssue().catch(() => taskIssue);
      }
      // A worker's size shows as soon as its diff is non-empty, before any
      // commit or PR: against the PR base, else the remote's default branch.
      if (cwd && (pr || taskId)) {
        const base = pr ? `origin/${pr.base?.repo?.default_branch || pr.base?.ref}` : "origin/HEAD";
        stat = await diffStat(cwd, base).catch(() => stat);
      }
      await report();
    } catch {
    } finally {
      refreshing = false;
    }
  }

  pi.on("session_start", (_event, ctx) => {
    if (rexBlock && ctx?.hasUI) plan = rexResume(ctx.sessionManager?.getBranch?.() || []);
    track(ctx);
    if (!current) return;
    void refresh(current.cwd);
    // A worker stays in one turn for most of its task: keep the line live.
    if (!rexBlock && !timer) {
      timer = setInterval(() => void refresh(current.cwd), REFRESH_MS);
      timer.unref?.();
    }
  });
  pi.on("session_switch", (_event, ctx) => {
    if (rexBlock && ctx?.hasUI) {
      plan = rexResume(ctx.sessionManager?.getBranch?.() || []);
      tool = "work";
      state = "idle";
    }
    track(ctx);
  });
  pi.on("agent_start", (_event, ctx) => {
    if (ctx?.hasUI) state = "working";
    track(ctx);
  });
  // Subagent turns end here too; only the interactive session's cwd counts.
  pi.on("agent_end", () => {
    if (!current) return;
    state = "done";
    applyTitle();
    void refresh(current.cwd);
  });
  // Tokens have no TTL, so a pane reused by another program must not keep them.
  pi.on("session_shutdown", async () => {
    clearInterval(titleTimer);
    titleTimer = undefined;
    clearInterval(timer);
    timer = undefined;
    clearTimeout(trailing);
    if (rexBlock) {
      current = undefined;
      await pending;
      await labelRex(true).catch(() => {});
      if (role?.group) await unlink(crewFile).catch(() => {});
      return;
    }
    const clear = ["who", ...PARTS].flatMap((k) => ["--clear-token", k]);
    if (current) void run(herdr, ["pane", "report-metadata", paneId, "--source", SOURCE, ...clear]).catch(() => {});
  });
}
