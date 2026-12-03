// Mac-only tasks: texts like "mac task add <text>" keep a short list. When the shared location arrives inside
// the quiet place named "home", the bridge sends the open list once (bridge.ts). The raw fix is compared and
// discarded; only the tasks, the inside/outside flag, and a visit number persist in private state.
import { readFileSync, renameSync, writeFileSync } from "node:fs";

export type MacTask = { id: number; text: string; done: boolean; source?: string };
export type MacState = { tasks: readonly MacTask[]; atHome?: boolean; visit?: number };

const TEXT_MAX = 120;

export type MacCommand = { kind: "add"; text: string } | { kind: "list" } | { kind: "done"; id: number };

const RE_ADD = /^\s*mac\s+task\s+add\s+(.+?)\s*$/i;
const RE_DONE = /^\s*mac\s+task\s+done\s+#?(\d+)\s*[.!]?\s*$/i;
const RE_LIST = /^\s*mac\s+tasks\s*$/i;

export function parseMacCommand(text: string): MacCommand | null {
  let m = RE_ADD.exec(text);
  if (m) return { kind: "add", text: m[1]!.slice(0, TEXT_MAX) };
  m = RE_DONE.exec(text);
  if (m) return { kind: "done", id: Number(m[1]) };
  return RE_LIST.test(text) ? { kind: "list" } : null;
}

export function loadMac(dir: string): MacState {
  try {
    const parsed = JSON.parse(readFileSync(`${dir}/mac-tasks.json`, "utf8")) as MacState;
    if (!Array.isArray(parsed?.tasks) || !parsed.tasks.every((t) =>
      Number.isInteger(t?.id) && typeof t.text === "string" && typeof t.done === "boolean")) {
      throw new Error("invalid Mac task list");
    }
    return parsed;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return { tasks: [] };
    throw error;
  }
}

export function saveMac(dir: string, state: MacState) {
  writeFileSync(`${dir}/mac-tasks.json.tmp`, JSON.stringify(state), { mode: 0o600 });
  renameSync(`${dir}/mac-tasks.json.tmp`, `${dir}/mac-tasks.json`);
}

export const openList = (tasks: readonly MacTask[]) => tasks.filter((t) => !t.done);

export function describeMac(tasks: readonly MacTask[]): string {
  const open = openList(tasks);
  return open.length ? open.map((t) => `${t.id}. ${t.text}`).join("\n") : "No open Mac-only tasks.";
}

// Applies one command; returns the reply and the next tasks.
export function runMac(tasks: readonly MacTask[], cmd: MacCommand, source?: string): { reply: string; tasks: readonly MacTask[] } {
  if (cmd.kind === "list") return { reply: describeMac(tasks), tasks };
  if (cmd.kind === "add") {
    const existing = source === undefined ? undefined : tasks.find((t) => t.source === source);
    const id = existing?.id ?? tasks.reduce((n, t) => Math.max(n, t.id), 0) + 1;
    return { reply: `Mac-only task ${id} added. I will send the list when you get home.`,
      tasks: existing ? tasks : [...tasks, { id, text: cmd.text, done: false, source }] };
  }
  const hit = openList(tasks).find((t) => t.id === cmd.id);
  if (!hit) return { reply: `No open Mac-only task ${cmd.id}.`, tasks };
  return { reply: `Mac-only task ${cmd.id} done.`, tasks: tasks.map((t) => (t === hit ? { ...t, done: true } : t)) };
}

// The first fix with no saved state only records where he is. Leaving rearms the next arrival.
export function stepHome(state: MacState, inside: boolean): { state: MacState; send?: string } {
  if (state.atHome === inside) return { state };
  if (!inside) return { state: { ...state, atHome: false, visit: (state.visit ?? 0) + 1 } };
  const next = { ...state, atHome: true };
  if (state.atHome !== false || !state.tasks.some((t) => !t.done)) return { state: next };
  return { state: next, send: `You are home. Mac-only tasks:\n${describeMac(state.tasks)}` };
}
